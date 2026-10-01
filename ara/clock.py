"""Injectable time source (CLAUDE.md §2: no hidden global state, deterministic tests).

Nothing in ARA-1 calls :func:`datetime.now` directly. Every timestamp — on evidence, on a span, on a
cache entry, on a retry delay — comes from a :class:`Clock` that was handed in, for three reasons:

* **Determinism.** The retry and circuit-breaker tests assert exact delays. With a real clock they
  would be flaky; with an injected one they are exact and need no ``sleep``.
* **Staleness is a correctness question here.** TTLs and as-of comparisons decide whether a figure
  is reportable (Blueprint §9 "stale data"), so the comparison point has to be controllable.
* **Replay.** The trace gallery (P52) re-reads recorded runs; a clock that can be positioned makes
  the timestamps in a replay match the ones in the original trace.

``monotonic`` is separate from ``now`` on purpose: wall-clock time can jump backwards across an NTP
correction, which would make a measured latency negative. Durations use ``monotonic``, and anything
that gets written down as a timestamp uses ``now``.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Protocol, runtime_checkable

__all__ = ["Clock", "SystemClock"]


@runtime_checkable
class Clock(Protocol):
    """A source of the current time."""

    def now(self) -> datetime:
        """Return the current time as an aware UTC datetime."""
        ...

    def monotonic(self) -> float:
        """Return a monotonically increasing seconds counter, for measuring durations."""
        ...


class SystemClock:
    """The real clock: UTC wall time and the process monotonic counter."""

    __slots__ = ()

    def now(self) -> datetime:
        """Return the current UTC time."""
        return datetime.now(UTC)

    def monotonic(self) -> float:
        """Return the process monotonic counter in seconds."""
        return time.monotonic()
