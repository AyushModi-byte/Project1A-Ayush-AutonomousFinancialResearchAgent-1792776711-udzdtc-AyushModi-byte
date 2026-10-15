"""Retry, exponential backoff and jitter (P33): the schedule is asserted exactly, nothing sleeps."""

from __future__ import annotations

import asyncio
import inspect
import random
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
import yaml

import ara.errors as errors
from ara.attempts import trail_of
from ara.budget import TaskBudget
from ara.config import project_root
from ara.error_policy import default_error_policy
from ara.errors import AraError, ConfigError
from ara.models.enums import AttemptOutcome, SpanKind
from ara.models.planning import Budgets
from ara.resilience import NoRetryPolicy
from ara.retry import (
    BackoffConfig,
    ExponentialBackoffRetry,
    RetryConfig,
    backoff_s,
    default_retry_config,
    load_retry_config,
)
from ara.tracing import Tracer
from tests.fixtures.tools import FakeClock, FakeSleeper

POLICY = default_error_policy()
CONFIG = default_retry_config()
SOURCE = project_root() / "config" / "retry.yaml"


class Draw:
    """A random generator whose ``uniform`` returns a fixed fraction of the range."""

    def __init__(self, fraction: float) -> None:
        self.fraction = fraction
        self.ranges: list[tuple[float, float]] = []

    def uniform(self, low: float, high: float) -> float:
        self.ranges.append((low, high))
        return low + (high - low) * self.fraction


class Flaky:
    """A call that raises ``exc`` for its first ``failures`` invocations, then returns ``value``."""

    def __init__(self, failures: int, exc: Exception | None = None, value: str = "ok") -> None:
        self.failures = failures
        self.exc = exc or errors.ToolTimeoutError("slow", tool="t")
        self.value = value
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        if self.calls <= self.failures:
            raise self.exc
        return self.value


def policy(
    fraction: float = 0.0, *, config: RetryConfig | None = None, tracer: Tracer | None = None
) -> tuple[ExponentialBackoffRetry, FakeSleeper, FakeClock]:
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    return (
        ExponentialBackoffRetry(
            config or CONFIG,
            POLICY,
            sleeper=sleeper,
            rng=Draw(fraction),  # type: ignore[arg-type]
            clock=clock,
            tracer=tracer,
        ),
        sleeper,
        clock,
    )


# ---------------------------------------------------------------------------- the formula
def test_the_shipped_defaults_are_the_sources_schedule() -> None:
    d = CONFIG.defaults
    assert (d.initial_delay_s, d.multiplier, d.max_retries, d.jitter_max_ms) == (1.0, 2.0, 5, 500)
    assert [backoff_s(d, n) for n in range(1, 6)] == [1.0, 2.0, 4.0, 8.0, 16.0]


def test_the_backoff_is_capped_by_the_configurable_maximum() -> None:
    capped = CONFIG.defaults.model_copy(update={"max_delay_s": 6.0})
    assert [backoff_s(capped, n) for n in range(1, 6)] == [1.0, 2.0, 4.0, 6.0, 6.0]


def test_retry_number_counts_from_one() -> None:
    with pytest.raises(ValueError, match="from 1"):
        backoff_s(CONFIG.defaults, 0)


# ---------------------------------------------------------------------------- the exact schedule
async def test_five_retries_wait_one_two_four_eight_sixteen_seconds_with_no_jitter() -> None:
    retry, sleeper, _ = policy(fraction=0.0)
    flaky = Flaky(failures=5)
    out = await retry.run_recorded("tool.x", flaky)
    assert out.value == "ok"
    assert flaky.calls == 6
    assert sleeper.calls() == (1.0, 2.0, 4.0, 8.0, 16.0)


