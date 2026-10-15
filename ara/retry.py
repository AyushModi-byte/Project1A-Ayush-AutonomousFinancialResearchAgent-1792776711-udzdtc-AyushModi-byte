"""Retry with exponential backoff and jitter (P33; PRD §47-§50, source A4.3, ERR-001).

:class:`ExponentialBackoffRetry` is the real implementation of the
:class:`~ara.resilience.RetryPolicy` seam that has been inert since P05. It is a thin, explicit
layer over :mod:`tenacity` (the PRD's choice): tenacity owns the attempt loop and the awaiting;
this module supplies the three decisions tenacity asks for - *whether* to retry, *how long* to
wait, and the bookkeeping around each attempt.

**Whether.** Only a failure the error policy (:mod:`ara.error_policy`) calls retryable - a transient
kind - and no more often than that kind's ``retries`` or the operation's ``max_retries``, whichever
is smaller. Auth, malformed, missing, quota and unknown failures are raised at once. A retry is also
declined when the run's budget cannot take another attempt, when the task deadline cannot
accommodate the wait plus one more attempt, and when the provider's ``Retry-After`` is longer than
the configured ceiling (the allowance will not clear inside this run, so the fallback chain should
take over). The reason is left on the exception's context as ``retry_stopped``.

**How long.** ``min(initial * multiplier ** (n - 1), max_delay)``, raised to ``Retry-After`` when
that is larger (PRD §48), plus additive jitter uniform in ``[0, jitter_max_ms]`` (PRD §49). With the
shipped defaults: 1, 2, 4, 8 and 16 seconds plus 0-500 ms before retries 1 to 5.

**No real time in tests.** The sleeper, the random generator and the clock are injected, so the
schedule is asserted exactly and nothing waits (CLAUDE.md section 2).

**What it records.** One :class:`~ara.models.evidence.AttemptRecord` per physical attempt (number,
delay, jitter, latency, outcome, class, kind) and one ``attempt`` span per attempt when a tracer is
injected. A call that finally fails raises the *original* exception with the trail attached
(:func:`ara.attempts.trail_of`).
"""

from __future__ import annotations

import fnmatch
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, TypeVar

import yaml
from pydantic import Field, ValidationError, model_validator
from tenacity import AsyncRetrying, RetryCallState

from ara.attempts import attach_trail, failed_attempt, succeeded_attempt
from ara.clock import Clock, SystemClock
from ara.config import project_root
from ara.error_policy import ErrorPolicy, default_error_policy
from ara.errors import AraError, ConfigError
from ara.models.base import AraModel
from ara.models.enums import SpanKind
from ara.models.evidence import AttemptRecord
from ara.ratelimit import AsyncioSleeper, Sleeper
from ara.resilience import AttemptGate, RetryRun
from ara.tracing import Tracer

__all__ = [
    "BackoffConfig",
    "ExponentialBackoffRetry",
    "RetryConfig",
    "backoff_s",
    "default_retry_config",
    "load_retry_config",
]

RETRY_FILE: Final[str] = "retry.yaml"
_T = TypeVar("_T")


class BackoffConfig(AraModel):
    """The backoff parameters in force for one operation."""

    initial_delay_s: float = Field(gt=0.0, le=60.0)
    multiplier: float = Field(ge=1.0, le=10.0)
    max_retries: int = Field(ge=0, le=10)
    max_delay_s: float = Field(gt=0.0, le=600.0)
    jitter_max_ms: int = Field(ge=0, le=5000)
    honor_retry_after: bool
    max_retry_after_s: float = Field(gt=0.0, le=3600.0)
    deadline_margin_s: float = Field(ge=0.0, le=60.0)

    @model_validator(mode="after")
    def _coherent(self) -> BackoffConfig:
        if self.initial_delay_s > self.max_delay_s:
            raise ValueError("initial_delay_s must not exceed max_delay_s")
        return self


class Override(AraModel):
    """Fields an operation overrides; anything left out keeps the default."""

    initial_delay_s: float | None = Field(default=None, gt=0.0, le=60.0)
    multiplier: float | None = Field(default=None, ge=1.0, le=10.0)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    max_delay_s: float | None = Field(default=None, gt=0.0, le=600.0)
    jitter_max_ms: int | None = Field(default=None, ge=0, le=5000)


