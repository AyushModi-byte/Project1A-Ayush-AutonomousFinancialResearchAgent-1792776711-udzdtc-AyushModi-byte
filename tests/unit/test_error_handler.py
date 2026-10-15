"""The dispatcher and the error records AB-2 counts (P32)."""

from __future__ import annotations

from datetime import UTC, datetime
from itertools import product

import httpx
import pytest

import ara.errors as errors
from agent.error_handler import (
    ErrorHandler,
    FallbackHook,
    NoFallback,
    RecoveryContext,
)
from ara.error_policy import Disclosure, ErrorKind, RecoveryAction, default_error_policy
from ara.ids import IdFactory
from ara.models.enums import ErrorClass, ToolStatus
from ara.models.evidence import AttemptRecord, ToolCallRecord, ToolResult
from ara.models.runtime import ErrorRecord
from tools.executor import failure_result

NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
POLICY = default_error_policy()


class FixedClock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


class Chain:
    """A fallback hook with a fixed answer."""

    def __init__(self, has: bool) -> None:
        self.has = has
        self.asked: list[tuple[str, ErrorKind]] = []

    def has_fallback(self, tool: str, kind: ErrorKind) -> bool:
        self.asked.append((tool, kind))
        return self.has


def handler(fallback: FallbackHook | None = None) -> ErrorHandler:
    return ErrorHandler(IdFactory(), FixedClock(), fallback=fallback)


def decide(kind: ErrorKind, fallback: bool = False, **ctx: object):  # type: ignore[no-untyped-def]
    classification = POLICY.classify_kind(kind)
    context = RecoveryContext(tool="web_search", **ctx)  # type: ignore[arg-type]
    return handler(Chain(fallback)).decide(classification, context)


# ---------------------------------------------------------------------------- the dispatch table
def test_a_timeout_is_retried_until_the_retries_are_spent_then_the_run_degrades() -> None:
    for used in range(5):
        step = decide(ErrorKind.TIMEOUT, retries_used=used)
        assert step.action is RecoveryAction.RETRY
        assert step.penalty == 0.0
    spent = decide(ErrorKind.TIMEOUT, retries_used=5)
    assert spent.action is RecoveryAction.DEGRADE_STEP
    assert spent.penalty == 0.05


def test_an_exhausted_source_goes_to_the_chain_then_memory_then_degrades() -> None:
    assert decide(ErrorKind.TIMEOUT, fallback=True, retries_used=5).action is (
        RecoveryAction.FALLBACK
    )
    assert decide(ErrorKind.TIMEOUT, retries_used=5, memory_available=True).action is (
        RecoveryAction.MEMORY_ONLY
    )
    assert decide(ErrorKind.TIMEOUT, retries_used=5).action is RecoveryAction.DEGRADE_STEP


def test_a_rate_limit_waits_for_the_providers_hint_before_retrying() -> None:
    exc = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=9.0)
    classification = POLICY.classify(exc)
    step = handler().decide(classification, RecoveryContext(tool="t"))
    assert step.action is RecoveryAction.WAIT_RETRY
    assert step.wait_s == 9.0


def test_a_retry_is_not_attempted_when_the_circuit_is_open_or_time_has_run_out() -> None:
    assert decide(ErrorKind.OUTAGE, breaker_open=True, fallback=True).action is (
        RecoveryAction.FALLBACK
    )
    assert decide(ErrorKind.OUTAGE, deadline_ok=False).action is RecoveryAction.DEGRADE_STEP
    assert "no time" in decide(ErrorKind.OUTAGE, deadline_ok=False).reason


def test_a_quota_exhausted_tool_is_skipped_not_waited_for() -> None:
    step = decide(ErrorKind.QUOTA_EXHAUSTED, fallback=True)
    assert step.action is RecoveryAction.FALLBACK
    assert step.wait_s is None


def test_an_auth_failure_marks_the_tool_unavailable_and_moves_on() -> None:
    step = decide(ErrorKind.AUTH, fallback=True)
    assert step.mark_unavailable
    assert step.action is RecoveryAction.FALLBACK
    assert step.penalty == 0.10
    assert step.disclose is Disclosure.ALWAYS