async def test_the_jitter_is_added_to_every_delay_and_stays_within_zero_to_500_ms() -> None:
    for fraction, extra in ((0.0, 0.0), (0.5, 0.25), (1.0, 0.5)):
        retry, sleeper, _ = policy(fraction=fraction)
        await retry.run_recorded("tool.x", Flaky(failures=5))
        base = (1.0, 2.0, 4.0, 8.0, 16.0)
        assert sleeper.calls() == pytest.approx(tuple(b + extra for b in base))


async def test_the_jitter_range_asked_of_the_generator_is_zero_to_the_configured_maximum() -> None:
    draw = Draw(0.3)
    retry = ExponentialBackoffRetry(
        CONFIG,
        POLICY,
        sleeper=FakeSleeper(FakeClock()),
        rng=draw,  # type: ignore[arg-type]
    )
    await retry.run("tool.x", Flaky(failures=2))
    assert draw.ranges == [(0.0, 500.0), (0.0, 500.0)]


async def test_a_seeded_generator_gives_a_reproducible_schedule_within_the_bounds() -> None:
    schedules = []
    for _ in range(2):
        sleeper = FakeSleeper(FakeClock())
        retry = ExponentialBackoffRetry(
            CONFIG,
            POLICY,
            sleeper=sleeper,
            rng=random.Random(7),  # noqa: S311
        )
        await retry.run("tool.x", Flaky(failures=5))
        schedules.append(sleeper.calls())
    assert schedules[0] == schedules[1]
    for slept, base in zip(schedules[0], (1.0, 2.0, 4.0, 8.0, 16.0), strict=True):
        assert base <= slept <= base + 0.5


async def test_after_the_fifth_retry_the_original_exception_is_raised() -> None:
    retry, sleeper, _ = policy()
    flaky = Flaky(failures=99)
    with pytest.raises(errors.ToolTimeoutError) as caught:
        await retry.run_recorded("tool.x", flaky)
    assert caught.value is flaky.exc  # the original, not a wrapper
    assert flaky.calls == 6
    assert len(sleeper.calls()) == 5
    assert len(trail_of(caught.value)) == 6


async def test_no_real_time_passes_while_the_schedule_runs() -> None:
    retry, _, _ = policy()
    loop = asyncio.get_running_loop()
    started = loop.time()
    await retry.run("tool.x", Flaky(failures=5))
    assert loop.time() - started < 1.0  # 31 s of backoff, none of it real


# ---------------------------------------------------------------------------- Retry-After
async def test_a_retry_after_longer_than_the_backoff_wins() -> None:
    exc = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=7.0)
    retry, sleeper, _ = policy(fraction=1.0)
    await retry.run("tool.x", Flaky(failures=1, exc=exc))
    assert sleeper.calls() == pytest.approx((7.5,))  # 7 s hint + the largest jitter


async def test_a_retry_after_shorter_than_the_backoff_does_not_shorten_it() -> None:
    exc = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=0.2)
    retry, sleeper, _ = policy()
    await retry.run("tool.x", Flaky(failures=2, exc=exc))
    assert sleeper.calls() == (1.0, 2.0)


async def test_retry_after_applies_to_the_retry_it_arrived_with() -> None:
    first = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=5.0)
    second = errors.ToolRateLimitError("429", tool="t", status_code=429)
    outcomes: list[Exception] = [first, second]

    async def call() -> str:
        if outcomes:
            raise outcomes.pop(0)
        return "ok"

    retry, sleeper, _ = policy()
    await retry.run("tool.x", call)
    assert sleeper.calls() == (5.0, 2.0)


async def test_a_retry_after_beyond_the_ceiling_stops_retrying_and_says_why() -> None:
    exc = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=3600.0)
    retry, sleeper, _ = policy()
    flaky = Flaky(failures=9, exc=exc)
    with pytest.raises(errors.ToolRateLimitError) as caught:
        await retry.run("tool.x", flaky)
    assert flaky.calls == 1
    assert sleeper.calls() == ()
    assert "ceiling" in str(caught.value.context["retry_stopped"])


