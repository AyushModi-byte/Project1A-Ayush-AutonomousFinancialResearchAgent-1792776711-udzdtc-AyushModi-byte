"""Resilience hooks: retry and circuit-breaker protocols, plus deliberately inert defaults.

ARA-1's recovery behaviour (ERR-001 retry/backoff, ERR-003 circuit breaker) is built in P33 and
P35. The execution pipeline that needs it exists from P05 onward, so the *seams* are defined here
and the pipeline depends on the protocols rather than on the implementations.

The defaults are inert on purpose. :class:`NoRetryPolicy` makes exactly one attempt and
:class:`AlwaysClosedBreaker` never opens, so nothing in the system can claim recovery behaviour it
does not have (CLAUDE.md §0.2). Both are registered as TD-001 and TD-002; swapping them in is a
constructor argument, not a code change in the pipeline.

Why these live in ``ara`` rather than in ``agent``: Blueprint §13 layers ``tools`` below ``agent``,
so the tool executor cannot import ``agent.circuit_breaker``. One definition in the bottom layer,
re-exported upward, is the same resolution ADR-020 used for ``TokenUsage``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Protocol, TypeVar, runtime_checkable

from ara.models.enums import BreakerState

__all__ = [
    "AlwaysClosedBreaker",
    "CircuitBreaker",
    "NoRetryPolicy",
    "RetryPolicy",
]

_T = TypeVar("_T")


@runtime_checkable
class RetryPolicy(Protocol):
    """Retry behaviour injected into clients and the tool executor (ERR-001).

    The policy owns the whole attempt loop, including any delay, so a caller cannot accidentally
    half-implement backoff. The real exponential-backoff-with-jitter policy lands in P33 (TD-001).
    """

    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call``, applying this policy's retry behaviour.

        Args:
            operation: Short label used in logs and traces, e.g. ``"gemini.generate"``.
            call: Zero-argument coroutine function performing one attempt.
        """
        ...


class NoRetryPolicy:
    """Placeholder policy: one attempt, no retry, no sleep.

    Deliberately inert so that no prompt before P33 can claim retry behaviour it does not have
    (CLAUDE.md §0.2 forbids faking recovery). Registered as TD-001.
    """

    __slots__ = ()

    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call`` exactly once and return its result."""
        del operation  # kept for interface compatibility with the P33 policy
        return await call()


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