def test_a_malformed_response_is_refetched_once_then_falls_through() -> None:
    assert decide(ErrorKind.MALFORMED).action is RecoveryAction.REFETCH
    assert decide(ErrorKind.MALFORMED, refetches_used=1, fallback=True).action is (
        RecoveryAction.FALLBACK
    )


def test_stale_data_is_used_flagged_with_its_penalty() -> None:
    step = decide(ErrorKind.STALE)
    assert step.action is RecoveryAction.USE_FLAGGED
    assert step.penalty == 0.10


def test_missing_data_tries_the_chain_and_otherwise_becomes_a_disclosed_gap() -> None:
    assert decide(ErrorKind.MISSING, fallback=True).action is RecoveryAction.FALLBACK
    assert decide(ErrorKind.MISSING).action is RecoveryAction.GAP


@pytest.mark.parametrize(
    ("kind", "action"),
    [
        (ErrorKind.CONTRADICTORY, RecoveryAction.RESOLVE),
        (ErrorKind.HALLUCINATION, RecoveryAction.REMOVE_CLAIM),
        (ErrorKind.CIRCULAR, RecoveryAction.REPLAN),
        (ErrorKind.PREMATURE_TERMINATION, RecoveryAction.CONTINUE_OR_DISCLOSE),
        (ErrorKind.TOTAL_FAILURE, RecoveryAction.DEGRADE_STEP),
        (ErrorKind.BUDGET_EXHAUSTED, RecoveryAction.STOP_RUN),
        (ErrorKind.STORAGE_FAILURE, RecoveryAction.IGNORE),
    ],
)
def test_the_remaining_kinds_dispatch_to_their_matrix_action(
    kind: ErrorKind, action: RecoveryAction
) -> None:
    assert decide(kind).action is action


def test_every_kind_in_every_situation_gets_a_valid_decision() -> None:
    """Exhaustive: no kind x situation raises, retries past the bound, or escapes the action set."""
    h = handler(Chain(True))
    for kind, used, fetched, ok, mem, breaker in product(
        ErrorKind, (0, 3, 5, 9), (0, 1, 2), (True, False), (True, False), (True, False)
    ):
        classification = POLICY.classify_kind(kind)
        step = h.decide(
            classification,
            RecoveryContext("t", used, fetched, ok, mem, breaker),
        )
        assert step.kind is kind
        if step.action in {RecoveryAction.RETRY, RecoveryAction.WAIT_RETRY}:
            assert used < classification.retries
            assert ok
            assert not breaker
        if step.action is RecoveryAction.REFETCH:
            assert fetched < classification.refetches
        assert 0.0 <= step.penalty <= 1.0
        assert step.reason


def test_a_retry_decision_without_a_fallback_hook_never_claims_a_fallback() -> None:
    h = ErrorHandler(IdFactory(), FixedClock())
    assert isinstance(h._fallback, NoFallback)
    step = h.decide(POLICY.classify_kind(ErrorKind.TIMEOUT), RecoveryContext("t", retries_used=5))
    assert step.action is RecoveryAction.DEGRADE_STEP


def test_the_chain_is_only_asked_about_the_failing_tool() -> None:
    chain = Chain(True)
    handler(chain).decide(
        POLICY.classify_kind(ErrorKind.AUTH), RecoveryContext("sec_filing_search")
    )
    assert chain.asked == [("sec_filing_search", ErrorKind.AUTH)]


@pytest.mark.parametrize(
    ("age", "expected"), [(0.0, 0.10), (0.5, 0.20), (1.0, 0.30), (9.0, 0.30), (-1.0, 0.10)]
)
def test_the_stale_penalty_scales_from_a_tenth_to_three_tenths(age: float, expected: float) -> None:
    assert ErrorHandler.stale_penalty(POLICY.classify_kind(ErrorKind.STALE), age) == expected


# -------------------------------------------------------------------------- ErrorRecord fields
def test_a_recorded_exception_carries_every_field_the_ab2_metric_reads() -> None:
    exc = errors.ToolUnavailableError("upstream 503", tool="financial_data_api", status_code=503)
    record = handler().for_exception(
        exc, component="tool_runner", tool="financial_data_api", attempts=3
    )
    assert record.error_id.startswith("err_")
    assert record.error_class is ErrorClass.TRANSIENT
    assert record.error_kind == "outage"
    assert record.exception_type == "ToolUnavailableError"
    assert record.message == "upstream 503"
    assert record.component == "tool_runner"
    assert record.tool == "financial_data_api"
    assert record.occurred_at == NOW
    assert record.attempts == 3
    assert record.recovered is False
    assert record.recovery_method is None
    assert record.disclosed is True  # an unrecovered error is never silent


