"""Attempt records and the trail a retried call leaves on its exception (P33; Blueprint §12).

One *logical* call can make several *physical* attempts (ADR-007). Each attempt becomes an
:class:`~ara.models.evidence.AttemptRecord` carrying its number, the delay that preceded it and the
jitter inside that delay, how long it took and, when it failed, the class and kind the error policy
gave it. Two places build records - the retry policy and the executor's single-attempt failure
path - so the construction lives here once.

A retried call that finally fails raises the **original** exception (not a wrapper, so every
``except`` clause and every classification keeps working); the trail of attempts is attached to it
as an attribute and read back with :func:`trail_of`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from ara.error_policy import ErrorPolicy
from ara.errors import AraError
from ara.models.enums import AttemptOutcome
from ara.models.evidence import AttemptRecord

__all__ = ["attach_trail", "failed_attempt", "succeeded_attempt", "trail_of"]

_TRAIL_ATTR: Final[str] = "attempt_trail"
_MESSAGE_LIMIT: Final[int] = 500
#: AttemptRecord caps the attempt number; the retry bound is far below it.
MAX_ATTEMPT_NUMBER: Final[int] = 20


def succeeded_attempt(
    *, number: int, tool: str, delay_ms: int = 0, jitter_ms: int = 0, latency_ms: int = 0
) -> AttemptRecord:
    """Return the record of an attempt that produced a result."""
    return AttemptRecord(
        attempt=min(number, MAX_ATTEMPT_NUMBER),
        tool=tool,
        outcome=AttemptOutcome.SUCCESS,
        delay_ms=delay_ms,
        jitter_ms=min(jitter_ms, delay_ms),
        latency_ms=latency_ms,
    )


def failed_attempt(
    *,
    number: int,
    tool: str,
    exc: BaseException,
    policy: ErrorPolicy,
    delay_ms: int = 0,
    jitter_ms: int = 0,
    latency_ms: int = 0,
) -> AttemptRecord:
    """Return the record of an attempt that raised ``exc``, classified by ``policy``."""
    verdict = policy.classify(exc)
    message = exc.message if isinstance(exc, AraError) else str(exc)
    return AttemptRecord(
        attempt=min(number, MAX_ATTEMPT_NUMBER),
        tool=tool,
        outcome=verdict.outcome,
        delay_ms=delay_ms,
        jitter_ms=min(jitter_ms, delay_ms),
        latency_ms=latency_ms,
        error_class=verdict.error_class.value,
        error_kind=verdict.kind.value,
        message=message[:_MESSAGE_LIMIT] or None,
    )


def attach_trail(exc: BaseException, attempts: Sequence[AttemptRecord]) -> None:
    """Record on ``exc`` the attempts that preceded it (the retry policy calls this)."""
    setattr(exc, _TRAIL_ATTR, tuple(attempts))


def trail_of(exc: BaseException) -> tuple[AttemptRecord, ...]:
    """Return the attempts a retried call made before raising ``exc`` (empty if none)."""
    trail = getattr(exc, _TRAIL_ATTR, ())
    return tuple(trail) if isinstance(trail, tuple) else ()