class RetryConfig(AraModel):
    """``config/retry.yaml``."""

    version: int
    defaults: BackoffConfig
    overrides: dict[str, Override] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _overrides_are_valid(self) -> RetryConfig:
        for key in self.overrides:
            self.for_operation(key.replace("*", "x"))  # raises if a merged value is invalid
        return self

    def for_operation(self, operation: str) -> BackoffConfig:
        """Return the parameters for ``operation``.

        An exact override wins, then the first matching glob, then the defaults.
        """
        chosen = self.overrides.get(operation)
        if chosen is None:
            chosen = next(
                (o for key, o in self.overrides.items() if fnmatch.fnmatchcase(operation, key)),
                None,
            )
        if chosen is None:
            return self.defaults
        patch = chosen.model_dump(exclude_none=True)
        return BackoffConfig.model_validate({**self.defaults.model_dump(), **patch})


def backoff_s(config: BackoffConfig, retry_number: int) -> float:
    """Return the backoff before retry ``retry_number`` (1 for the first retry), without jitter."""
    if retry_number < 1:
        raise ValueError("retry_number counts from 1")
    return min(config.initial_delay_s * config.multiplier ** (retry_number - 1), config.max_delay_s)


def load_retry_config(config_dir: Path | None = None) -> RetryConfig:
    """Load and validate ``config/retry.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid.
    """
    path = (config_dir or project_root() / "config") / RETRY_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return RetryConfig.model_validate(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}", context={"file": RETRY_FILE}) from exc
    except (ValidationError, ValueError) as exc:
        raise ConfigError(
            f"{path.name} is invalid: {str(exc)[:400]}", context={"file": RETRY_FILE}
        ) from exc


def default_retry_config() -> RetryConfig:
    """Return the shipped retry configuration."""
    return load_retry_config()


@dataclass(frozen=True, slots=True)
class _Plan:
    """The wait decided before one retry."""

    delay_s: float
    jitter_ms: int


@dataclass(slots=True)
class _Call:
    """Bookkeeping for one logical call."""

    operation: str
    tool: str
    config: BackoffConfig
    gate: AttemptGate | None
    attempts: list[AttemptRecord] = field(default_factory=list)
    plans: dict[int, _Plan] = field(default_factory=dict)
    pending: _Plan | None = None
    stopped: str | None = None