async def test_retry_after_can_be_switched_off() -> None:
    config = RetryConfig(
        version=1, defaults=CONFIG.defaults.model_copy(update={"honor_retry_after": False})
    )
    exc = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=30.0)
    retry, sleeper, _ = policy(config=config)
    await retry.run("tool.x", Flaky(failures=1, exc=exc))
    assert sleeper.calls() == (1.0,)


# ---------------------------------------------------------------------------- only transient errors
def build(cls: type[AraError]) -> AraError:
    params = inspect.signature(cls.__init__).parameters
    kwargs: dict[str, Any] = {}
    if "provider" in params:
        kwargs["provider"] = "p"
    if "tool" in params and params["tool"].default is inspect.Parameter.empty:
        kwargs["tool"] = "t"
    return cls("m", **kwargs)


ALL_ERRORS = sorted(
    (
        getattr(errors, n)
        for n in errors.__all__
        if inspect.isclass(getattr(errors, n)) and issubclass(getattr(errors, n), AraError)
    ),
    key=lambda c: c.__name__,
)


@pytest.mark.parametrize("cls", ALL_ERRORS, ids=lambda c: c.__name__)
async def test_every_exception_is_retried_exactly_when_the_policy_says_it_is_retryable(
    cls: type[AraError],
) -> None:
    exc = build(cls)
    verdict = POLICY.classify(exc)
    retry, sleeper, _ = policy()
    flaky = Flaky(failures=99, exc=exc)
    with pytest.raises(AraError):
        await retry.run("tool.x", flaky)
    expected = 1 + (min(verdict.retries, 5) if verdict.retryable else 0)
    assert flaky.calls == expected
    assert len(sleeper.calls()) == expected - 1


@pytest.mark.parametrize(
    "exc",
    [
        errors.ToolAuthError("denied", tool="t", status_code=401),
        errors.SchemaValidationError("bad shape"),
        errors.QuotaExhaustedError("spent", tool="t"),
        errors.EntityNotFoundError("none", tool="t"),
        errors.BudgetExhaustedError("done"),
        errors.CircuitOpenError("open", tool="t"),
        RuntimeError("odd"),
        KeyError("k"),
    ],
    ids=lambda e: type(e).__name__,
)
async def test_a_non_transient_failure_is_raised_at_once_without_a_sleep(exc: Exception) -> None:
    retry, sleeper, _ = policy()
    flaky = Flaky(failures=9, exc=exc)
    with pytest.raises(type(exc)):
        await retry.run("tool.x", flaky)
    assert flaky.calls == 1
    assert sleeper.calls() == ()


async def test_a_kind_with_a_smaller_bound_is_retried_no_more_than_that() -> None:
    retry, sleeper, _ = policy()
    flaky = Flaky(failures=9, exc=errors.CacheError("disk"))
    with pytest.raises(errors.CacheError):
        await retry.run("tool.x", flaky)
    assert flaky.calls == 2  # storage_failure allows one retry
    assert len(sleeper.calls()) == 1


async def test_a_cancellation_is_never_retried() -> None:
    retry, sleeper, _ = policy()

    async def cancelled() -> str:
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await retry.run("tool.x", cancelled)
    assert sleeper.calls() == ()


async def test_a_call_that_succeeds_first_time_never_sleeps() -> None:
    retry, sleeper, _ = policy()
    out = await retry.run_recorded("tool.x", Flaky(failures=0))
    assert out.value == "ok"
    assert sleeper.calls() == ()
    assert [a.outcome for a in out.attempts] == [AttemptOutcome.SUCCESS]


# -------------------------------------------------------------------------- per-operation overrides
def test_an_exact_override_beats_a_glob_which_beats_the_defaults() -> None:
    config = RetryConfig.model_validate(
        {
            "version": 1,
            "defaults": CONFIG.defaults.model_dump(),
            "overrides": {
                "tool.*": {"max_retries": 3},
                "tool.web_search": {"max_retries": 1, "initial_delay_s": 2.0},
            },
        }
    )
    assert config.for_operation("tool.web_search").max_retries == 1
    assert config.for_operation("tool.web_search").initial_delay_s == 2.0
    assert config.for_operation("tool.sec_filing_search").max_retries == 3
    assert config.for_operation("tool.sec_filing_search").initial_delay_s == 1.0
    assert config.for_operation("gemini.generate").max_retries == 5


