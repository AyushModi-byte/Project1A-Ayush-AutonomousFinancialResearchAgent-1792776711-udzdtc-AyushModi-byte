"""Token-bucket rate limiting per provider (PRD §51).

A quota says how many calls are allowed in a day; a rate limit says how fast they may be spent.
They fail differently, so they are enforced separately: :mod:`ara.budget` refuses a call that would
exceed the allowance, and this module *delays* a call that would arrive too soon.

The bucket is the classic one — it refills continuously at ``rate`` tokens per second up to
``capacity`` — chosen because it is the only simple shape that both paces a steady stream and
tolerates a short burst. A fixed window would let a run fire ``capacity`` calls at 11:59:59 and
``capacity`` more at 12:00:00, which is exactly the pattern that earns a 429 from SEC.

Everything that passes time is injected: the :class:`~ara.clock.Clock` for *reading* time and a
:class:`Sleeper` for *spending* it. That is what makes the timing tests exact and instant — a fake
sleeper advances the fake clock instead of waiting — and it is why no test in this suite sleeps for
real (CLAUDE.md §2).
"""

from __future__ import annotations

import asyncio
from typing import Protocol, runtime_checkable

from ara.clock import Clock, SystemClock
from ara.config import BudgetsConfig, ProviderBudget
from ara.errors import BudgetExhaustedError, ConfigError

__all__ = [
    "AsyncioSleeper",
    "ProviderRateLimiter",
    "Sleeper",
    "TokenBucket",
]


@runtime_checkable
class Sleeper(Protocol):
    """Something that can wait. Injected so that waiting is controllable in tests."""

    async def sleep(self, seconds: float) -> None:
        """Wait for ``seconds``."""
        ...


class AsyncioSleeper:
    """The real sleeper: :func:`asyncio.sleep`."""

    __slots__ = ()

    async def sleep(self, seconds: float) -> None:
        """Wait for ``seconds`` on the event loop."""
        await asyncio.sleep(seconds)


class TokenBucket:
    """A continuously-refilling token bucket.

    Args:
        rate_per_second: Steady-state permit rate. Must be positive.
        capacity: Maximum burst, in permits. Defaults to one second's worth, floored at 1, which
            makes the bucket behave as a plain pacer unless a burst is asked for explicitly.
        clock: Injected time source. Durations are measured on the monotonic counter, never on wall
            time, so an NTP correction cannot produce a negative elapsed interval.
        sleeper: Injected waiter.
        name: Label used in the exhaustion message.

    Raises:
        ara.errors.ConfigError: If ``rate_per_second`` or ``capacity`` is not positive.
    """

    __slots__ = ("_capacity", "_clock", "_last", "_lock", "_name", "_rate", "_sleeper", "_tokens")

    def __init__(
        self,
        rate_per_second: float,
        *,
        capacity: float | None = None,
        clock: Clock | None = None,
        sleeper: Sleeper | None = None,
        name: str = "bucket",
    ) -> None:
        if rate_per_second <= 0:
            raise ConfigError(
                f"rate limit for {name!r} must be positive, got {rate_per_second!r}",
                context={"name": name, "rate_per_second": rate_per_second},
            )
        resolved_capacity = max(1.0, rate_per_second) if capacity is None else capacity
        if resolved_capacity <= 0:
            raise ConfigError(
                f"burst capacity for {name!r} must be positive, got {resolved_capacity!r}",
                context={"name": name, "capacity": resolved_capacity},
            )
        self._rate = rate_per_second
        self._capacity = resolved_capacity
        self._clock = clock or SystemClock()
        self._sleeper = sleeper or AsyncioSleeper()
        self._name = name
        self._tokens = resolved_capacity
        self._last = self._clock.monotonic()
        self._lock = asyncio.Lock()

    @property
    def rate_per_second(self) -> float:
        """Return the steady-state permit rate."""
        return self._rate

    @property
    def capacity(self) -> float:
        """Return the burst capacity."""
        return self._capacity

    def available(self) -> float:
        """Return the permits available right now, without taking any."""
        return min(self._capacity, self._tokens + self._elapsed() * self._rate)

    def delay_for(self, permits: float = 1.0) -> float:
        """Return the seconds a caller would wait for ``permits``, without waiting.

        Used by the executor to decide whether a call still fits inside the task deadline before it
        commits to the wait.
        """
        deficit = permits - self.available()
        return max(0.0, deficit / self._rate)

    async def acquire(self, permits: float = 1.0, *, max_wait_s: float | None = None) -> float:
        """Take ``permits`` from the bucket, waiting if necessary.

        Args:
            permits: How many to take. Must not exceed :attr:`capacity`, or the wait would never
                end — that is a configuration error, not a slow call.
            max_wait_s: Refuse rather than wait longer than this. The executor passes the time left
                before the task deadline, so a limiter cannot silently burn an urgent run's SLA.

        Returns:
            The seconds actually waited, for the attempt record and the trace span.

        Raises:
            ara.errors.ConfigError: If ``permits`` exceeds the bucket's capacity.
            ara.errors.BudgetExhaustedError: If the required wait exceeds ``max_wait_s``.
        """
        if permits > self._capacity:
            raise ConfigError(
                f"{self._name} was asked for {permits} permits but its burst capacity is "
                f"{self._capacity}; the wait would never complete.",
                context={"name": self._name, "permits": permits, "capacity": self._capacity},
            )
        async with self._lock:
            self._refill()
            wait = max(0.0, (permits - self._tokens) / self._rate)
            if max_wait_s is not None and wait > max_wait_s:
                raise BudgetExhaustedError(
                    f"{self._name} needs {wait:.2f}s to free {permits:g} permit(s) but only "
                    f"{max_wait_s:.2f}s remain before the deadline.",
                    context={"name": self._name, "wait_s": wait, "max_wait_s": max_wait_s},
                )
            if wait > 0:
                await self._sleeper.sleep(wait)
                self._refill()
            self._tokens -= permits
            return wait

    def _elapsed(self) -> float:
        """Return the seconds since the last refill, never negative."""
        return max(0.0, self._clock.monotonic() - self._last)

    def _refill(self) -> None:
        """Add the tokens that accrued since the last refill."""
        now = self._clock.monotonic()
        self._tokens = min(self._capacity, self._tokens + max(0.0, now - self._last) * self._rate)
        self._last = now