def test_every_kind_can_be_recorded_and_round_trips_through_json() -> None:
    h = handler()
    for kind in ErrorKind:
        record = h.record(
            POLICY.classify_kind(kind),
            exception_type="X",
            message="something failed",
            component="test",
        )
        assert record.error_kind == kind.value
        assert record.error_class is POLICY.rule(kind).error_class
        assert ErrorRecord.model_validate_json(record.model_dump_json()) == record


def test_a_blank_message_still_produces_a_valid_record() -> None:
    record = handler().record(
        POLICY.classify_kind(ErrorKind.UNKNOWN), exception_type="", message="", component="c"
    )
    assert record.message
    assert record.exception_type


def test_a_long_message_is_cut_to_what_the_model_allows() -> None:
    record = handler().record(
        POLICY.classify_kind(ErrorKind.UNKNOWN),
        exception_type="X" * 500,
        message="m" * 5000,
        component="c",
    )
    assert len(record.message) == 1000
    assert len(record.exception_type) == 80


def test_a_step_failure_is_classified_by_the_name_and_the_class_the_executor_gave() -> None:
    h = handler()
    budget = h.step_failure("BudgetExhaustedError", "stopped", ErrorClass.QUOTA)
    assert budget.error_kind == "budget_exhausted"
    assert budget.component == "executor"
    outage = h.step_failure("LLMError", "the model layer failed", ErrorClass.TRANSIENT)
    assert outage.error_class is ErrorClass.TRANSIENT
    assert outage.error_kind == "outage"
    cap = h.step_failure("IterationCap", "nothing observed", ErrorClass.QUALITY)
    assert cap.error_kind == "missing"


def failed_result(tool: str = "web_search") -> ToolResult:
    return failure_result(tool, errors.ToolTimeoutError("slow", tool=tool), latency_ms=5)


def test_a_failed_tool_result_is_recorded_with_its_kind_and_attempts() -> None:
    record = handler().tool_failure("web_search", failed_result())
    assert record.error_kind == "timeout"
    assert record.error_class is ErrorClass.TRANSIENT
    assert record.tool == "web_search"
    assert record.attempts == 1
    assert record.message == "slow"


def test_a_failed_result_with_no_attempt_trace_is_unknown_not_guessed() -> None:
    bare = ToolResult(tool="t", status=ToolStatus.ERROR, error="it broke")
    record = handler().tool_failure("t", bare)
    assert record.error_kind == "unknown"
    assert record.error_class is ErrorClass.PERMANENT


def test_a_result_carries_its_kind_on_the_attempt() -> None:
    attempt = failed_result().attempts[0]
    assert isinstance(attempt, AttemptRecord)
    assert attempt.error_kind == "timeout"
    assert attempt.error_class == "transient"


# -------------------------------------------------------------------------- recovery and disclosure
def test_recovery_must_name_its_method_and_marks_the_record() -> None:
    h = handler()
    base = h.tool_failure("web_search", failed_result())
    healed = h.recovered(base, "retry:web_search")
    assert healed.recovered
    assert healed.recovery_method == "retry:web_search"
    assert base.recovered is False  # records are immutable


@pytest.mark.parametrize(
    ("kind", "method", "disclosed"),
    [
        (ErrorKind.TIMEOUT, "retry:web_search", False),  # a retry that worked is trace-only
        (ErrorKind.TIMEOUT, "alternative:news_sentiment", True),
        (ErrorKind.TIMEOUT, "fallback:sec_xbrl", True),
        (ErrorKind.TIMEOUT, "memory", True),
        (ErrorKind.OUTAGE, "retry:web_search", True),  # outages are always disclosed
        (ErrorKind.AUTH, "alternative:x", True),
        (ErrorKind.CIRCULAR, "replan", False),
        (ErrorKind.PREMATURE_TERMINATION, "continued", False),
        (ErrorKind.MISSING, "alternative:x", True),
        (ErrorKind.HALLUCINATION, "removed", True),
    ],
)
def test_a_recovered_error_is_disclosed_as_the_policy_requires(
    kind: ErrorKind, method: str, disclosed: bool
) -> None:
    h = handler()
    record = h.record(POLICY.classify_kind(kind), exception_type="X", message="m", component="c")
    assert h.recovered(record, method).disclosed is disclosed