def test_the_shipped_overrides_limit_the_credit_metered_search_and_the_model_calls() -> None:
    assert CONFIG.for_operation("tool.web_search").max_retries == 2
    assert CONFIG.for_operation("gemini.generate_model").max_retries == 2
    assert CONFIG.for_operation("groq.generate").max_retries == 2
    assert CONFIG.for_operation("tool.financial_data_api").max_retries == 5


async def test_an_overridden_operation_retries_no_more_than_its_own_bound() -> None:
    retry, sleeper, _ = policy()
    flaky = Flaky(failures=99)
    with pytest.raises(errors.ToolTimeoutError):
        await retry.run("tool.web_search", flaky)
    assert flaky.calls == 3
    assert sleeper.calls() == (1.0, 2.0)


async def test_an_override_can_change_the_initial_delay_and_multiplier() -> None:
    config = RetryConfig.model_validate(
        {
            "version": 1,
            "defaults": CONFIG.defaults.model_dump(),
            "overrides": {"slow.*": {"initial_delay_s": 3.0, "multiplier": 3.0}},
        }
    )
    retry, sleeper, _ = policy(config=config)
    await retry.run("slow.call", Flaky(failures=3))
    assert sleeper.calls() == (3.0, 9.0, 27.0)


# ---------------------------------------------------------------------------- the deadline
def budget(
    clock: FakeClock, *, seconds: float, per_call: int = 6, attempts: int = 50
) -> TaskBudget:
    return TaskBudget(
        Budgets(
            max_logical_calls=min(10, attempts),
            max_attempts=attempts,
            max_tokens=1000,
            deadline=clock.now() + timedelta(seconds=seconds),
        ),
        clock=clock,
        max_attempts_per_call=per_call,
    )


async def test_a_retry_is_not_started_that_the_deadline_cannot_accommodate() -> None:
    retry, sleeper, clock = policy()
    gate = budget(clock, seconds=4.0)
    gate.begin_call()
    gate.begin_attempt()
    flaky = Flaky(failures=9)
    with pytest.raises(errors.ToolTimeoutError) as caught:
        await retry.run_recorded("tool.x", flaky, gate=gate)
    # 1 s fits (1 + 1 margin < 4); then 2.0 s with 3 s left does not (2 + 1 >= 3)
    assert flaky.calls == 2
    assert sleeper.calls() == (1.0,)
    assert "deadline" in str(caught.value.context["retry_stopped"])


async def test_a_deadline_already_passed_means_no_retry_at_all() -> None:
    retry, sleeper, clock = policy()
    gate = budget(clock, seconds=0.5)
    flaky = Flaky(failures=9)
    with pytest.raises(errors.ToolTimeoutError):
        await retry.run_recorded("tool.x", flaky, gate=gate)
    assert flaky.calls == 1
    assert sleeper.calls() == ()


async def test_without_a_deadline_every_retry_is_allowed() -> None:
    retry, sleeper, clock = policy()
    gate = TaskBudget(Budgets(max_logical_calls=5, max_attempts=50, max_tokens=100), clock=clock)
    gate.begin_call()
    gate.begin_attempt()
    await retry.run_recorded("tool.x", Flaky(failures=5), gate=gate)
    assert len(sleeper.calls()) == 5


# ---------------------------------------------------------------------------- the attempt budget
async def test_retries_are_charged_to_the_attempt_budget_separately_from_logical_calls() -> None:
    retry, _, clock = policy()
    gate = budget(clock, seconds=10_000)
    gate.begin_call()
    gate.begin_attempt()  # the caller accounts for the first attempt
    await retry.run_recorded("tool.x", Flaky(failures=3), gate=gate)
    assert gate.budgets.logical_calls_used == 1
    assert gate.budgets.attempts_used == 4