class ProviderRateLimiter:
    """One :class:`TokenBucket` per provider, built from ``config/budgets.yaml``.

    The binding constraint is chosen per provider rather than assumed: SEC publishes a per-second
    ceiling, Groq and Tavily per-minute ones, and a provider with neither is simply unpaced. Where
    both are present the stricter rate wins, because honouring the looser one would breach the
    tighter.

    Args:
        budgets: Loaded free-tier configuration.
        clock: Injected time source, shared by every bucket.
        sleeper: Injected waiter, shared by every bucket.
        burst: Burst capacity as a multiple of one second's permits. The default of 1.0 means "no
            burst beyond a second's worth", which is the conservative reading of a published
            per-second ceiling.
    """

    __slots__ = ("_buckets", "_burst", "_clock", "_sleeper")

    def __init__(
        self,
        budgets: BudgetsConfig,
        *,
        clock: Clock | None = None,
        sleeper: Sleeper | None = None,
        burst: float = 1.0,
    ) -> None:
        self._clock = clock or SystemClock()
        self._sleeper = sleeper or AsyncioSleeper()
        self._burst = burst
        self._buckets: dict[str, TokenBucket] = {}
        for name, budget in budgets.providers.items():
            rate = self._rate_for(budget)
            if rate is not None:
                self._buckets[name] = TokenBucket(
                    rate,
                    capacity=max(1.0, rate * burst),
                    clock=self._clock,
                    sleeper=self._sleeper,
                    name=f"{name} rate limit",
                )

    @staticmethod
    def _rate_for(budget: ProviderBudget) -> float | None:
        """Return the binding permits-per-second rate, or None when the provider publishes none."""
        per_minute = budget.requests_per_minute
        candidates = [
            rate
            for rate in (
                budget.requests_per_second,
                None if per_minute is None else per_minute / 60.0,
            )
            if rate is not None
        ]
        return min(candidates) if candidates else None

    def paced(self, provider: str) -> bool:
        """Return True when ``provider`` has a published rate this limiter enforces."""
        return provider in self._buckets

    def bucket(self, provider: str) -> TokenBucket | None:
        """Return the bucket for ``provider``, or None when it is unpaced."""
        return self._buckets.get(provider)

    def delay_for(self, provider: str, permits: float = 1.0) -> float:
        """Return the wait a call on ``provider`` would incur right now."""
        bucket = self._buckets.get(provider)
        return 0.0 if bucket is None else bucket.delay_for(permits)

    async def acquire(
        self, provider: str, permits: float = 1.0, *, max_wait_s: float | None = None
    ) -> float:
        """Acquire ``permits`` for ``provider``, returning the seconds waited.

        A provider with no published rate is not delayed. That is a disclosed gap, not an
        assumption that it is unlimited: ``config/budgets.yaml`` records ``null`` where a provider
        stopped publishing its limits (Gemini, TD-012), and the governor relies on error reaction
        there instead.
        """
        bucket = self._buckets.get(provider)
        if bucket is None:
            return 0.0
        return await bucket.acquire(permits, max_wait_s=max_wait_s)
