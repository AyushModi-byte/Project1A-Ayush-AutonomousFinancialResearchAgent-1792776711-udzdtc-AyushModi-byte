"""The error handler: classify a failure, decide the recovery, record it (P32; PRD §46, §9).

:mod:`ara.error_policy` says what a failure *is* and what the table recommends. This module is the
agent-side dispatcher built on it:

* :meth:`ErrorHandler.decide` turns a classification and the situation (how many retries are
  spent, whether time is left, whether a fallback or memory can answer) into the concrete next step
  - retry after a wait, re-fetch, switch to the fallback chain, use the stale value flagged, answer
  from memory, or degrade the step. It does not execute anything: retry is P33's policy, the
  breaker P35's, the chain walk P34's, and each is reached through a hook that is inert until then.
* :meth:`ErrorHandler.record` builds the :class:`~ara.models.runtime.ErrorRecord` that metric AB-2
  counts, and :meth:`ErrorHandler.reconcile` settles which of a step's errors were *recovered*: an
  error counts as recovered only when a later call in the same step produced usable data, or memory
  answered, and the record names how. Nothing is marked recovered on optimism.

**Disclosure.** The policy's disclosure column governs a *recovered* error (a retry that worked is
trace-only; a fallback that served is disclosed). An error that was not recovered is always
disclosed, because an undisclosed unrecovered error is a silent gap (PRD §54; the record model
refuses it).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Protocol

from pydantic import Field

from ara.clock import Clock
from ara.error_policy import (
    Classification,
    Disclosure,
    ErrorKind,
    ErrorPolicy,
    RecoveryAction,
    default_error_policy,
)
from ara.ids import IdFactory
from ara.models.base import AraModel
from ara.models.enums import AttemptOutcome, ErrorClass, ToolStatus
from ara.models.evidence import ToolCallRecord, ToolResult
from ara.models.runtime import ErrorRecord

__all__ = [
    "ErrorHandler",
    "FallbackHook",
    "NoFallback",
    "RecoveryContext",
    "RecoveryDecision",
]

#: Actions that continue with lower-quality data, and therefore cost the configured penalty.
_PENALISED: Final[frozenset[RecoveryAction]] = frozenset(
    {
        RecoveryAction.FALLBACK,
        RecoveryAction.USE_FLAGGED,
        RecoveryAction.MEMORY_ONLY,
        RecoveryAction.DEGRADE_STEP,
    }
)
#: Recovery methods that put a different source in front of the reader (Blueprint §9 "only if
#: fallback used").
_VISIBLE_METHODS: Final[tuple[str, ...]] = ("fallback", "alternative", "memory")


class FallbackHook(Protocol):
    """Tells the dispatcher whether a fallback exists for a failing tool (P34 implements it)."""

    def has_fallback(self, tool: str, kind: ErrorKind) -> bool:
        """Return True when the chain has another source to try for ``tool``."""
        ...


class NoFallback:
    """The inert default: there is no chain yet, so nothing is ever claimed to be a fallback.

    Registered as TD-179. The decision then falls to memory or to degrading the step, which is
    what actually happens today.
    """

    __slots__ = ()

    def has_fallback(self, tool: str, kind: ErrorKind) -> bool:
        """Return False always."""
        del tool, kind
        return False


@dataclass(frozen=True, slots=True)
class RecoveryContext:
    """The situation a failure happened in."""

    tool: str | None = None
    retries_used: int = 0
    refetches_used: int = 0
    deadline_ok: bool = True
    """False when the task deadline leaves no room for another attempt (PRD §50)."""
    memory_available: bool = False
    breaker_open: bool = False


class RecoveryDecision(AraModel):
    """What to do next about one failure."""

    action: RecoveryAction
    kind: ErrorKind
    reason: str = Field(min_length=1, max_length=300)
    wait_s: float | None = Field(default=None, ge=0.0)
    """A provider-supplied wait (``Retry-After``) the retry policy must honour."""
    penalty: float = Field(ge=0.0, le=1.0)
    mark_unavailable: bool = False
    disclose: Disclosure


class ErrorHandler:
    """Classifies failures, dispatches recovery and builds the error records AB-2 counts.

    Args:
        ids: Source of ``err_`` identifiers.
        clock: Source of ``occurred_at``.
        policy: The error policy; the shipped one by default.
        fallback: Whether a fallback exists for a tool; inert by default (TD-179).
    """

    def __init__(
        self,
        ids: IdFactory,
        clock: Clock,
        policy: ErrorPolicy | None = None,
        fallback: FallbackHook | None = None,
    ) -> None:
        self._ids = ids
        self._clock = clock
        self._policy = policy or default_error_policy()
        self._fallback: FallbackHook = fallback or NoFallback()

    @property
    def policy(self) -> ErrorPolicy:
        """Return the error policy in force."""
        return self._policy

    # ------------------------------------------------------------------ classify
    def classify(self, exc: BaseException) -> Classification:
        """Classify an exception (see :meth:`ErrorPolicy.classify`)."""
        return self._policy.classify(exc)

    def classify_result(self, result: ToolResult) -> Classification:
        """Classify a failed tool result from its last attempt; ``unknown`` if it left no trace."""
        last = result.attempts[-1] if result.attempts else None
        if last is not None and last.error_kind is not None:
            return self._policy.classify_kind(ErrorKind(last.error_kind))
        return self._policy.classify_kind(ErrorKind.UNKNOWN)

    # ------------------------------------------------------------------ dispatch
    def decide(self, classification: Classification, ctx: RecoveryContext) -> RecoveryDecision:
        """Return the next recovery step for ``classification`` in situation ``ctx``."""
        action = classification.action
        if action in {RecoveryAction.RETRY, RecoveryAction.WAIT_RETRY}:
            if ctx.breaker_open:
                return self._exhausted(classification, ctx, "the circuit is open")
            if not ctx.deadline_ok:
                return self._exhausted(classification, ctx, "no time is left for another attempt")
            if ctx.retries_used >= classification.retries:
                return self._exhausted(classification, ctx, "the retries are spent")
            wait = classification.retry_after_s if action is RecoveryAction.WAIT_RETRY else None
            return self._decision(
                classification,
                action,
                f"retry {ctx.retries_used + 1} of {classification.retries}",
                wait,
            )
        if action is RecoveryAction.REFETCH:
            if ctx.refetches_used >= classification.refetches or not ctx.deadline_ok:
                return self._exhausted(classification, ctx, "the re-fetch did not help")
            return self._decision(
                classification, action, "re-fetch once; the response was unusable"
            )
        if action in {
            RecoveryAction.SKIP_TOOL,
            RecoveryAction.MARK_UNAVAILABLE,
            RecoveryAction.FALLBACK,
        }:
            return self._exhausted(classification, ctx, f"{classification.kind.value}: not retried")
        gap_with_chain = (
            action is RecoveryAction.GAP
            and ctx.tool is not None
            and self._fallback.has_fallback(ctx.tool, classification.kind)
        )
        if gap_with_chain:
            return self._decision(classification, RecoveryAction.FALLBACK, "try another source")
        return self._decision(
            classification, action, f"{classification.kind.value}: {action.value}"
        )

    def _exhausted(
        self, classification: Classification, ctx: RecoveryContext, why: str
    ) -> RecoveryDecision:
        """Nothing more to try on this source: the chain, then memory, then degrade the step."""
        if ctx.tool is not None and self._fallback.has_fallback(ctx.tool, classification.kind):
            return self._decision(classification, RecoveryAction.FALLBACK, f"{why}; next source")
        if ctx.memory_available:
            return self._decision(classification, RecoveryAction.MEMORY_ONLY, f"{why}; memory only")
        return self._decision(classification, RecoveryAction.DEGRADE_STEP, f"{why}; no source left")

    def _decision(
        self,
        classification: Classification,
        action: RecoveryAction,
        reason: str,
        wait_s: float | None = None,
    ) -> RecoveryDecision:
        return RecoveryDecision(
            action=action,
            kind=classification.kind,
            reason=reason,
            wait_s=wait_s,
            penalty=classification.penalty if action in _PENALISED else 0.0,
            mark_unavailable=classification.unavailable,
            disclose=classification.disclose,
        )

    @staticmethod
    def stale_penalty(classification: Classification, age_ratio: float) -> float:
        """Return the confidence cost of using stale data (Blueprint §9: -0.1 to -0.3).

        Args:
            classification: The ``stale`` classification.
            age_ratio: How far past its lifetime the value is: 0 is just expired, 1 or more is at
                least twice the allowed age.
        """
        high = (
            classification.penalty_max
            if classification.penalty_max is not None
            else (classification.penalty)
        )
        return round(
            classification.penalty
            + (high - classification.penalty) * min(max(age_ratio, 0.0), 1.0),
            4,
        )

    # ------------------------------------------------------------------ records
    def record(
        self,
        classification: Classification,
        *,
        exception_type: str,
        message: str,
        component: str,
        tool: str | None = None,
        attempts: int = 1,
        span_id: str | None = None,
    ) -> ErrorRecord:
        """Build the (not yet recovered, therefore disclosed) record of a failure."""
        return ErrorRecord(
            error_id=self._ids.error_id(),
            error_class=classification.error_class,
            error_kind=classification.kind.value,
            exception_type=exception_type[:80] or "Error",
            message=message[:1000] or "the operation failed",
            component=component,
            tool=tool,
            occurred_at=self._clock.now(),
            recovered=False,
            attempts=max(attempts, 0),
            disclosed=True,
            trace_span_id=span_id,
        )

    def for_exception(
        self, exc: BaseException, *, component: str, tool: str | None = None, attempts: int = 1
    ) -> ErrorRecord:
        """Classify ``exc`` and record it."""
        message = getattr(exc, "message", None) or str(exc)
        return self.record(
            self.classify(exc),
            exception_type=type(exc).__name__,
            message=message,
            component=component,
            tool=tool,
            attempts=attempts,
        )

    def tool_failure(self, tool: str, result: ToolResult) -> ErrorRecord:
        """Record a failed tool call from its result."""
        last = result.attempts[-1] if result.attempts else None
        return self.record(
            self.classify_result(result),
            exception_type="ToolResultError",
            message=result.error or (last.message if last and last.message else "the tool failed"),
            component="tool_runner",
            tool=tool,
            attempts=len(result.attempts) or 1,
        )

    def step_failure(
        self, exc_type: str, message: str, error_class: ErrorClass, component: str = "executor"
    ) -> ErrorRecord:
        """Record a step that failed, classifying by the exception's name and the class given."""
        classification = self._policy.classify_name(exc_type, error_class)
        return self.record(
            classification, exception_type=exc_type, message=message, component=component
        )

    def recovered(self, record: ErrorRecord, method: str) -> ErrorRecord:
        """Return ``record`` marked recovered by ``method``, disclosed as the policy requires."""
        classification = (
            self._policy.classify_kind(ErrorKind(record.error_kind))
            if record.error_kind
            else self._policy.classify_kind(ErrorKind.UNKNOWN)
        )
        return record.model_copy(
            update={
                "recovered": True,
                "recovery_method": method[:120],
                "disclosed": self._disclosed_when_recovered(classification.disclose, method),
            }
        )

    @staticmethod
    def _disclosed_when_recovered(disclose: Disclosure, method: str) -> bool:
        if disclose is Disclosure.IF_FALLBACK:
            return method.startswith(_VISIBLE_METHODS)
        return disclose not in {Disclosure.TRACE_ONLY, Disclosure.IF_GAP}

    def recovered_in_call(self, tool: str, result: ToolResult) -> tuple[ErrorRecord, ...]:
        """Return the errors a *successful* call recovered from itself (AB-2; TD-180).

        A call that succeeded after failed attempts either retried its way to the answer
        (``retry:<tool>``) or was served by a fallback step (``fallback:<served_by>``); either way
        the failures were real and are recorded, one per tool and kind, marked recovered by the
        method that actually produced the data. A cache hit made no attempts and records nothing.
        """
        if not result.succeeded:
            return ()
        failed = [a for a in result.attempts if a.outcome is not AttemptOutcome.SUCCESS]
        if not failed:
            return ()
        method = (
            f"fallback:{result.served_by}"
            if result.status is ToolStatus.FALLBACK and result.served_by
            else f"retry:{tool}"
        )
        groups: dict[tuple[str, str | None], list[str]] = {}
        for attempt in failed:
            groups.setdefault((attempt.tool, attempt.error_kind), []).append(
                attempt.message or "the attempt failed"
            )
        records: list[ErrorRecord] = []
        for (attempt_tool, kind), messages in groups.items():
            classification = self._policy.classify_kind(
                ErrorKind(kind) if kind else ErrorKind.UNKNOWN
            )
            record = self.record(
                classification,
                exception_type="AttemptFailure",
                message=messages[-1],
                component="tool_runner",
                tool=attempt_tool,
                attempts=len(messages),
            )
            records.append(self.recovered(record, method))
        return tuple(records)

    def reconcile(
        self,
        pending: Sequence[tuple[int, ErrorRecord]],
        calls: Sequence[ToolCallRecord],
        *,
        memory_answered: bool,
    ) -> tuple[ErrorRecord, ...]:
        """Settle which of a step's call errors were recovered (AB-2).

        An error is recovered when a *later* call in the step returned usable data (the same tool:
        ``retry:<tool>``; another: ``alternative:<tool>``) or, failing that, memory answered the
        step (``memory``). Otherwise it stays unrecovered and disclosed.

        Args:
            pending: ``(position, record)``: the number of calls made when the error happened, and
                the record. Calls at or after that position came later.
            calls: The step's calls in order.
            memory_answered: Whether memory answered something in this step.
        """
        settled: list[ErrorRecord] = []
        for position, record in pending:
            later = [c for c in calls[position:] if c.result.succeeded]
            if later:
                same = next((c for c in later if c.tool == record.tool), None)
                method = f"retry:{record.tool}" if same else f"alternative:{later[0].tool}"
                settled.append(self.recovered(record, method))
            elif memory_answered:
                settled.append(self.recovered(record, "memory"))
            else:
                settled.append(record)
        return tuple(settled)
