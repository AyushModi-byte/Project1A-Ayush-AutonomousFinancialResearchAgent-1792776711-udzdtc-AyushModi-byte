"""Mutable state of one step's execution, and the helpers that act on it (P24).

Kept apart from the loop in :mod:`agent.core` so that the loop reads as a loop: here are the
accumulators (:class:`StepState`), the event and failure records, the final conversion into the
immutable :class:`~agent.exec_models.StepRun`, and the trace-span helper.
"""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

from agent.error_handler import ErrorHandler
from agent.exec_models import (
    ExecEvent,
    ExecEventKind,
    StepRun,
    SubstitutionNote,
    ThoughtRecord,
)
from agent.guards import FinishGuard
from ara.models.enums import ErrorClass, SpanKind, StepStatus
from ara.models.evidence import ToolCallRecord
from ara.models.planning import PlanStep
from ara.models.runtime import ErrorRecord
from ara.tracing import Tracer

__all__ = ["MemoryNote", "StepState", "Trace", "add_event", "fail_step", "settle", "to_run"]


@dataclass(frozen=True, slots=True)
class MemoryNote:
    """What the pre-call memory lookup established (for the thought record)."""

    checked: bool = False
    result: str | None = None


@dataclass(slots=True)
class StepState:
    """Accumulators of one step's execution."""

    step: PlanStep
    finish_guard: FinishGuard
    scope: tuple[str, ...] = ()
    """Tickers the run is about, shown to the model when the step names none."""
    thoughts: list[ThoughtRecord] = field(default_factory=list)
    calls: list[ToolCallRecord] = field(default_factory=list)
    subs: list[SubstitutionNote] = field(default_factory=list)
    events: list[ExecEvent] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)
    observations: list[str] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)
    successes: int = 0
    tokens: int = 0
    status: StepStatus | None = None
    summary: str | None = None
    error: ErrorRecord | None = None
    errors: list[tuple[int, ErrorRecord]] = field(default_factory=list)
    """Failed calls, each with the number of calls made when it happened (P32)."""
    recovered: list[ErrorRecord] = field(default_factory=list)
    """Errors a successful call recovered from inside itself: a retry or a fallback step (P34)."""
    replan: str | None = None
    budget_exhausted: bool = False


def add_event(
    st: StepState, kind: ExecEventKind, detail: str, iteration: int | None = None
) -> None:
    """Record an event on the step."""
    st.events.append(ExecEvent(kind=kind, detail=detail or kind.value, iteration=iteration))


def fail_step(
    st: StepState,
    handler: ErrorHandler,
    exc_type: str,
    message: str,
    error_class: ErrorClass,
    *,
    partial: bool = False,
) -> None:
    """End the step as failed with a disclosed error record.

    With ``partial`` and at least one observation the step ends ``DONE`` instead, its summary
    stating that it is partial: what was observed is kept, and the shortfall is said.
    """
    if partial and st.successes > 0:
        st.summary = f"partial: {message}"[:2000]
        st.status = StepStatus.DONE
        return
    st.status = StepStatus.FAILED
    st.error = handler.step_failure(exc_type, message or "the step failed", error_class)


def settle(st: StepState) -> None:
    """A step answered only by memory is satisfied by memory (it counts toward AB-4)."""
    if st.status is StepStatus.DONE and not st.calls and st.subs:
        st.status = StepStatus.SATISFIED_BY_MEMORY


def to_run(st: StepState, iterations: int, errors: tuple[ErrorRecord, ...] = ()) -> StepRun:
    """Freeze the accumulators into a :class:`StepRun`."""
    return StepRun(
        step_id=st.step.step_id,
        status=st.status or StepStatus.FAILED,
        iterations=iterations,
        thoughts=tuple(st.thoughts),
        calls=tuple(st.calls),
        substitutions=tuple(st.subs),
        events=tuple(st.events),
        evidence_ids=tuple(dict.fromkeys(st.evidence)),
        observations=st.successes,
        summary=st.summary,
        error=st.error,
        errors=errors,
        replan_requested=st.replan is not None,
        replan_reason=st.replan,
        budget_exhausted=st.budget_exhausted,
        tokens_used=st.tokens,
    )


class Trace:
    """Span helper: real spans when a tracer is attached, an inert stand-in otherwise."""

    def __init__(self, tracer: Tracer | None) -> None:
        self._tracer = tracer

    def span(self, kind: SpanKind, name: str, attrs: dict[str, Any]) -> AbstractContextManager[Any]:
        """Open a span (a context manager yielding an object with mutable ``attrs``)."""
        if self._tracer is None:
            return nullcontext(SimpleNamespace(attrs=dict(attrs)))
        return self._tracer.span(kind, name, component="executor", attrs=attrs)

    def guard(self, name: str, attrs: dict[str, Any]) -> None:
        """Emit a zero-length ``guard`` span: a guard acted."""
        with self.span(SpanKind.GUARD, name, attrs):
            pass
