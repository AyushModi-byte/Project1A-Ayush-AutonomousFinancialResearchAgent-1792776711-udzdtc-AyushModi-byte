"""Resilience hooks: retry and circuit-breaker protocols, plus deliberately inert defaults.

ARA-1's recovery behaviour (ERR-001 retry/backoff, ERR-003 circuit breaker) was built behind these
seams: the retry policy in P33 (:mod:`ara.retry`) and the breaker in P35. The execution pipeline
that needs them exists from P05 onward, so the *seams* are defined here and the pipeline depends on
the protocols rather than on the implementations.

The defaults are inert on purpose. :class:`NoRetryPolicy` makes exactly one attempt and
:class:`AlwaysClosedBreaker` never opens, so nothing in the system can claim recovery behaviour it
does not have (CLAUDE.md §0.2). Swapping the real policy in is a constructor argument, not a code
change in the pipeline.

Why these live in ``ara`` rather than in ``agent``: Blueprint §13 layers ``tools`` below ``agent``,
so the tool executor cannot import ``agent.circuit_breaker``. One definition in the bottom layer,
re-exported upward, is the same resolution ADR-020 used for ``TokenUsage``.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar, runtime_checkable

from ara.attempts import attach_trail, failed_attempt, succeeded_attempt
from ara.error_policy import default_error_policy
from ara.models.enums import BreakerState
from ara.models.evidence import AttemptRecord

__all__ = [
    "AlwaysClosedBreaker",
    "AttemptGate",
    "CircuitBreaker",
    "NoRetryPolicy",
    "RetryPolicy",
    "RetryRun",
]

_T = TypeVar("_T")


@dataclass(frozen=True, slots=True)
class RetryRun(Generic[_T]):
    """The outcome of a call run under a retry policy: its value and the attempts it took."""

    value: _T
    attempts: tuple[AttemptRecord, ...]


@runtime_checkable
class AttemptGate(Protocol):
    """What a retry policy asks of the run's budget before and between attempts (ADR-007).

    :class:`~ara.budget.TaskBudget` satisfies it directly, so the executor passes the budget and
    the policy never imports it.
    """

    def remaining_seconds(self) -> float | None:
        """Return seconds left before the task deadline, or ``None`` when there is none."""
        ...

    def can_attempt(self) -> bool:
        """Return True when another physical attempt is allowed (deadline, per-call, run)."""
        ...

    def begin_attempt(self) -> None:
        """Account for one physical attempt."""
        ...


@runtime_checkable
class RetryPolicy(Protocol):
    """Retry behaviour injected into clients and the tool executor (ERR-001).

    The policy owns the whole attempt loop, including any delay, so a caller cannot accidentally
    half-implement backoff. :class:`ara.retry.ExponentialBackoffRetry` is the real policy (P33).
    """

    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call``, applying this policy's retry behaviour.

        Args:
            operation: Short label used in logs, traces and per-operation overrides, e.g.
                ``"gemini.generate"`` or ``"tool.web_search"``.
            call: Zero-argument coroutine function performing one attempt.
        """
        ...

    async def run_recorded(
        self,
        operation: str,
        call: Callable[[], Awaitable[_T]],
        *,
        tool: str | None = None,
        gate: AttemptGate | None = None,
    ) -> RetryRun[_T]:
        """Like :meth:`run`, and also return the attempts made.

        When the call finally fails, the original exception is raised with its attempt trail
        attached (read it with :func:`ara.attempts.trail_of`).

        Args:
            operation: Label as for :meth:`run`.
            call: One attempt.
            tool: Name recorded on each attempt record; defaults to ``operation``.
            gate: The run's budget. The policy asks it before each retry and does not start one
                the deadline or the attempt allowance cannot accommodate.
        """
        ...


class NoRetryPolicy:
    """Single-attempt policy: one attempt, no retry, no sleep.

    The deliberately inert default: wherever a real policy has not been injected, nothing can claim
    retry behaviour it does not have (CLAUDE.md §0.2). It still records the one attempt, so the
    pipeline that reads attempt trails works the same with either policy.
    """

    __slots__ = ()

    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call`` exactly once and return its result."""
        del operation  # kept for interface compatibility with the real policy
        return await call()

    async def run_recorded(
        self,
        operation: str,
        call: Callable[[], Awaitable[_T]],
        *,
        tool: str | None = None,
        gate: AttemptGate | None = None,
    ) -> RetryRun[_T]:
        """Execute ``call`` once and return its result with the one attempt recorded."""
        del gate
        name = tool or operation
        started = time.monotonic()
        try:
            value = await call()
        except Exception as exc:
            latency = int((time.monotonic() - started) * 1000)
            attach_trail(
                exc,
                (
                    failed_attempt(
                        number=1,
                        tool=name,
                        exc=exc,
                        policy=default_error_policy(),
                        latency_ms=latency,
                    ),
                ),
            )
            raise
        latency = int((time.monotonic() - started) * 1000)
        return RetryRun(value, (succeeded_attempt(number=1, tool=name, latency_ms=latency),))


@runtime_checkable
class CircuitBreaker(Protocol):
    """Per-tool breaker consulted before an attempt is made (ERR-003, PRD §53).

    The pipeline asks :meth:`allows` before spending quota, and reports the outcome back so the
    breaker can count failures. Keeping the decision and the bookkeeping on the same object is what
    lets P35 implement CLOSED → OPEN → HALF_OPEN without the pipeline knowing the states exist.
    """

    def allows(self, tool: str) -> bool:
        """Return True when an attempt on ``tool`` may be made."""
        ...

    def state(self, tool: str) -> BreakerState:
        """Return the current breaker state for ``tool``, for the trace span."""
        ...

    def record_success(self, tool: str) -> None:
        """Record that an attempt on ``tool`` succeeded."""
        ...

    def record_failure(self, tool: str) -> None:
        """Record that an attempt on ``tool`` failed."""
        ...


class AlwaysClosedBreaker:
    """Placeholder breaker: always closed, never trips.

    Inert for the same reason as :class:`NoRetryPolicy`. It still *counts*, because the counts cost
    nothing and make the P35 swap observable: a run under this breaker and a run under the real one
    see the same call sequence. Registered as TD-002.
    """

    __slots__ = ("_failures", "_successes")

    def __init__(self) -> None:
        self._failures: dict[str, int] = {}
        self._successes: dict[str, int] = {}

    def allows(self, tool: str) -> bool:
        """Return True always: this breaker has no open state."""
        del tool
        return True

    def state(self, tool: str) -> BreakerState:
        """Return :attr:`~ara.models.enums.BreakerState.CLOSED` always."""
        del tool
        return BreakerState.CLOSED

    def record_success(self, tool: str) -> None:
        """Count a success against ``tool``."""
        self._successes[tool] = self._successes.get(tool, 0) + 1

    def record_failure(self, tool: str) -> None:
        """Count a failure against ``tool``."""
        self._failures[tool] = self._failures.get(tool, 0) + 1

    def failures(self, tool: str) -> int:
        """Return how many failures have been recorded for ``tool``."""
        return self._failures.get(tool, 0)

    def successes(self, tool: str) -> int:
        """Return how many successes have been recorded for ``tool``."""
        return self._successes.get(tool, 0)
