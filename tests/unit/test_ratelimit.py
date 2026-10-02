"""Tests for token-bucket rate limiting (:mod:`ara.ratelimit`).

Every timing assertion here is exact, because time is injected: :class:`FakeSleeper` advances
:class:`FakeClock` instead of waiting. No test sleeps for real (CLAUDE.md §2), so the suite cannot
flake on a loaded machine and the numbers below are arithmetic rather than tolerances.
"""

from __future__ import annotations

import asyncio

import pytest

from ara.config import BudgetsConfig, ProviderBudget
from ara.errors import BudgetExhaustedError, ConfigError
from ara.ratelimit import AsyncioSleeper, ProviderRateLimiter, TokenBucket
from tests.fixtures.tools import FakeClock, FakeSleeper


def bucket(
    rate: float = 10.0, *, capacity: float | None = None
) -> tuple[TokenBucket, FakeClock, FakeSleeper]:
    """Build a bucket on a fake clock and sleeper, returning all three."""
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    return (
        TokenBucket(rate, capacity=capacity, clock=clock, sleeper=sleeper, name="test"),
        clock,
        sleeper,
    )


# --------------------------------------------------------------------------- construction
def test_a_non_positive_rate_is_a_config_error() -> None:
    """A zero rate is an infinite wait, which is never what a caller meant."""
    with pytest.raises(ConfigError, match="must be positive"):
        TokenBucket(0.0)


def test_a_negative_rate_is_a_config_error() -> None:
    """Same for a negative one."""
    with pytest.raises(ConfigError, match="must be positive"):
        TokenBucket(-1.0)


def test_a_non_positive_capacity_is_a_config_error() -> None:
    """A bucket that can hold nothing can never be acquired from."""
    with pytest.raises(ConfigError, match="burst capacity"):
        TokenBucket(5.0, capacity=0.0)


def test_the_default_capacity_is_one_seconds_worth_floored_at_one() -> None:
    """The conservative reading of a published per-second ceiling."""
    fast, _, _ = bucket(10.0)
    assert fast.capacity == 10.0
    slow, _, _ = bucket(0.2)
    assert slow.capacity == 1.0


# --------------------------------------------------------------------------- pacing
async def test_a_bucket_starts_full_so_a_burst_is_not_delayed() -> None:
    """A fresh run must not be paced before it has spent anything."""
    limiter, _, sleeper = bucket(5.0)
    for _ in range(5):
        assert await limiter.acquire() == 0.0
    assert sleeper.total == 0.0


async def test_the_sixth_call_waits_exactly_one_refill_interval() -> None:
    """Rate 5/s accrues one permit every 0.2 s; the arithmetic is asserted, not approximated."""
    limiter, _, sleeper = bucket(5.0)
    for _ in range(5):
        await limiter.acquire()
    assert await limiter.acquire() == pytest.approx(0.2)
    assert list(sleeper.calls()) == [pytest.approx(0.2)]


async def test_tokens_accrue_while_the_caller_is_idle() -> None:
    """Time spent elsewhere in the pipeline is not wasted pacing time."""
    limiter, clock, sleeper = bucket(5.0)
    for _ in range(5):
        await limiter.acquire()
    clock.advance(1.0)
    assert await limiter.acquire() == 0.0
    assert sleeper.total == 0.0


async def test_the_bucket_never_accrues_beyond_its_capacity() -> None:
    """Otherwise an idle run would bank an unlimited burst and earn a 429 on resume."""
    limiter, clock, _ = bucket(5.0)
    clock.advance(1000.0)
    assert limiter.available() == 5.0


async def test_acquiring_several_permits_at_once_costs_proportionally() -> None:
    """Tavily bills credits per search, so a multi-permit call must pace as one (ERROR_LOG R8)."""
    limiter, _, _ = bucket(5.0, capacity=5.0)
    assert await limiter.acquire(5.0) == 0.0
    assert await limiter.acquire(1.0) == pytest.approx(0.2)


async def test_asking_for_more_permits_than_the_capacity_is_a_config_error() -> None:
    """The wait would never complete, which is a misconfiguration rather than a slow call."""
    limiter, _, _ = bucket(5.0, capacity=5.0)
    with pytest.raises(ConfigError, match="would never complete"):
        await limiter.acquire(6.0)


# --------------------------------------------------------------------------- introspection
async def test_delay_for_predicts_the_wait_without_taking_a_permit() -> None:
    """The executor asks this before committing to a wait it may not have time for."""
    limiter, _, sleeper = bucket(5.0)
    for _ in range(5):
        await limiter.acquire()
    assert limiter.delay_for() == pytest.approx(0.2)
    assert sleeper.total == 0.0
    assert limiter.delay_for() == pytest.approx(0.2)


def test_delay_for_is_zero_when_permits_are_available() -> None:
    """A free call reports no delay."""
    limiter, _, _ = bucket(5.0)
    assert limiter.delay_for() == 0.0


def test_the_rate_and_capacity_are_readable() -> None:
    """The report's pacing disclosure reads these."""
    limiter, _, _ = bucket(7.0, capacity=3.0)
    assert limiter.rate_per_second == 7.0
    assert limiter.capacity == 3.0


# --------------------------------------------------------------------------- deadlines
async def test_a_wait_longer_than_the_deadline_is_refused_rather_than_taken() -> None:
    """An urgent run degrades on time instead of letting a limiter silently burn its SLA."""
    limiter, _, sleeper = bucket(1.0, capacity=1.0)
    await limiter.acquire()
    with pytest.raises(BudgetExhaustedError, match="before the deadline"):
        await limiter.acquire(max_wait_s=0.5)
    assert sleeper.total == 0.0


