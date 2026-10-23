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

import pytest

from ara.errors import (
    BudgetExhaustedError,
    ToolNotFoundError,
)
from ara.models.enums import (
    AttemptOutcome,
    SpanKind,
    SpanStatus,
    ToolStatus,
)
from ara.resilience import AlwaysClosedBreaker
from tests.fixtures.tools import (
    EchoTool,
    FailingTool,
    NoProvenanceTool,
    SlowTool,
    WrongOutputTool,
    echo_class,
)
from tests.unit.test_tool_executor_support import (
    ARGS,
    Harness,
    OpenBreaker,
    harness,  # noqa: F401
)
from tools.base import RunMode
from tools.manifest import ManifestEntry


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
