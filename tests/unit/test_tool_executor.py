"""Tests for the execution pipeline (:mod:`tools.executor`).

This module carries the P05 acceptance criterion — *a dummy tool flows through the full pipeline and
emits a trace* — in :func:`test_a_tool_flows_through_the_whole_pipeline_and_emits_a_trace`.

The rest assert the two things that are easy to get quietly wrong:

* **the order of the steps**, because the order is the design (see the module docstring of
  :mod:`tools.executor`): a cache hit must not consult the breaker, a quota refusal must not first
  wait out the limiter, and a refused call must not spend the run's research budget;
* **that no failure is ever dressed up as data**: a dead tool gives an error result, a stale entry
  is flagged with a confidence penalty, and a successful result with no provenance is rejected.

Time is injected throughout (:class:`FakeClock`, :class:`FakeSleeper`), so nothing here waits.
"""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel

from ara.budget import BudgetGovernor, TaskBudget
from ara.cache import SqliteCache, cache_key
from ara.config import BudgetsConfig, ProviderBudget, TtlConfig
from ara.errors import (
    AraError,
    BudgetExhaustedError,
    CircuitOpenError,
    DataQualityError,
    QuotaExhaustedError,
    SchemaValidationError,
    StaleDataError,
    ToolAuthError,
    ToolExecutionError,
    ToolNotFoundError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.ids import IdFactory
from ara.models.enums import (
    AttemptOutcome,
    BreakerState,
    DocType,
    ErrorClass,
    SpanKind,
    SpanStatus,
    ToolStatus,
)
from ara.models.evidence import ToolResult
from ara.models.planning import Budgets
from ara.models.primitives import Provenance
from ara.quota import MEMORY_DB, QuotaStore
from ara.ratelimit import ProviderRateLimiter
from ara.resilience import AlwaysClosedBreaker, CircuitBreaker, NoRetryPolicy, RetryPolicy
from ara.tracing import Tracer
from tests.fixtures.tools import (
    EchoTool,
    FailingTool,
    FakeClock,
    FakeSleeper,
    NoProvenanceTool,
    SlowTool,
    WrongOutputTool,
    echo_class,
)
from tools.base import BaseTool, RunMode
from tools.executor import ToolExecutor, ToolRunner, failure_result
from tools.fault_gate import FaultGate
from tools.manifest import ManifestEntry, ToolManifest
from tools.tool_registry import ToolRegistry

ARGS = {"message": "hi", "repeat": 1}


def budgets_config() -> BudgetsConfig:
    """Provider limits used throughout this module."""
    return BudgetsConfig(
        verified_on="2026-10-01",
        providers={
            "fmp": ProviderBudget(requests_per_day=250, evidence="API_VIABILITY §3"),
            "tavily": ProviderBudget(
                credits_per_month=1000, requests_per_minute=60, evidence="API_VIABILITY §5"
            ),
            "sec": ProviderBudget(requests_per_second=5.0, evidence="SEC access policy"),
        },
        logical_call_caps={"company_profile": 4},
        urgency_sla_seconds={"standard": 14400, "urgent": 3600},
        max_attempts_per_call=3,
    )


def ttl_config() -> TtlConfig:
    """Cache lifetimes: one cached class, one never-cached class."""
    return TtlConfig(
        ttl_seconds={"web_search": 3600, "calculation": None, "company_profile": 604_800},
        default_ttl_seconds=86_400,
    )


def sequential_ids() -> IdFactory:
    """An :class:`IdFactory` producing deterministic span ids, so a trace is comparable."""
    counter = iter(range(1, 10_000))
    return IdFactory(uuid_factory=lambda: uuid.UUID(int=next(counter)))


class OpenBreaker:
    """A breaker that refuses everything, standing in for the P35 implementation."""

    def __init__(self) -> None:
        self.failures = 0
        self.successes = 0

    def allows(self, tool: str) -> bool:
        """Refuse every call."""
        del tool
        return False

    def state(self, tool: str) -> BreakerState:
        """Report the breaker as open."""
        del tool
        return BreakerState.OPEN

    def record_success(self, tool: str) -> None:
        """Count a success."""
        del tool
        self.successes += 1

    def record_failure(self, tool: str) -> None:
        """Count a failure."""
        del tool
        self.failures += 1


class Harness:
    """Everything one executor needs, assembled so a test states only what it varies."""

    def __init__(
        self,
        *tools: BaseTool,
        entries: dict[str, ManifestEntry] | None = None,
        with_cache: bool = True,
        with_governor: bool = True,
        with_limiter: bool = False,
        with_tracer: bool = False,
        task: bool = False,
        breaker: CircuitBreaker | None = None,
        retry: RetryPolicy
        | Callable[[FakeClock, FakeSleeper, Tracer | None], RetryPolicy]
        | None = None,
        stale_if_error: bool | None = None,
        run_mode: RunMode = RunMode.ALL_ENABLED,
        faults: FaultGate | None = None,
    ) -> None:
        self.clock = FakeClock()
        self.sleeper = FakeSleeper(self.clock)
        self.manifest = ToolManifest(tools=entries or {})
        self.registry = ToolRegistry(manifest=self.manifest, run_mode=run_mode)
        for tool in tools:
            self.registry.register(tool)
        self.cache = (
            SqliteCache(MEMORY_DB, ttl_config=ttl_config(), clock=self.clock)
            if with_cache
            else None
        )
        self.store = QuotaStore(MEMORY_DB, clock=self.clock)
        self.governor = (
            BudgetGovernor(budgets=budgets_config(), store=self.store, clock=self.clock)
            if with_governor
            else None
        )
        self.limiter = (
            ProviderRateLimiter(budgets_config(), clock=self.clock, sleeper=self.sleeper)
            if with_limiter
            else None
        )
        self.tracer = (
            Tracer(trace_id="tr_test", clock=self.clock, ids=sequential_ids())
            if with_tracer
            else None
        )
        self.task = (
            TaskBudget.for_report(
                "company_profile",
                "urgent",
                config=budgets_config(),
                clock=self.clock,
                started_at=self.clock.now(),
            )
            if task
            else None
        )
        policy = (
            retry
            if retry is None or isinstance(retry, RetryPolicy)
            else retry(self.clock, self.sleeper, self.tracer)
        )
        self.executor = ToolExecutor(
            self.registry,
            cache=self.cache,
            governor=self.governor,
            limiter=self.limiter,
            tracer=self.tracer,
            task_budget=self.task,
            breaker=breaker,
            retry=policy,
            clock=self.clock,
            stale_if_error=stale_if_error,
            faults=faults,
        )

    def close(self) -> None:
        """Release both databases."""
        with contextlib.suppress(sqlite3.Error, Exception):
            if self.cache is not None:
                self.cache.close()
            self.store.close()


@pytest.fixture
def harness() -> Iterator[Harness]:
    """A plain harness over a local echo tool."""
    instance = Harness(EchoTool())
    yield instance
    instance.close()


# --------------------------------------------------------------------------- acceptance
async def test_a_tool_flows_through_the_whole_pipeline_and_emits_a_trace() -> None:
    """The P05 acceptance criterion, asserted end to end.

    One call on a cached, quota-metered, rate-limited tool must produce a successful result with
    provenance, spend the provider's allowance, pace through the limiter, populate the cache, and
    leave exactly one ``tool_call`` span carrying the pipeline's observable facts.
    """
    tool = echo_class(provider="tavily", cache_class="web_search")()
    harness = Harness(
        tool,
        entries={"echo": ManifestEntry(cost_credits=1)},
        with_limiter=True,
        with_tracer=True,
        task=True,
    )
    try:
        result = await harness.executor.execute("echo", ARGS)

        assert result.status is ToolStatus.OK
        assert result.data == {"echoed": "hi", "length": 2}
        assert result.provenance, "a successful result must cite its source"
        assert result.cache_hit is False
        assert [record.outcome for record in result.attempts] == [AttemptOutcome.SUCCESS]

        assert harness.store.used("tavily", "credits", "month") == 1
        assert harness.store.used("tavily", "requests", "day") == 1
        assert harness.cache is not None
        assert harness.cache.size() == 1
        assert harness.task is not None
        assert harness.task.budgets.logical_calls_used == 1
        assert harness.task.budgets.attempts_used == 1

        assert harness.tracer is not None
        spans = harness.tracer.spans
        assert len(spans) == 1
        span = spans[0]
        assert span.kind is SpanKind.TOOL_CALL
        assert span.name == "echo"
        assert span.component == "tools"
        assert span.status is SpanStatus.OK
        assert span.attrs["provider"] == "tavily"
        assert span.attrs["cache_class"] == "web_search"
        assert span.attrs["breaker_state"] == "closed"
        assert span.attrs["status"] == "ok"
        assert span.attrs["cache_hit"] is False
        assert span.attrs["attempts"] == 1
    finally:
        harness.close()


async def test_the_tool_receives_a_validated_model_not_a_raw_mapping(harness: Harness) -> None:
    """``run`` is contracted to receive a model, so every tool can rely on its invariants."""
    await harness.executor.execute("echo", {"message": "hi", "repeat": 3})
    tool = harness.registry.tool("echo")
    assert isinstance(tool, EchoTool)
    assert tool.calls[0].repeat == 3


# --------------------------------------------------------------------------- step 1: validation
async def test_invalid_arguments_produce_an_error_result_without_calling_the_tool(
    harness: Harness,
) -> None:
    """A malformed call must not reach the tool, the cache or the provider."""
    result = await harness.executor.execute("echo", {"repeat": 2})
    assert result.status is ToolStatus.ERROR
    assert result.attempts[0].outcome is AttemptOutcome.MALFORMED
    tool = harness.registry.tool("echo")
    assert isinstance(tool, EchoTool)
    assert tool.calls == []


async def test_a_validation_failure_does_not_spend_provider_quota() -> None:
    """The reason validation is step 1 rather than step 4."""
    harness = Harness(echo_class(provider="fmp", cache_class="web_search")())
    try:
        await harness.executor.execute("echo", {"repeat": 2})
        assert harness.store.used("fmp", "requests", "day") == 0
    finally:
        harness.close()


async def test_an_unregistered_tool_raises_rather_than_returning_a_result(
    harness: Harness,
) -> None:
    """Asking for a tool that does not exist is a planning bug, not a data problem."""
    with pytest.raises(ToolNotFoundError):
        await harness.executor.execute("nonesuch", ARGS)


async def test_a_locked_tool_raises() -> None:
    """Same reasoning in progression mode."""
    harness = Harness(echo_class(unlock_after_challenge=5)(), run_mode=RunMode.PROGRESSION)
    try:
        with pytest.raises(ToolNotFoundError, match="unlocks after challenge 5"):
            await harness.executor.execute("echo", ARGS)
    finally:
        harness.close()


# --------------------------------------------------------------------------- step 2: cache
async def test_a_second_identical_call_is_served_from_cache() -> None:
    """The headline saving: on free tiers the quickest way to exhaust a quota is to ask twice."""
    tool = echo_class(provider="fmp", cache_class="web_search")()
    harness = Harness(tool)
    try:
        first = await harness.executor.execute("echo", ARGS)
        second = await harness.executor.execute("echo", ARGS)

        assert first.cache_hit is False
        assert second.cache_hit is True
        assert second.data == first.data
        assert len(tool.calls) == 1
        assert harness.store.used("fmp", "requests", "day") == 1
    finally:
        harness.close()


async def test_a_cache_hit_records_no_attempts() -> None:
    """A hit made no network attempt, and the model forbids claiming otherwise."""
    harness = Harness(echo_class(cache_class="web_search")())
    try:
        await harness.executor.execute("echo", ARGS)
        second = await harness.executor.execute("echo", ARGS)
        assert second.attempts == ()
        assert second.confidence_penalty == 0.0
    finally:
        harness.close()


async def test_the_cache_key_ignores_which_defaults_were_spelled_out() -> None:
    """Two calls differing only in an explicit default are one logical call, so one entry."""
    tool = echo_class(cache_class="web_search")()
    harness = Harness(tool)
    try:
        await harness.executor.execute("echo", {"message": "hi"})
        second = await harness.executor.execute("echo", {"message": "hi", "repeat": 1})
        assert second.cache_hit is True
        assert len(tool.calls) == 1
    finally:
        harness.close()


async def test_a_never_cached_class_is_called_every_time(harness: Harness) -> None:
    """`calculation` maps to null: recomputing beats risking a stale result on a near-miss hash."""
    await harness.executor.execute("echo", ARGS)
    second = await harness.executor.execute("echo", ARGS)
    assert second.cache_hit is False
    assert harness.cache is not None
    assert harness.cache.size() == 0


async def test_a_per_call_cache_class_overrides_the_spec() -> None:
    """One tool can return data with different lifetimes (TD-021)."""
    harness = Harness(EchoTool())
    try:
        await harness.executor.execute("echo", ARGS, cache_class="web_search")
        assert harness.cache is not None
        assert harness.cache.size() == 1
    finally:
        harness.close()


async def test_bypass_cache_skips_the_lookup_but_still_stores() -> None:
    """For a verification pass that must not be satisfied by the entry it is checking."""
    tool = echo_class(cache_class="web_search")()
    harness = Harness(tool)
    try:
        await harness.executor.execute("echo", ARGS)
        second = await harness.executor.execute("echo", ARGS, bypass_cache=True)
        assert second.cache_hit is False
        assert len(tool.calls) == 2
    finally:
        harness.close()


async def test_a_cache_hit_does_not_consult_the_breaker_or_spend_quota() -> None:
    """An open breaker must not deny a free, already-fetched answer: that is the step order."""
    tool = echo_class(provider="fmp", cache_class="web_search")()
    harness = Harness(tool)
    try:
        await harness.executor.execute("echo", ARGS)
        harness.executor._breaker = OpenBreaker()
        second = await harness.executor.execute("echo", ARGS)
        assert second.cache_hit is True
        assert second.status is ToolStatus.OK
        assert harness.store.used("fmp", "requests", "day") == 1
    finally:
        harness.close()


async def test_a_disabled_cache_calls_the_tool_every_time() -> None:
    """``cache=None`` is a run-level switch, distinct from a tool declaring no cache class."""
    tool = echo_class(cache_class="web_search")()
    harness = Harness(tool, with_cache=False)
    try:
        await harness.executor.execute("echo", ARGS)
        second = await harness.executor.execute("echo", ARGS)
        assert second.cache_hit is False
        assert len(tool.calls) == 2
    finally:
        harness.close()


# --------------------------------------------------------------------------- step 3: breaker
async def test_an_open_breaker_refuses_before_spending_quota() -> None:
    """ERR-003: the breaker exists to stop one dead tool draining the allowance."""
    tool = echo_class(provider="fmp", cache_class="web_search")()
    harness = Harness(tool, breaker=OpenBreaker())
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.ERROR
        assert result.attempts[0].outcome is AttemptOutcome.CIRCUIT_OPEN
        assert harness.store.used("fmp", "requests", "day") == 0
        assert tool.calls == []
    finally:
        harness.close()


async def test_the_default_breaker_is_inert_but_counts(harness: Harness) -> None:
    """Deliberately inert until P35 (TD-002), yet observable so the swap is verifiable."""
    breaker = harness.executor.breaker
    assert isinstance(breaker, AlwaysClosedBreaker)
    await harness.executor.execute("echo", ARGS)
    assert breaker.successes("echo") == 1
    assert breaker.failures("echo") == 0


async def test_a_failure_is_recorded_against_the_breaker() -> None:
    """The counts are what P35 will trip on."""
    harness = Harness(FailingTool())
    try:
        await harness.executor.execute("always_fails", ARGS)
        breaker = harness.executor.breaker
        assert isinstance(breaker, AlwaysClosedBreaker)
        assert breaker.failures("always_fails") == 1
    finally:
        harness.close()


# --------------------------------------------------------------------------- step 4: budget
async def test_an_exhausted_provider_allowance_refuses_the_call() -> None:
    """Refused before the call, so the provider's own limit is never actually reached."""
    harness = Harness(echo_class(provider="fmp", cache_class="web_search")())
    try:
        assert harness.governor is not None
        harness.governor.consume("fmp", requests=250)
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.ERROR
        assert result.attempts[0].outcome is AttemptOutcome.BUDGET_EXHAUSTED
    finally:
        harness.close()


async def test_a_quota_refusal_does_not_spend_the_runs_logical_call_budget() -> None:
    """It never reached a provider; charging the research budget too would double-count."""
    harness = Harness(echo_class(provider="fmp", cache_class="web_search")(), task=True)
    try:
        assert harness.governor is not None
        harness.governor.consume("fmp", requests=250)
        await harness.executor.execute("echo", ARGS)
        assert harness.task is not None
        assert harness.task.budgets.logical_calls_used == 0
    finally:
        harness.close()


async def test_a_local_tool_is_not_metered_against_any_provider(harness: Harness) -> None:
    """A tool with no provider spends no external quota, so the governor is not consulted."""
    await harness.executor.execute("echo", ARGS)
    assert harness.store.used("fmp", "requests", "day") == 0


async def test_credits_and_requests_are_both_billed() -> None:
    """Tavily bills credits; counting requests alone would exhaust the pool unnoticed (R8)."""
    harness = Harness(
        echo_class(provider="tavily", cache_class="calculation")(),
        entries={"echo": ManifestEntry(cost_credits=1)},
    )
    try:
        await harness.executor.execute("echo", ARGS)
        assert harness.store.used("tavily", "credits", "month") == 1
        assert harness.store.used("tavily", "requests", "day") == 1
    finally:
        harness.close()


async def test_a_failed_attempt_is_still_billed_to_the_provider() -> None:
    """A 429 moved the provider's own counter, so our counter must move too."""
    harness = Harness(FailingTool())
    try:
        harness.registry.unregister("always_fails")

        class PaidFailure(FailingTool):
            """A failing tool that costs quota."""

            name = "paid_failure"
            provider = "fmp"

        harness.registry.register(PaidFailure())
        await harness.executor.execute("paid_failure", ARGS)
        assert harness.store.used("fmp", "requests", "day") == 1
    finally:
        harness.close()


async def test_the_logical_call_budget_stops_an_expanding_plan() -> None:
    """ADR-007: the cap is what stops a plan growing until the free tier is gone."""
    harness = Harness(EchoTool(), task=True)
    try:
        for index in range(4):
            await harness.executor.execute("echo", {"message": f"m{index}"})
        with pytest.raises(BudgetExhaustedError, match="logical-call budget spent"):
            await harness.executor.execute("echo", {"message": "one too many"})
    finally:
        harness.close()


async def test_a_passed_deadline_refuses_the_call() -> None:
    """An urgent run degrades on time rather than overrunning its SLA (PRD §7)."""
    harness = Harness(EchoTool(), task=True)
    try:
        harness.clock.advance(3601)
        with pytest.raises(BudgetExhaustedError, match="task deadline passed"):
            await harness.executor.execute("echo", ARGS)
    finally:
        harness.close()


# --------------------------------------------------------------------------- step 5: rate limit
async def test_a_paced_provider_delays_rather_than_failing() -> None:
    """A rate limit is a wait, not a refusal; conflating them would look like an outage."""
    harness = Harness(echo_class(provider="sec", cache_class="calculation")(), with_limiter=True)
    try:
        for index in range(5):
            await harness.executor.execute("echo", {"message": f"m{index}"})
        assert harness.sleeper.total == 0.0
        result = await harness.executor.execute("echo", {"message": "sixth"})
        assert result.status is ToolStatus.OK
        assert harness.sleeper.total == pytest.approx(0.2)
        assert result.attempts[0].delay_ms == 200
    finally:
        harness.close()


async def test_a_pacing_wait_longer_than_the_deadline_is_refused() -> None:
    """The limiter must not silently burn an urgent run's remaining time."""
    harness = Harness(
        echo_class(provider="tavily", cache_class="calculation")(),
        with_limiter=True,
        task=True,
    )
    try:
        # tavily is 60/min = 1/s with capacity 1, so the second call needs a one-second wait.
        await harness.executor.execute("echo", {"message": "first"})
        assert harness.task is not None
        harness.task.budgets.deadline = harness.clock.now()
        with pytest.raises(BudgetExhaustedError):
            await harness.executor.execute("echo", {"message": "second"})
    finally:
        harness.close()


async def test_an_unpaced_provider_is_not_delayed() -> None:
    """A provider publishing no rate is a disclosed gap (TD-012), not an assumed free-for-all."""
    harness = Harness(echo_class(provider="fmp", cache_class="calculation")(), with_limiter=True)
    try:
        for index in range(20):
            await harness.executor.execute("echo", {"message": f"m{index}"})
        assert harness.sleeper.total == 0.0
    finally:
        harness.close()


# --------------------------------------------------------------------------- step 6: timeout
async def test_a_tool_that_overruns_its_timeout_is_cut_off() -> None:
    """Blueprint §6 gives every tool a ceiling; without it a hung provider stalls the run."""
    tool = SlowTool()
    harness = Harness(tool)
    try:
        result = await harness.executor.execute("slow", ARGS)
        assert result.status is ToolStatus.ERROR
        assert result.attempts[0].outcome is AttemptOutcome.TIMEOUT
        assert tool.started == 1
    finally:
        harness.close()


async def test_the_timeout_comes_from_the_manifest_not_the_class() -> None:
    """Which is what lets an operator extend a tight timeout without a code change."""
    harness = Harness(SlowTool(), entries={"slow": ManifestEntry(timeout_s=30.0)})
    try:
        assert harness.registry.spec("slow").timeout_s == 30.0
    finally:
        harness.close()


# --------------------------------------------------------------------------- step 7: output
async def test_a_payload_violating_the_output_schema_is_an_error_not_a_result() -> None:
    """A tool returning a shape its own contract rejects must fail loudly."""
    harness = Harness(WrongOutputTool())
    try:
        result = await harness.executor.execute("wrong_output", ARGS)
        assert result.status is ToolStatus.ERROR
        assert result.attempts[0].outcome is AttemptOutcome.MALFORMED
    finally:
        harness.close()


async def test_a_successful_result_without_provenance_is_rejected() -> None:
    """Every report statement must be traceable to a source (Blueprint §5)."""
    harness = Harness(NoProvenanceTool())
    try:
        result = await harness.executor.execute("no_provenance", ARGS)
        assert result.status is ToolStatus.ERROR
        assert "provenance" in (result.error or "")
    finally:
        harness.close()


async def test_an_invalid_payload_is_not_cached() -> None:
    """Caching a rejected payload would serve the same bad data without re-detecting it."""
    harness = Harness(
        WrongOutputTool(), entries={"wrong_output": ManifestEntry(cache_class="web_search")}
    )
    try:
        await harness.executor.execute("wrong_output", ARGS)
        assert harness.cache is not None
        assert harness.cache.size() == 0
    finally:
        harness.close()


# --------------------------------------------------------------------------- failure results
async def test_a_failing_tool_produces_an_error_result_rather_than_raising() -> None:
    """ERR-004: one dead source must not abort a plan that could degrade instead."""
    harness = Harness(FailingTool())
    try:
        result = await harness.executor.execute("always_fails", ARGS)
        assert result.status is ToolStatus.ERROR
        assert result.error is not None
        assert result.data == {}
        assert result.attempts[0].error_class == "transient"
    finally:
        harness.close()


async def test_an_error_result_never_carries_invented_data() -> None:
    """The failure mode CLAUDE.md §0.2 exists to prevent."""
    harness = Harness(FailingTool())
    try:
        result = await harness.executor.execute("always_fails", ARGS)
        assert result.data == {}
        assert result.provenance == ()
        assert result.succeeded is False
    finally:
        harness.close()


async def test_the_error_span_records_the_failure() -> None:
    """AB-2 counts recovered errors, so a handled failure must still appear in the trace."""
    harness = Harness(FailingTool(), with_tracer=True)
    try:
        await harness.executor.execute("always_fails", ARGS)
        assert harness.tracer is not None
        assert harness.tracer.spans[0].attrs["status"] == "error"
    finally:
        harness.close()


# --------------------------------------------------------------------------- stale-if-error
async def test_an_expired_entry_is_served_when_the_live_call_fails_and_is_flagged() -> None:
    """Serving stale data beats failing the step, but only because the report says so."""
    harness = Harness(
        FailingTool(), entries={"always_fails": ManifestEntry(cache_class="web_search")}
    )
    try:
        assert harness.cache is not None
        key = cache_key("always_fails", ARGS)
        harness.cache.set(
            key,
            tool="always_fails",
            payload={"echoed": "old", "length": 3},
            cache_class="web_search",
        )
        harness.clock.advance(7200)

        result = await harness.executor.execute("always_fails", ARGS)

        assert result.status is ToolStatus.OK
        assert result.cache_hit is True
        assert result.data == {"echoed": "old", "length": 3}
        assert result.confidence_penalty == pytest.approx(0.1)
    finally:
        harness.close()


async def test_stale_if_error_can_be_switched_off_by_policy() -> None:
    """A run that must not report stale figures turns it off and gets a failure instead."""
    harness = Harness(
        FailingTool(),
        entries={"always_fails": ManifestEntry(cache_class="web_search")},
        stale_if_error=False,
    )
    try:
        assert harness.cache is not None
        harness.cache.set(
            cache_key("always_fails", ARGS),
            tool="always_fails",
            payload={"echoed": "old", "length": 3},
            cache_class="web_search",
        )
        harness.clock.advance(7200)
        result = await harness.executor.execute("always_fails", ARGS)
        assert result.status is ToolStatus.ERROR
    finally:
        harness.close()


async def test_a_quota_refusal_can_also_be_answered_from_a_stale_entry() -> None:
    """An exhausted allowance is exactly when the expired entry is worth more than a failure."""
    harness = Harness(echo_class(provider="fmp", cache_class="web_search")())
    try:
        assert harness.cache is not None
        assert harness.governor is not None
        harness.cache.set(
            cache_key("echo", ARGS),
            tool="echo",
            payload={"echoed": "old", "length": 3},
            cache_class="web_search",
        )
        harness.clock.advance(7200)
        harness.governor.consume("fmp", requests=250)

        result = await harness.executor.execute("echo", ARGS)

        assert result.cache_hit is True
        assert result.confidence_penalty > 0
    finally:
        harness.close()


async def test_a_failure_with_no_cached_entry_at_all_is_reported_as_a_failure() -> None:
    """Nothing is invented when there is nothing to serve."""
    harness = Harness(
        FailingTool(), entries={"always_fails": ManifestEntry(cache_class="web_search")}
    )
    try:
        result = await harness.executor.execute("always_fails", ARGS)
        assert result.status is ToolStatus.ERROR
    finally:
        harness.close()


# --------------------------------------------------------------------------- hooks
async def test_the_default_retry_policy_makes_exactly_one_attempt() -> None:
    """Inert until P33 (TD-001): nothing may claim recovery it does not have."""
    tool = FailingTool()
    harness = Harness(tool)
    try:
        assert isinstance(harness.executor._retry, NoRetryPolicy)
        await harness.executor.execute("always_fails", ARGS)
        assert tool.attempts == 1
    finally:
        harness.close()


async def test_an_executor_without_a_tracer_still_runs(harness: Harness) -> None:
    """Tracing is optional, and its absence must not change the result."""
    assert harness.tracer is None
    result = await harness.executor.execute("echo", ARGS)
    assert result.status is ToolStatus.OK


async def test_an_executor_without_a_governor_runs_local_tools() -> None:
    """Correct only for a registry of purely local tools, and it must not crash."""
    harness = Harness(EchoTool(), with_governor=False)
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.OK
    finally:
        harness.close()


async def test_the_stale_policy_defaults_to_the_manifests() -> None:
    """Policy lives in the manifest, so the executor must read it rather than hardcode one."""
    manifest = ToolManifest(stale_if_error=False, stale_confidence_penalty=0.25)
    registry = ToolRegistry(manifest=manifest)
    registry.register(EchoTool())
    executor = ToolExecutor(registry)
    assert executor._gate.stale_if_error is False
    assert executor._gate.stale_penalty == pytest.approx(0.25)


# --------------------------------------------------------------------------- latency
async def test_latency_is_measured_on_the_monotonic_clock() -> None:
    """Wall time can jump; a latency that went backwards would corrupt every metric."""
    harness = Harness(EchoTool())
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.latency_ms >= 0
        assert result.attempts[0].latency_ms >= 0
    finally:
        harness.close()


async def test_a_task_budget_is_optional() -> None:
    """A single ad-hoc call need not carry a whole run's allowance."""
    harness = Harness(EchoTool())
    try:
        assert harness.task is None
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.OK
    finally:
        harness.close()


async def test_an_unbounded_budget_has_no_deadline_to_breach() -> None:
    """A budget with no deadline must not be read as having no time left."""
    registry = ToolRegistry(manifest=ToolManifest())
    registry.register(EchoTool())
    task = TaskBudget(
        Budgets(max_logical_calls=5, max_attempts=10, max_tokens=1000), clock=FakeClock()
    )
    executor = ToolExecutor(registry, task_budget=task)
    result = await executor.execute("echo", ARGS)
    assert result.status is ToolStatus.OK


# --------------------------------------------------------------------------- cache failures
async def test_a_broken_cache_read_falls_through_to_the_live_source() -> None:
    """A cache failure costs quota, never correctness: raising here would abort a usable run."""
    tool = echo_class(cache_class="web_search")()
    harness = Harness(tool)
    try:
        assert harness.cache is not None
        harness.cache.close()  # every read now raises CacheError

        result = await harness.executor.execute("echo", ARGS)

        assert result.status is ToolStatus.OK
        assert result.cache_hit is False
        assert len(tool.calls) == 1
    finally:
        harness.close()


async def test_a_broken_cache_write_does_not_fail_a_successful_call() -> None:
    """The data was fetched; losing the chance to cache it is not a reason to discard it."""
    harness = Harness(echo_class(cache_class="web_search")())
    try:
        assert harness.cache is not None
        harness.cache.close()
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.OK
    finally:
        harness.close()


async def test_a_broken_cache_cannot_supply_a_stale_fallback() -> None:
    """With no readable cache there is nothing to serve, and nothing is invented."""
    harness = Harness(
        FailingTool(), entries={"always_fails": ManifestEntry(cache_class="web_search")}
    )
    try:
        assert harness.cache is not None
        harness.cache.close()
        result = await harness.executor.execute("always_fails", ARGS)
        assert result.status is ToolStatus.ERROR
    finally:
        harness.close()


async def test_a_partial_result_is_validated_and_kept_as_partial() -> None:
    """PARTIAL means "some data, gap disclosed" — it must not be promoted or discarded."""

    class PartialTool(EchoTool):
        """A tool that returns some of what was asked for."""

        name = "partial"

        async def run(self, args: BaseModel) -> ToolResult:
            """Return a valid payload flagged partial."""
            del args
            return ToolResult(
                tool=self.name,
                status=ToolStatus.PARTIAL,
                data={"echoed": "hi", "length": 2},
                provenance=(
                    Provenance(
                        tool=self.name,
                        doc_type=DocType.CALCULATION,
                        tier=1,
                        retrieved_at=datetime(2026, 10, 2, 12, 0, tzinfo=UTC),
                    ),
                ),
            )

    harness = Harness(PartialTool())
    try:
        result = await harness.executor.execute("partial", ARGS)
        assert result.status is ToolStatus.PARTIAL
        assert result.succeeded is True
    finally:
        harness.close()


# --------------------------------------------------------------------------- concurrency
async def test_concurrent_calls_share_the_cache_quota_and_budget_safely() -> None:
    """Bounded-parallel retrieval (PRD §27) fans out, so every shared counter is touched at once.

    Twelve distinct calls run together over one cache, one quota store and one task budget. The
    assertion is that the totals add up exactly: a lost update here would under-report spend, which
    is the one direction a budget governor must never err in.
    """
    tool = echo_class(provider="fmp", cache_class="web_search")()
    harness = Harness(tool, task=True)
    try:
        assert harness.task is not None
        harness.task.budgets.max_attempts = 50
        harness.task.budgets.max_logical_calls = 50

        results = await asyncio.gather(
            *(harness.executor.execute("echo", {"message": f"m{index}"}) for index in range(12))
        )

        assert all(result.status is ToolStatus.OK for result in results)
        assert len(tool.calls) == 12
        assert harness.store.used("fmp", "requests", "day") == 12
        assert harness.cache is not None
        assert harness.cache.size() == 12
        assert harness.task.budgets.logical_calls_used == 12
    finally:
        harness.close()


async def test_concurrent_identical_calls_all_return_the_same_answer() -> None:
    """A race between two writers of the same key must not corrupt either reader's result."""
    harness = Harness(echo_class(cache_class="web_search")())
    try:
        results = await asyncio.gather(*(harness.executor.execute("echo", ARGS) for _ in range(8)))
        assert {result.data["echoed"] for result in results} == {"hi"}
        assert harness.cache is not None
        assert harness.cache.size() == 1
    finally:
        harness.close()


# --------------------------------------------------------------------------- error classification
async def test_a_timeout_is_classified_transient_so_it_can_be_retried() -> None:
    """P05 recorded a timeout as *permanent*, which would stop ERR-001 ever retrying one.

    ``asyncio.wait_for`` raises the builtin ``TimeoutError``, which carries no ``ErrorClass``, and
    ``failure_result`` treats an unknown exception as permanent — correctly, since an exception that
    never declared itself retryable must not be retried on a guess. The fix is to wrap it in
    :class:`~ara.errors.ToolTimeoutError` at the point the timeout is detected.
    """
    harness = Harness(SlowTool())
    try:
        result = await harness.executor.execute("slow", ARGS)
        assert result.attempts[0].outcome is AttemptOutcome.TIMEOUT
        assert result.attempts[0].error_class == ErrorClass.TRANSIENT.value
    finally:
        harness.close()


@pytest.mark.parametrize(
    ("exception", "outcome", "error_class"),
    [
        (
            ToolTimeoutError("slow", tool="t"),
            AttemptOutcome.TIMEOUT,
            ErrorClass.TRANSIENT,
        ),
        (
            ToolRateLimitError("429", tool="t", status_code=429),
            AttemptOutcome.RATE_LIMITED,
            ErrorClass.TRANSIENT,
        ),
        (
            ToolUnavailableError("503", tool="t", status_code=503),
            AttemptOutcome.SERVER_ERROR,
            ErrorClass.TRANSIENT,
        ),
        (
            ToolAuthError("401", tool="t", status_code=401),
            AttemptOutcome.AUTH_ERROR,
            ErrorClass.PERMANENT,
        ),
        (
            SchemaValidationError("bad shape"),
            AttemptOutcome.MALFORMED,
            ErrorClass.PERMANENT,
        ),
        (StaleDataError("too old"), AttemptOutcome.DATA_QUALITY, ErrorClass.QUALITY),
        (DataQualityError("nothing usable"), AttemptOutcome.DATA_QUALITY, ErrorClass.QUALITY),
        (
            QuotaExhaustedError("spent", tool="t"),
            AttemptOutcome.BUDGET_EXHAUSTED,
            ErrorClass.QUOTA,
        ),
        (
            CircuitOpenError("open", tool="t"),
            AttemptOutcome.CIRCUIT_OPEN,
            ErrorClass.TRANSIENT,
        ),
    ],
)
def test_each_error_type_classifies_to_its_own_outcome(
    exception: AraError, outcome: AttemptOutcome, error_class: ErrorClass
) -> None:
    """Classification is by exception *type*, so each type must reach a distinct outcome.

    A 429 reported as a generic server error would make the rate-limit metrics under-count and would
    send the P33 backoff policy down the wrong branch.
    """
    result = failure_result("t", exception, latency_ms=5)
    assert result.attempts[0].outcome is outcome
    assert result.attempts[0].error_class == error_class.value


def test_an_unrecognised_exception_is_treated_as_permanent() -> None:
    """Retrying an exception that never declared itself retryable would be a guess."""
    result = failure_result("t", RuntimeError("something else"), latency_ms=1)
    assert result.attempts[0].error_class == ErrorClass.PERMANENT.value
    assert result.attempts[0].outcome is AttemptOutcome.SERVER_ERROR


def test_a_subclass_is_classified_before_its_base() -> None:
    """``ToolTimeoutError`` subclasses ``ToolExecutionError``, so table order decides the result."""
    specific = failure_result("t", ToolTimeoutError("slow", tool="t"), latency_ms=1)
    general = failure_result("t", ToolExecutionError("other", tool="t"), latency_ms=1)
    assert specific.attempts[0].outcome is AttemptOutcome.TIMEOUT
    assert general.attempts[0].outcome is AttemptOutcome.SERVER_ERROR


def test_the_executor_satisfies_the_tool_runner_protocol() -> None:
    """So the fault injector can wrap it without the graph knowing which one it holds."""
    harness = Harness(EchoTool())
    try:
        assert isinstance(harness.executor, ToolRunner)
    finally:
        harness.close()
