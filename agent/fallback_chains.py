"""Fallback chains: when a whole tool call fails, try the next source (P34; PRD §52; §6, §9).

:class:`ChainWalker` wraps a :class:`~tools.executor.ToolRunner` (the executor, or the fault
injector over it). A call that succeeds passes through untouched. A call that fails is classified
by the error policy; unless the failure's recovery is not "ask another source" (a run-level stop, a
replan) the walker goes down the tool's chain from ``config/fallbacks.yaml`` and returns the first
usable answer.

**What a step is.** Only a *variant* is executed: the same tool called again with other arguments
(another provider, no document download). It returns the tool's own output model, so the substitute
is validated as the primary's and no translation can drift. Memory is answered by the step
executor's gate before the call; internal steps are walked by the tool and reported by it;
unimplemented steps are never run and the file names their debt. A variant is skipped, never
attempted, when it would repeat what was already tried.

**What a served fallback says.** The result keeps the primary's tool name (the caller asked for it)
with ``status=fallback``, ``served_by`` naming the step, ``confidence_penalty`` (the larger of the
step's cost and the failing kind's cost: one substitution is charged once, ADR-117), ``disclosure``
(what failed, what served, what it costs) and ``material`` when the substitute is of materially
lower quality. The attempt trail holds every physical attempt of every link, so the failure that
caused the fallback stays on the record (metric AB-2).

**Re-fetch.** Blueprint section 9 allows one re-fetch of a response that failed validation
(``malformed``) before the chain: the identical call is issued once more, and a second response
that is usable is returned with a disclosure saying so. It costs no confidence (the data is the
tool's own); the failed first attempt is recorded as recovered by ``retry``.

**Exhaustion.** When no step serves, the original failure is returned with the steps tried added to
its error and its trail. Nothing is invented; the step executor degrades the step.

**Budgets.** Each variant goes through the same pipeline as any call, so it is a logical call
against the run's budget, its provider's quota and the pacing. A *run* budget that is exhausted
stops the walk (a variant would be refused identically); a provider quota that is exhausted is just
another failure and the walk continues to a different provider.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, Field

from ara.clock import Clock, SystemClock
from ara.error_policy import (
    Classification,
    ErrorKind,
    ErrorPolicy,
    RecoveryAction,
    default_error_policy,
)
from ara.errors import AraError, BudgetExhaustedError, SchemaValidationError
from ara.fallbacks import FallbacksConfig, ToolFallbackStep, load_fallbacks
from ara.logging import get_logger
from ara.models.base import AraModel
from ara.models.enums import SpanKind, ToolStatus
from ara.models.evidence import AttemptRecord, ToolResult
from ara.tracing import Tracer
from tools.executor import ToolRunner, failure_result
from tools.tool_registry import ToolRegistry

__all__ = ["ChainFallbackHook", "ChainWalker", "FallbackEvent"]

_LOGGER = get_logger("agent.fallback_chains")
_MAX_ATTEMPTS = 20
"""``AttemptRecord`` numbers run 1-20; a longer trail keeps its most recent attempts."""


class FallbackEvent(AraModel):
    """What happened at one link of a walked chain."""

    primary: str
    step: str
    outcome: Literal["served", "failed", "skipped", "stopped"]
    reason: str = Field(max_length=400)
    error_kind: str | None = None
    penalty: float = Field(default=0.0, ge=0.0, le=1.0)


class ChainFallbackHook:
    """Tells the error handler whether a tool has a chain it can walk (``FallbackHook``)."""

    def __init__(self, config: FallbacksConfig | None = None) -> None:
        self._config = config or load_fallbacks()

    def has_fallback(self, tool: str, kind: ErrorKind) -> bool:
        """Return True when ``tool`` has a variant step to try."""
        del kind
        return bool(self._config.wired_steps(tool))


class ChainWalker:
    """A :class:`~tools.executor.ToolRunner` that walks the tool's chain when a call fails.

    Args:
        inner: The runner that performs one logical call.
        registry: Validates the variant's arguments against the tool's own schema.
        config: ``config/fallbacks.yaml``; the shipped file by default.
        errors: The error policy; the shipped one by default.
        tracer: Emits one ``fallback`` span per link considered.
        clock: Injected time source, for the call's latency.
    """

    def __init__(
        self,
        inner: ToolRunner,
        registry: ToolRegistry,
        *,
        config: FallbacksConfig | None = None,
        errors: ErrorPolicy | None = None,
        tracer: Tracer | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._inner = inner
        self._registry = registry
        self._config = config or load_fallbacks()
        self._errors = errors or default_error_policy()
        self._tracer = tracer
        self._clock = clock or SystemClock()
        self._events: list[FallbackEvent] = []

    @property
    def events(self) -> tuple[FallbackEvent, ...]:
        """Every link considered so far, in order (the run's fallback log)."""
        return tuple(self._events)

    # ------------------------------------------------------------------ the runner contract
    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        """Run ``name``; on failure walk its chain and return the first usable answer."""
        started = self._clock.monotonic()
        result = await self._inner.execute(
            name, args, cache_class=cache_class, bypass_cache=bypass_cache
        )
        if result.succeeded:
            return result
        verdict = self._verdict(result)
        # "Use it, flagged" needs something to flag. A stale failure that carries no payload (the
        # only data was too old to cite and none came back) has nothing to use, so the chain walks.
        nothing_to_flag = verdict.action is RecoveryAction.USE_FLAGGED and not result.data
        if verdict.action.value in self._config.walk.skip_actions and not nothing_to_flag:
            return result
        try:
            base = self._registry.validate_args(name, args)
        except SchemaValidationError:
            return result  # a malformed call has nothing to vary; the failure stands
        if verdict.kind is ErrorKind.CIRCUIT_OPEN:
            # The tool's circuit is open: a variant shares it and would be refused the same way
            # without reaching a provider (TD-187). The executor goes to memory or another tool.
            self._events.append(
                FallbackEvent(
                    primary=name,
                    step="(chain)",
                    outcome="skipped",
                    reason="the circuit is open for the tool; its variants share it",
                    error_kind=verdict.kind.value,
                )
            )
            return result
        if verdict.action is RecoveryAction.REFETCH:
            result, state = await self._refetch(
                name, args, verdict, result, cache_class, bypass_cache, started
            )
            if state != "failed":
                return result
        if not self._config.wired_steps(name):
            return result
        return await self._walk(
            name, base, verdict, result, cache_class, bypass_cache, started=started
        )

    # ------------------------------------------------------------------ the re-fetch
    async def _refetch(
        self,
        name: str,
        args: Mapping[str, Any],
        verdict: Classification,
        failed: ToolResult,
        cache_class: str | None,
        bypass_cache: bool,
        started: float,
    ) -> tuple[ToolResult, Literal["served", "failed", "stopped"]]:
        """Re-issue a call whose response was unusable, as many times as the table allows (§9).

        Returns the answer and ``served`` when a re-fetch worked; otherwise the failure, now
        carrying the re-fetch's attempts, and ``failed`` so the chain walk goes on, or ``stopped``
        when the run budget ended it (a chain call would be refused identically).
        """
        trail = list(failed.attempts)
        for _ in range(verdict.refetches):
            try:
                again = await self._inner.execute(
                    name, args, cache_class=cache_class, bypass_cache=bypass_cache
                )
            except BudgetExhaustedError as exc:
                self._note(name, "refetch", "stopped", f"run budget: {exc.message[:200]}", None)
                return failed.model_copy(update={"attempts": _renumber(trail)}), "stopped"
            except AraError as exc:
                again = failure_result(name, exc, latency_ms=0, policy=self._errors)
            if again.succeeded:
                self._note(name, "refetch", "served", "a second request returned usable data", None)
                text = (
                    f"{name} returned an unusable response ({failed.error or 'malformed'}) and "
                    "was asked once more; the second response is the one used."
                )
                served = again.model_copy(
                    update={
                        "attempts": _renumber([*trail, *again.attempts]),
                        "disclosure": text[:1200],
                        "latency_ms": self._elapsed_ms(started),
                    }
                )
                return served, "served"
            trail.extend(again.attempts)
            self._note(name, "refetch", "failed", again.error or "the call failed", None)
            failed = again
        return failed.model_copy(update={"attempts": _renumber(trail)}), "failed"

    # ------------------------------------------------------------------ the walk
    async def _walk(
        self,
        name: str,
        base: BaseModel,
        verdict: Classification,
        failed: ToolResult,
        cache_class: str | None,
        bypass_cache: bool,
        *,
        started: float,
    ) -> ToolResult:
        policy = self._config.walk
        trail: list[AttemptRecord] = list(failed.attempts)
        tried = {
            key: _as_set(getattr(base, key, None)) for key in _tracked_keys(self._config, name)
        }
        attempted = 0
        cap = policy.max_steps_by_kind.get(verdict.kind.value, policy.max_steps)
        for step in self._config.wired_steps(name):
            if attempted >= min(cap, policy.max_steps):
                break
            variant, why = _variant_args(base, step, tried)
            if variant is None:
                self._note(name, step, "skipped", why, verdict.kind)
                continue
            try:
                self._registry.validate_args(name, variant)
            except SchemaValidationError as exc:
                self._note(name, step, "skipped", f"not a valid call: {exc.message[:160]}", None)
                continue
            attempted += 1
            _mark_tried(tried, variant, step)
            try:
                got = await self._inner.execute(
                    name, variant, cache_class=cache_class, bypass_cache=bypass_cache
                )
            except BudgetExhaustedError as exc:
                self._note(name, step, "stopped", f"run budget: {exc.message[:200]}", None)
                break
            except AraError as exc:
                got = failure_result(name, exc, latency_ms=0, policy=self._errors)
            if got.succeeded:
                return self._served(name, step, verdict, failed, got, trail, started)
            trail.extend(got.attempts)
            kind = self._verdict(got).kind
            self._note(name, step, "failed", got.error or "the call failed", kind)
        return self._exhausted(name, failed, trail, started)

    def _served(
        self,
        name: str,
        step: ToolFallbackStep,
        verdict: Classification,
        failed: ToolResult,
        got: ToolResult,
        trail: list[AttemptRecord],
        started: float,
    ) -> ToolResult:
        penalty = round(min(1.0, max(step.penalty, verdict.penalty, got.confidence_penalty)), 4)
        attempts = _renumber([*trail, *got.attempts])
        served_by = f"{name}:{step.id}"
        cause = (failed.error or verdict.kind.value)[:140]
        text = (
            f"{name} failed ({verdict.kind.value}: {cause}); the answer comes from {served_by} "
            f"instead. {step.note} Confidence reduced by {penalty:.2f}."
        )
        if got.cache_hit:
            text += " The substitute was served from cache."
        self._note(name, step, "served", step.note, verdict.kind, penalty)
        return got.model_copy(
            update={
                "tool": name,
                "status": ToolStatus.FALLBACK,
                "served_by": served_by,
                "confidence_penalty": penalty,
                "disclosure": text[:1200],
                "material": step.material or got.material,
                "attempts": attempts,
                "cache_hit": False if attempts else got.cache_hit,
                "latency_ms": self._elapsed_ms(started),
            }
        )

    def _exhausted(
        self, name: str, failed: ToolResult, trail: list[AttemptRecord], started: float
    ) -> ToolResult:
        mine = [e for e in self._events if e.primary == name and e.outcome != "skipped"][-6:]
        tried = ", ".join(f"{e.step} ({e.outcome})" for e in mine)
        if not tried:
            return failed
        error = f"{failed.error or 'the call failed'}; fallback chain exhausted: {tried}"
        return failed.model_copy(
            update={
                "error": error[:500],
                "attempts": _renumber(trail),
                "disclosure": f"{name} failed and every fallback step failed too: {tried}."[:1200],
                "latency_ms": self._elapsed_ms(started),
            }
        )

    # ------------------------------------------------------------------ helpers
    def _verdict(self, result: ToolResult) -> Classification:
        last = result.attempts[-1] if result.attempts else None
        kind = ErrorKind(last.error_kind) if last and last.error_kind else ErrorKind.UNKNOWN
        return self._errors.classify_kind(kind)

    def _note(
        self,
        name: str,
        step: ToolFallbackStep | str,
        outcome: Literal["served", "failed", "skipped", "stopped"],
        reason: str,
        kind: ErrorKind | None,
        penalty: float = 0.0,
    ) -> None:
        event = FallbackEvent(
            primary=name,
            step=step if isinstance(step, str) else step.id,
            outcome=outcome,
            reason=reason[:400] or outcome,
            error_kind=kind.value if kind else None,
            penalty=penalty,
        )
        self._events.append(event)
        _LOGGER.info("fallback_step", **event.model_dump(exclude_none=True))
        if self._tracer is not None:
            with self._tracer.span(
                SpanKind.FALLBACK,
                name,
                component="agent",
                attrs=event.model_dump(exclude_none=True),
            ):
                pass

    def _elapsed_ms(self, started: float) -> int:
        return max(0, int((self._clock.monotonic() - started) * 1000))


def _tracked_keys(config: FallbacksConfig, tool: str) -> tuple[str, ...]:
    keys: list[str] = []
    for step in config.wired_steps(tool):
        keys.extend(k for k in step.minus_tried if k not in keys)
    return tuple(keys)


def _as_set(value: Any) -> set[Any]:
    if value is None:
        return set()
    return set(value) if isinstance(value, (list, tuple, set, frozenset)) else {value}


def _variant_args(
    base: BaseModel, step: ToolFallbackStep, tried: dict[str, set[Any]]
) -> tuple[dict[str, Any] | None, str]:
    """Return the variant's arguments, or ``(None, why)`` when the step does not apply."""
    original = base.model_dump(mode="python")
    for field in step.requires:
        if not original.get(field):
            return None, f"does not apply: the original call has no {field}"
    variant = {**original, **step.override}
    for key in step.minus_tried:
        universe = step.override.get(key)
        if universe is None:
            universe = type(base).model_fields[key].default
        remaining = [v for v in universe if v not in tried.get(key, set())]
        if not remaining:
            return None, f"already tried: every {key} value was used"
        variant[key] = remaining
    if variant == original:
        return None, "identical to the original call"
    return variant, ""


def _mark_tried(
    tried: dict[str, set[Any]], variant: Mapping[str, Any], step: ToolFallbackStep
) -> None:
    for key in step.minus_tried:
        tried.setdefault(key, set()).update(_as_set(variant.get(key)))


def _renumber(trail: list[AttemptRecord]) -> tuple[AttemptRecord, ...]:
    """Number a chain's attempts 1..n, keeping the most recent when there are more than the cap."""
    kept = trail[-_MAX_ATTEMPTS:]
    return tuple(a.model_copy(update={"attempt": i}) for i, a in enumerate(kept, start=1))