async def test_the_per_call_attempt_ceiling_stops_the_retries() -> None:
    retry, sleeper, clock = policy()
    gate = budget(clock, seconds=10_000, per_call=3)
    gate.begin_call()
    gate.begin_attempt()
    flaky = Flaky(failures=9)
    with pytest.raises(errors.ToolTimeoutError) as caught:
        await retry.run_recorded("tool.x", flaky, gate=gate)
    assert flaky.calls == 3
    assert len(sleeper.calls()) == 2
    assert "attempt allowance" in str(caught.value.context["retry_stopped"])


async def test_the_run_wide_attempt_allowance_stops_the_retries() -> None:
    retry, _, clock = policy()
    gate = budget(clock, seconds=10_000, attempts=3)
    gate.begin_call()
    gate.begin_attempt()
    flaky = Flaky(failures=9)
    with pytest.raises(errors.ToolTimeoutError):
        await retry.run_recorded("tool.x", flaky, gate=gate)
    assert flaky.calls == 3


def test_can_attempt_is_a_pure_question() -> None:
    clock = FakeClock()
    gate = budget(clock, seconds=100, per_call=2)
    gate.begin_call()
    assert gate.can_attempt()
    assert gate.can_attempt()
    assert gate.budgets.attempts_used == 0
    gate.begin_attempt()
    gate.begin_attempt()
    assert not gate.can_attempt()
    clock.advance(1000)
    assert not budget(clock, seconds=-1).can_attempt()


def test_the_per_call_ceiling_default_allows_five_retries() -> None:
    """Source A4.3: at most five retries, so six attempts (the old default forbade the last)."""
    assert (
        TaskBudget(
            Budgets(max_logical_calls=1, max_attempts=9, max_tokens=1)
        )._max_attempts_per_call
        == 6
    )
    cfg = yaml.safe_load((project_root() / "config" / "budgets.yaml").read_text("utf-8"))
    assert cfg["max_attempts_per_call"] == 6


# ---------------------------------------------------------------------------- what is recorded
async def test_every_attempt_is_recorded_with_its_delay_jitter_and_outcome() -> None:
    retry, _, _ = policy(fraction=0.5)
    out = await retry.run_recorded("tool.x", Flaky(failures=2), tool="web_search")
    first, second, third = out.attempts
    assert [a.attempt for a in out.attempts] == [1, 2, 3]
    assert [a.tool for a in out.attempts] == ["web_search"] * 3
    assert (first.delay_ms, first.jitter_ms) == (0, 0)
    assert (second.delay_ms, second.jitter_ms) == (1250, 250)
    assert (third.delay_ms, third.jitter_ms) == (2250, 250)
    assert [a.outcome for a in out.attempts] == [
        AttemptOutcome.TIMEOUT,
        AttemptOutcome.TIMEOUT,
        AttemptOutcome.SUCCESS,
    ]
    assert first.error_class == "transient"
    assert first.error_kind == "timeout"
    assert third.error_class is None


async def test_the_jitter_is_part_of_the_delay_never_more_than_it() -> None:
    retry, _, _ = policy(fraction=1.0)
    out = await retry.run_recorded("tool.x", Flaky(failures=5))
    assert all(a.jitter_ms <= a.delay_ms for a in out.attempts)
    assert [a.delay_ms for a in out.attempts] == [0, 1500, 2500, 4500, 8500, 16500]


async def test_attempt_latency_is_measured_by_the_injected_clock() -> None:
    retry, _, clock = policy()

    async def slow() -> str:
        clock.advance(0.25)
        return "ok"

    out = await retry.run_recorded("tool.x", slow)
    assert out.attempts[0].latency_ms == 250