class ExponentialBackoffRetry:
    """The real retry policy: backoff, jitter, ``Retry-After``, budget- and deadline-aware.

    Args:
        config: ``config/retry.yaml``; the shipped one by default.
        errors: The error policy that says what is retryable; the shipped one by default.
        sleeper: Waits; :class:`~ara.ratelimit.AsyncioSleeper` by default, a fake in tests.
        rng: Source of jitter; a fresh :class:`random.Random` by default, seeded in tests.
        clock: Measures attempt latency.
        tracer: When given, each attempt is an ``attempt`` span carrying its number, delay,
            jitter and outcome.
    """

    def __init__(
        self,
        config: RetryConfig | None = None,
        errors: ErrorPolicy | None = None,
        *,
        sleeper: Sleeper | None = None,
        rng: random.Random | None = None,
        clock: Clock | None = None,
        tracer: Tracer | None = None,
    ) -> None:
        self._config = config or default_retry_config()
        self._errors = errors or default_error_policy()
        self._sleeper: Sleeper = sleeper or AsyncioSleeper()
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not security
        self._clock: Clock = clock or SystemClock()
        self._tracer = tracer

    # ------------------------------------------------------------------ the seam
    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call`` with retries and return its value."""
        return (await self.run_recorded(operation, call)).value

    async def run_recorded(
        self,
        operation: str,
        call: Callable[[], Awaitable[_T]],
        *,
        tool: str | None = None,
        gate: AttemptGate | None = None,
    ) -> RetryRun[_T]:
        """Execute ``call`` with retries; return its value and the attempts made.

        Raises:
            Exception: The original exception of the last attempt, with the attempt trail attached
                and, when a retry was declined for a reason other than the retry bound, that reason
                in ``context['retry_stopped']`` (an :class:`~ara.errors.AraError`).
        """
        state = _Call(
            operation=operation,
            tool=tool or operation,
            config=self._config.for_operation(operation),
            gate=gate,
        )
        retrying = AsyncRetrying(
            sleep=self._sleeper.sleep,
            wait=lambda rs: self._wait(state, rs),
            retry=lambda rs: self._should_retry(state, rs),
            reraise=True,
        )
        try:
            value: _T = await retrying(self._attempt, state, call)
        except Exception as exc:
            attach_trail(exc, state.attempts)
            if state.stopped is not None and isinstance(exc, AraError):
                exc.context["retry_stopped"] = state.stopped
            raise
        return RetryRun(value, tuple(state.attempts))

    # ------------------------------------------------------------------ one attempt
    async def _attempt(self, state: _Call, call: Callable[[], Awaitable[_T]]) -> _T:
        number = len(state.attempts) + 1
        plan, state.pending = state.pending, None
        delay_ms = 0 if plan is None else round(plan.delay_s * 1000)
        jitter_ms = 0 if plan is None else plan.jitter_ms
        if number > 1 and state.gate is not None:
            state.gate.begin_attempt()
        started = self._clock.monotonic()

        def latency() -> int:
            return max(0, int((self._clock.monotonic() - started) * 1000))

        if self._tracer is None:
            return await self._execute(state, call, number, delay_ms, jitter_ms, latency)
        with self._tracer.span(
            SpanKind.ATTEMPT,
            f"{state.operation}#{number}",
            component="retry",
            attrs={"attempt": number, "delay_ms": delay_ms, "jitter_ms": jitter_ms},
        ) as span:
            try:
                value = await self._execute(state, call, number, delay_ms, jitter_ms, latency)
            except Exception:
                last = state.attempts[-1]
                span.attrs.update({"outcome": last.outcome.value, "error_kind": last.error_kind})
                raise
            span.attrs["outcome"] = "success"
            return value

    async def _execute(
        self,
        state: _Call,
        call: Callable[[], Awaitable[_T]],
        number: int,
        delay_ms: int,
        jitter_ms: int,
        latency: Callable[[], int],
    ) -> _T:
        try:
            value = await call()
        except Exception as exc:
            state.attempts.append(
                failed_attempt(
                    number=number,
                    tool=state.tool,
                    exc=exc,
                    policy=self._errors,
                    delay_ms=delay_ms,
                    jitter_ms=jitter_ms,
                    latency_ms=latency(),
                )
            )
            raise
        state.attempts.append(
            succeeded_attempt(
                number=number,
                tool=state.tool,
                delay_ms=delay_ms,
                jitter_ms=jitter_ms,
                latency_ms=latency(),
            )
        )
        return value

    # ------------------------------------------------------------------ the decisions
    def _should_retry(self, state: _Call, retry_state: RetryCallState) -> bool:
        outcome = retry_state.outcome
        if outcome is None or not outcome.failed:
            return False
        exc = outcome.exception()
        if exc is None:
            return False
        verdict = self._errors.classify(exc)
        if not verdict.retryable:
            return False
        retries_so_far = retry_state.attempt_number - 1
        if retries_so_far >= min(verdict.retries, state.config.max_retries):
            return False
        plan = self._plan(state.config, verdict.retry_after_s, retries_so_far + 1)
        if plan is None:
            state.stopped = (
                f"Retry-After {verdict.retry_after_s:g}s exceeds the "
                f"{state.config.max_retry_after_s:g}s ceiling; the allowance will not clear "
                "inside this run"
            )
            return False
        gate = state.gate
        if gate is not None:
            if not gate.can_attempt():
                state.stopped = "the run's attempt allowance or deadline is spent"
                return False
            remaining = gate.remaining_seconds()
            if remaining is not None and plan.delay_s + state.config.deadline_margin_s >= remaining:
                state.stopped = (
                    f"a {plan.delay_s:.1f}s wait and another attempt do not fit in the "
                    f"{max(remaining, 0.0):.1f}s left before the deadline"
                )
                return False
        state.plans[retry_state.attempt_number] = plan
        state.pending = plan
        return True

    def _plan(
        self, config: BackoffConfig, retry_after_s: float | None, retry_number: int
    ) -> _Plan | None:
        wait = backoff_s(config, retry_number)
        if config.honor_retry_after and retry_after_s is not None:
            if retry_after_s > config.max_retry_after_s:
                return None
            wait = max(wait, retry_after_s)
        jitter_ms = self._rng.uniform(0.0, float(config.jitter_max_ms))
        return _Plan(delay_s=wait + jitter_ms / 1000.0, jitter_ms=int(jitter_ms))

    @staticmethod
    def _wait(state: _Call, retry_state: RetryCallState) -> float:
        return state.plans[retry_state.attempt_number].delay_s