def test_an_unrecovered_error_is_always_disclosed_whatever_the_policy_says() -> None:
    h = handler()
    for kind in ErrorKind:
        record = h.record(
            POLICY.classify_kind(kind), exception_type="X", message="m", component="c"
        )
        assert record.disclosed is True


# ---------------------------------------------------------------------------- reconcile (AB-2)
def call(tool: str, ok: bool, n: int) -> ToolCallRecord:
    result = (
        ToolResult(tool=tool, status=ToolStatus.OK, data={"x": 1}) if ok else failed_result(tool)
    )
    return ToolCallRecord(
        call_id=f"call_{n}",
        step_id="s1",
        tool=tool,
        args_fingerprint=f"{n:012d}",
        reason="test",
        result=result,
        started_at=NOW,
    )


def test_an_error_followed_by_a_success_of_the_same_tool_is_a_recovered_retry() -> None:
    h = handler()
    calls = [call("web_search", False, 1), call("web_search", True, 2)]
    (settled,) = h.reconcile(
        [(1, h.tool_failure("web_search", calls[0].result))], calls, memory_answered=False
    )
    assert settled.recovered
    assert settled.recovery_method == "retry:web_search"


def test_an_error_followed_by_another_tools_success_is_a_recovered_alternative() -> None:
    h = handler()
    calls = [call("web_search", False, 1), call("news_sentiment", True, 2)]
    (settled,) = h.reconcile(
        [(1, h.tool_failure("web_search", calls[0].result))], calls, memory_answered=False
    )
    assert settled.recovered
    assert settled.recovery_method == "alternative:news_sentiment"
    assert settled.disclosed is True


def test_memory_that_answered_the_step_recovers_an_error_nothing_else_did() -> None:
    h = handler()
    calls = [call("web_search", False, 1)]
    (settled,) = h.reconcile(
        [(1, h.tool_failure("web_search", calls[0].result))], calls, memory_answered=True
    )
    assert settled.recovered
    assert settled.recovery_method == "memory"


def test_an_error_nothing_recovered_stays_unrecovered_and_disclosed() -> None:
    h = handler()
    calls = [call("web_search", False, 1), call("news_sentiment", False, 2)]
    pending = [
        (1, h.tool_failure("web_search", calls[0].result)),
        (2, h.tool_failure("news_sentiment", calls[1].result)),
    ]
    first, second = h.reconcile(pending, calls, memory_answered=False)
    assert not first.recovered
    assert not second.recovered
    assert first.disclosed
    assert second.disclosed


def test_a_success_before_the_error_does_not_count_as_its_recovery() -> None:
    h = handler()
    calls = [call("web_search", True, 1), call("web_search", False, 2)]
    (settled,) = h.reconcile(
        [(2, h.tool_failure("web_search", calls[1].result))], calls, memory_answered=False
    )
    assert not settled.recovered


def test_a_partial_or_fallback_result_counts_as_usable_data() -> None:
    h = handler()
    failed = call("web_search", False, 1)
    served = ToolCallRecord(
        call_id="call_2",
        step_id="s1",
        tool="web_search",
        args_fingerprint="000000000002",
        reason="t",
        result=ToolResult(
            tool="web_search",
            status=ToolStatus.FALLBACK,
            data={"x": 1},
            served_by="ddg",
            confidence_penalty=0.05,
        ),
        started_at=NOW,
    )
    (settled,) = h.reconcile(
        [(1, h.tool_failure("web_search", failed.result))], [failed, served], memory_answered=False
    )
    assert settled.recovered


def test_http_status_errors_reach_the_record_with_their_kind() -> None:
    request = httpx.Request("GET", "https://example.test")
    exc = httpx.HTTPStatusError("x", request=request, response=httpx.Response(429, request=request))
    assert handler().for_exception(exc, component="http").error_kind == "rate_limited"