async def test_a_wait_inside_the_deadline_is_taken() -> None:
    """The bound refuses only what does not fit."""
    limiter, _, sleeper = bucket(1.0, capacity=1.0)
    await limiter.acquire()
    assert await limiter.acquire(max_wait_s=2.0) == pytest.approx(1.0)
    assert sleeper.total == pytest.approx(1.0)


async def test_a_refused_wait_does_not_consume_the_permit() -> None:
    """A refusal must leave the bucket as it was, or the next caller pays for it twice."""
    limiter, clock, _ = bucket(1.0, capacity=1.0)
    await limiter.acquire()
    with pytest.raises(BudgetExhaustedError):
        await limiter.acquire(max_wait_s=0.1)
    clock.advance(1.0)
    assert await limiter.acquire() == 0.0


# --------------------------------------------------------------------------- monotonic time
async def test_pacing_uses_the_monotonic_counter_not_wall_time() -> None:
    """An NTP correction must not produce a negative interval and a free burst."""
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    limiter = TokenBucket(5.0, clock=clock, sleeper=sleeper, name="test")
    for _ in range(5):
        await limiter.acquire()
    # Wind wall time backwards without touching the monotonic counter.
    clock._now = clock._now.replace(year=2020)
    assert await limiter.acquire() == pytest.approx(0.2)


# --------------------------------------------------------------------------- concurrency
async def test_concurrent_acquirers_are_serialised_and_all_proceed() -> None:
    """Bounded-parallel retrieval (PRD §27) fans out, so the bucket is shared across tasks."""
    limiter, _, sleeper = bucket(5.0, capacity=5.0)
    waits = await asyncio.gather(*(limiter.acquire() for _ in range(10)))
    assert sum(1 for wait in waits if wait == 0.0) == 5
    assert sleeper.total == pytest.approx(1.0)


# --------------------------------------------------------------------------- provider limiter
def budgets() -> BudgetsConfig:
    """A budgets config exercising each shape of published limit."""
    return BudgetsConfig(
        providers={
            "sec": ProviderBudget(requests_per_second=5.0, evidence="SEC access policy"),
            "groq": ProviderBudget(requests_per_minute=30, evidence="Groq console"),
            "both": ProviderBudget(
                requests_per_second=10.0, requests_per_minute=60, evidence="stricter wins"
            ),
            "gemini": ProviderBudget(evidence="publishes no rate limit (TD-012)"),
        },
        logical_call_caps={"company_profile": 10},
        urgency_sla_seconds={"standard": 14400},
        verified_on="2026-10-01",
    )


def test_a_per_second_limit_is_used_directly() -> None:
    """SEC publishes a per-second ceiling."""
    limiter = ProviderRateLimiter(budgets())
    paced = limiter.bucket("sec")
    assert paced is not None
    assert paced.rate_per_second == 5.0


def test_a_per_minute_limit_is_converted_to_permits_per_second() -> None:
    """30/min is 0.5/s; using 30/s would breach the limit by sixtyfold."""
    limiter = ProviderRateLimiter(budgets())
    paced = limiter.bucket("groq")
    assert paced is not None
    assert paced.rate_per_second == pytest.approx(0.5)


def test_the_stricter_of_two_published_limits_wins() -> None:
    """Honouring the looser of 10/s and 60/min (= 1/s) would breach the tighter one."""
    limiter = ProviderRateLimiter(budgets())
    paced = limiter.bucket("both")
    assert paced is not None
    assert paced.rate_per_second == pytest.approx(1.0)


def test_a_provider_publishing_no_rate_is_unpaced_and_says_so() -> None:
    """A disclosed gap (TD-012), not an assumption that the provider is unlimited."""
    limiter = ProviderRateLimiter(budgets())
    assert limiter.paced("gemini") is False
    assert limiter.bucket("gemini") is None
    assert limiter.delay_for("gemini") == 0.0


async def test_acquiring_for_an_unpaced_provider_does_not_wait() -> None:
    """The governor relies on error reaction there instead."""
    limiter = ProviderRateLimiter(budgets())
    assert await limiter.acquire("gemini") == 0.0


async def test_acquiring_for_an_unknown_provider_does_not_wait() -> None:
    """A tool with no budget entry is not silently delayed; the governor refuses it instead."""
    limiter = ProviderRateLimiter(budgets())
    assert await limiter.acquire("nonesuch") == 0.0


async def test_each_provider_has_its_own_bucket() -> None:
    """One provider's pacing must not delay another's calls."""
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    limiter = ProviderRateLimiter(budgets(), clock=clock, sleeper=sleeper)
    for _ in range(5):
        await limiter.acquire("sec")
    assert await limiter.acquire("both") == 0.0
    assert sleeper.total == 0.0


def test_the_burst_multiplier_scales_capacity() -> None:
    """An operator who has confirmed a provider tolerates a burst can configure one."""
    limiter = ProviderRateLimiter(budgets(), burst=2.0)
    paced = limiter.bucket("sec")
    assert paced is not None
    assert paced.capacity == 10.0


def test_delay_for_reports_a_providers_current_wait() -> None:
    """Zero on a fresh bucket; the executor reads this before committing to a wait."""
    limiter = ProviderRateLimiter(budgets())
    assert limiter.delay_for("sec") == 0.0


# --------------------------------------------------------------------------- real sleeper
async def test_the_real_sleeper_awaits_without_error() -> None:
    """The production sleeper is exercised once, with a zero delay so the suite stays instant."""
    await AsyncioSleeper().sleep(0)