async def test_a_failure_leaves_its_message_and_trail_on_the_exception() -> None:
    retry, _, _ = policy()
    with pytest.raises(errors.ToolTimeoutError) as caught:
        await retry.run_recorded("tool.x", Flaky(failures=99))
    trail = trail_of(caught.value)
    assert len(trail) == 6
    assert trail[-1].message == "slow"
    assert trail[-1].error_kind == "timeout"


def test_an_exception_with_no_trail_has_an_empty_one() -> None:
    assert trail_of(RuntimeError("x")) == ()


async def test_each_attempt_is_a_span_with_its_number_delay_and_outcome() -> None:
    clock = FakeClock()
    tracer = Tracer(trace_id="tr_retry", clock=clock)
    retry, _, _ = policy(fraction=0.0, tracer=tracer)
    await retry.run("tool.x", Flaky(failures=2))
    spans = [s for s in tracer.spans if s.kind is SpanKind.ATTEMPT]
    assert [s.name for s in spans] == ["tool.x#1", "tool.x#2", "tool.x#3"]
    assert [s.attrs["attempt"] for s in spans] == [1, 2, 3]
    assert [s.attrs["delay_ms"] for s in spans] == [0, 1000, 2000]
    assert [s.attrs["outcome"] for s in spans] == ["timeout", "timeout", "success"]
    assert spans[0].attrs["error_kind"] == "timeout"


# ---------------------------------------------------------------------------- the inert policy
async def test_the_single_attempt_policy_still_records_its_one_attempt() -> None:
    out = await NoRetryPolicy().run_recorded("tool.x", Flaky(failures=0), tool="t")
    assert [a.attempt for a in out.attempts] == [1]
    exc = errors.ToolTimeoutError("slow", tool="t")
    with pytest.raises(errors.ToolTimeoutError):
        await NoRetryPolicy().run_recorded("tool.x", Flaky(failures=9, exc=exc), tool="t")
    assert len(trail_of(exc)) == 1


# ---------------------------------------------------------------------------- configuration
def write(tmp_path: Path, mutate: Any) -> Path:
    document = yaml.safe_load(SOURCE.read_text("utf-8"))
    mutate(document)
    (tmp_path / "retry.yaml").write_text(yaml.safe_dump(document), "utf-8")
    return tmp_path


def test_the_shipped_configuration_loads() -> None:
    assert load_retry_config().defaults == CONFIG.defaults


@pytest.mark.parametrize(
    ("label", "mutate", "message"),
    [
        ("negative delay", lambda d: d["defaults"].update(initial_delay_s=0), "initial_delay_s"),
        ("shrinking multiplier", lambda d: d["defaults"].update(multiplier=0.5), "multiplier"),
        ("too many retries", lambda d: d["defaults"].update(max_retries=50), "max_retries"),
        ("jitter beyond the range", lambda d: d["defaults"].update(jitter_max_ms=99999), "jitter"),
        ("initial above the cap", lambda d: d["defaults"].update(max_delay_s=0.5), "max_delay_s"),
        ("unknown field", lambda d: d["defaults"].update(surprise=1), "surprise"),
        (
            "override breaks the cap",
            lambda d: d["overrides"].update({"x.*": {"initial_delay_s": 50}}),
            "max_delay_s",
        ),
        (
            "unknown override field",
            lambda d: d["overrides"]["tool.web_search"].update(nope=1),
            "nope",
        ),
    ],
)
def test_a_bad_configuration_is_refused_at_load(
    tmp_path: Path, label: str, mutate: Any, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_retry_config(write(tmp_path, mutate))


def test_a_missing_configuration_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_retry_config(tmp_path)


def test_the_backoff_config_validates_directly() -> None:
    with pytest.raises(ValueError, match="max_delay_s"):
        BackoffConfig(
            initial_delay_s=5,
            multiplier=2,
            max_retries=1,
            max_delay_s=1,
            jitter_max_ms=0,
            honor_retry_after=True,
            max_retry_after_s=10,
            deadline_margin_s=0,
        )
