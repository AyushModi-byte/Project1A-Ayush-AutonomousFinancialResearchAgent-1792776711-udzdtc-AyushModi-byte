"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import BaseModel

from ara.budget import TaskBudget
from ara.cache import cache_key
from ara.errors import (
    AraError,
    CircuitOpenError,
    DataQualityError,
    QuotaExhaustedError,
    SchemaValidationError,
    StaleDataError,
    ToolAuthError,
    ToolExecutionError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.models.enums import (
    AttemptOutcome,
    DocType,
    ErrorClass,
    ToolStatus,
)
from ara.models.evidence import ToolResult
from ara.models.planning import Budgets
from ara.models.primitives import Provenance
from ara.resilience import NoRetryPolicy
from tests.fixtures.tools import (
    EchoTool,
    FailingTool,
    FakeClock,
    SlowTool,
    echo_class,
)
from tests.unit.test_tool_executor_support import (
    ARGS,
    Harness,
    harness,  # noqa: F401
)
from tools.executor import ToolExecutor, ToolRunner, failure_result
from tools.manifest import ManifestEntry, ToolManifest
from tools.tool_registry import ToolRegistry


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
