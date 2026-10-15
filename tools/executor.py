"""The tool execution pipeline (PRD §21, §51, §83; Blueprint §6).

One method — :meth:`ToolExecutor.execute` — runs every tool call in the system, in the order
PRD §21 fixes:

    validate args → cache lookup → circuit check → budget check → rate-limit acquire →
    timeout-wrapped execute → validate output → ToolResult with Provenance → trace span

**The order is the design, not an implementation detail.** Each step sits where it does because the
step before it is cheaper or more final:

* Validation precedes everything, because a malformed call must not spend a cache lookup, let alone
  quota.
* The cache precedes the breaker and the budget, because a hit spends neither — and a tool whose
  breaker is open can still answer from cache. Refusing a free, already-fetched answer because the
  live source is down is the opposite of resilience.
* The breaker precedes the budget, which precedes the limiter, because each refusal costs more than
  the last: the breaker refuses instantly, the quota check is a local read, and the limiter
  *waits*. Waiting out a limiter only to be refused by a quota burns the deadline for nothing.
* The timeout wraps the call alone, so a limiter delay cannot eat the tool's own allowance.

**Retry and the breaker are hooks.** :class:`~ara.resilience.NoRetryPolicy` and
:class:`~ara.resilience.AlwaysClosedBreaker` are the defaults and both are inert: this layer must
not appear to recover from anything until P33-P35 make it actually do so (CLAUDE.md §0.2, TD-001,
TD-002). Swapping them in is a constructor argument.

**Nothing here invents a result.** A failure produces a ``ToolResult`` with
:attr:`~ara.models.enums.ToolStatus.ERROR` and a redacted message, never a plausible payload; a
stale entry served under stale-if-error is flagged and carries a disclosed confidence penalty. The
executor does not walk the fallback chain — that is P34 — so one call either succeeds, fails, or is
refused, and says which.

**What is raised rather than returned.** A tool's own failure comes back as an error *result*, so
one dead source cannot abort a plan that could degrade instead (ERR-004). Three things are raised,
because each is a property of the run rather than of the data: an unavailable tool (a planning
bug), an exhausted run budget (every later call would fail identically), and any exception that is
not an :class:`~ara.errors.AraError` (a defect in the tool, not a data-availability problem — tool
implementations are contracted to translate provider reality into ``ara.errors``, Blueprint §6).
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel

from ara.attempts import attach_trail, failed_attempt, trail_of
from ara.budget import BudgetGovernor, TaskBudget
from ara.cache import CacheEntry, SqliteCache, cache_key
from ara.clock import Clock, SystemClock
from ara.error_policy import ErrorKind, ErrorPolicy, default_error_policy
from ara.errors import (
    AraError,
    CacheError,
    CircuitOpenError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolTimeoutError,
)
from ara.http import request_timeouts
from ara.models.enums import SpanKind, ToolStatus
from ara.models.evidence import AttemptRecord, ToolResult
from ara.ratelimit import ProviderRateLimiter
from ara.resilience import AlwaysClosedBreaker, CircuitBreaker, NoRetryPolicy, RetryPolicy
from ara.tracing import Span, Tracer
from tools.base import BaseTool, ToolSpec
from tools.tool_registry import ToolRegistry

__all__ = ["ToolExecutor", "ToolRunner", "failure_result"]


class ToolExecutor:
    """Runs one logical tool call through the PRD §21 pipeline.

    Args:
        registry: Where tools and their resolved specs come from.
        cache: TTL cache. ``None`` disables caching for every call, which is what a fault-injection
            run wants; it is not the same as a tool declaring no cache class.
        governor: Provider quota governor. ``None`` leaves provider quotas unenforced, which is
            only correct for a registry of purely local tools.
        limiter: Per-provider token buckets. ``None`` means unpaced.
        tracer: Emits the ``tool_call`` span. ``None`` disables tracing.
        task_budget: The run's logical-call, attempt and deadline allowance (ADR-007).
        errors: The error policy (``config/error_policy.yaml``): decides each failure's kind,
            attempt outcome and whether it counts toward the breaker. The shipped policy by
            default.
        retry: Retry policy hook (ERR-001). Inert by default (TD-001).
        breaker: Circuit-breaker hook (ERR-003). Inert by default (TD-002).
        clock: Injected time source.
        stale_if_error: Whether an expired cache entry may be served when the live call fails.
            Defaults to the manifest's policy.
        stale_penalty: Confidence deduction applied when one is. Defaults to the manifest's.
    """

    __slots__ = (
        "_breaker",
        "_cache",
        "_clock",
        "_errors",
        "_governor",
        "_limiter",
        "_registry",
        "_retry",
        "_stale_if_error",
        "_stale_penalty",
        "_task_budget",
        "_tracer",
    )

    def __init__(
        self,
        registry: ToolRegistry,
        *,
        cache: SqliteCache | None = None,
        governor: BudgetGovernor | None = None,
        limiter: ProviderRateLimiter | None = None,
        tracer: Tracer | None = None,
        task_budget: TaskBudget | None = None,
        errors: ErrorPolicy | None = None,
        retry: RetryPolicy | None = None,
        breaker: CircuitBreaker | None = None,
        clock: Clock | None = None,
        stale_if_error: bool | None = None,
        stale_penalty: float | None = None,
    ) -> None:
        self._registry = registry
        self._cache = cache
        self._governor = governor
        self._limiter = limiter
        self._tracer = tracer
        self._task_budget = task_budget
        self._errors: ErrorPolicy = errors or default_error_policy()
        self._retry: RetryPolicy = retry or NoRetryPolicy()
        self._breaker: CircuitBreaker = breaker or AlwaysClosedBreaker()
        self._clock = clock or SystemClock()
        manifest = registry.manifest
        self._stale_if_error = manifest.stale_if_error if stale_if_error is None else stale_if_error
        self._stale_penalty = (
            manifest.stale_confidence_penalty if stale_penalty is None else stale_penalty
        )

    @property
    def breaker(self) -> CircuitBreaker:
        """Return the breaker hook in force, so a caller can read its state for a report."""
        return self._breaker

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        """Run one logical call to ``name`` and return its :class:`ToolResult`.

        Args:
            name: Registry tool id.
            args: Raw arguments, validated here before the tool sees them.
            cache_class: Overrides the spec's cache class for this call. Needed because one tool can
                return data with different lifetimes — a quarterly statement and a live quote come
                from the same tool (TD-021).
            bypass_cache: Skip the lookup but still store the result. For a verification pass that
                must not be satisfied by the very entry it is checking.

        Returns:
            A result whose ``status`` says what happened.

        Raises:
            ara.errors.ToolNotFoundError: If the tool is unregistered, disabled or locked.
            ara.errors.BudgetExhaustedError: If the run's call or attempt budget, or its deadline,
                is spent.
        """
        spec = self._registry.spec(name)
        tool = self._registry.get(name)
        effective_class = spec.cache_class if cache_class is None else cache_class
        started = self._clock.monotonic()

        if self._tracer is None:
            return await self._pipeline(
                name, args, spec, tool, cache_class, bypass_cache, started, span=None
            )
        with self._tracer.span(
            SpanKind.TOOL_CALL,
            name,
            component="tools",
            attrs={"tool": name, "cache_class": effective_class, "provider": spec.provider},
        ) as span:
            result = await self._pipeline(
                name, args, spec, tool, cache_class, bypass_cache, started, span=span
            )
            span.attrs.update(
                {
                    "status": result.status.value,
                    "cache_hit": result.cache_hit,
                    "attempts": len(result.attempts),
                    "latency_ms": result.latency_ms,
                }
            )
            self._annotate_failure(span, result)
            return result

    def _annotate_failure(self, span: Span, result: ToolResult) -> None:
        """Put the failure's kind and the recovery policy names for it on the span."""
        last = result.attempts[-1] if result.attempts else None
        if result.succeeded or last is None or last.error_kind is None:
            return
        verdict = self._errors.classify_kind(ErrorKind(last.error_kind))
        span.attrs.update({"error_kind": verdict.kind.value, "recovery": verdict.action.value})

    # ------------------------------------------------------------------ pipeline
    async def _pipeline(
        self,
        name: str,
        args: Mapping[str, Any],
        spec: ToolSpec,
        tool: BaseTool,
        cache_class: str | None,
        bypass_cache: bool,
        started: float,
        *,
        span: Span | None,
    ) -> ToolResult:
        """Execute the ordered pipeline. The module docstring explains why the order is this one."""
        # 1. Validate. A malformed call must not reach the cache, let alone the provider.
        try:
            validated = self._registry.validate_args(name, args)
        except SchemaValidationError as exc:
            return self._failure(name, exc, started)

        # An explicit override wins; otherwise the tool may pick a class for these arguments (an
        # annual statement outlives a quarterly one); otherwise the spec's default applies.
        cache_class = (
            cache_class
            if cache_class is not None
            else (tool.cache_class_for(validated) or spec.cache_class)
        )
        if span is not None:
            span.attrs["cache_class"] = cache_class
        key = cache_key(name, _canonical_args(validated))

        # 2. Cache. A hit spends no quota and makes no attempt.
        if not bypass_cache:
            fresh = self._cache_get(key, allow_stale=False)
            if fresh is not None:
                return self._from_cache(name, fresh.payload, started, stale=False)

        # 3-5. Breaker, then budget, then limiter: cheapest refusal first.
        try:
            self._check_breaker(name, span)
            permits = self._check_budget(spec)
            waited_s = await self._acquire(spec, permits)
        except (CircuitOpenError, QuotaExhaustedError) as exc:
            stale = self._stale_fallback(name, key, started)
            return stale if stale is not None else self._failure(name, exc, started)
        if self._task_budget is not None:
            self._task_budget.begin_attempt()

        # 6-7. Execute under the tool's timeout, retrying what the policy says is retryable, then
        # validate the output. Provider quota is consumed per physical attempt (inside `_invoke`).
        try:
            result, trail = await self._invoke(name, tool, validated, spec, permits)
        except (TimeoutError, AraError) as exc:
            if self._errors.classify(exc).breaker:
                self._breaker.record_failure(name)
            stale = self._stale_fallback(name, key, started)
            if stale is not None:
                return stale
            return self._failure(name, exc, started, delay_ms=_ms(waited_s))
        self._breaker.record_success(name)

        # 8-9. Store and assemble. The caller closes the trace span.
        self._cache_set(name, key, result.data, cache_class)
        elapsed = self._elapsed_ms(started)
        first = trail[0].model_copy(update={"delay_ms": max(_ms(waited_s), trail[0].delay_ms)})
        return result.model_copy(update={"latency_ms": elapsed, "attempts": (first, *trail[1:])})

    async def _invoke(
        self, name: str, tool: BaseTool, args: BaseModel, spec: ToolSpec, permits: float
    ) -> tuple[ToolResult, tuple[AttemptRecord, ...]]:
        """Call the tool under its timeout, retrying per the policy, and validate what came back.

        Every physical attempt is charged to the provider (a 429 still moved the provider's own
        counter) and every retry first re-checks the provider's quota and waits for a limiter
        permit, so retrying cannot out-run the pacing or the allowance.

        Returns:
            The result and the attempts that produced it.

        Raises:
            ara.errors.ToolTimeoutError: If the tool exceeds ``spec.timeout_s``. The builtin
                ``TimeoutError`` that :func:`asyncio.wait_for` raises is wrapped, because an
                exception outside the ``ara.errors`` hierarchy carries no
                :class:`~ara.models.enums.ErrorClass` and would therefore be recorded as
                *permanent* - which would stop ERR-001 from ever retrying the single most
                retryable thing a provider does.
            ara.errors.SchemaValidationError: If the payload does not match the output model, or a
                successful result carries no provenance.
            ara.errors.ToolError: Whatever the tool itself raised.

        Any exception carries the attempt trail (:func:`ara.attempts.trail_of`).
        """
        made = 0

        async def attempt() -> ToolResult:
            nonlocal made
            made += 1
            if made > 1:
                self._check_quota(spec)
                await self._acquire(spec, permits)
            try:
                with request_timeouts(
                    min(spec.connect_timeout_s, spec.timeout_s),
                    min(spec.read_timeout_s or spec.timeout_s, spec.timeout_s),
                ):
                    return await asyncio.wait_for(tool.run(args), timeout=spec.timeout_s)
            except TimeoutError as exc:
                raise ToolTimeoutError(
                    f"{name} exceeded its {spec.timeout_s:g}s timeout",
                    tool=name,
                    context={"timeout_s": spec.timeout_s},
                ) from exc
            finally:
                self._consume(spec)

        run = await self._retry.run_recorded(
            f"tool.{name}", attempt, tool=name, gate=self._task_budget
        )
        result = run.value
        if result.succeeded:
            try:
                self._registry.validate_output(name, result.data)
                if not result.provenance:
                    raise SchemaValidationError(
                        f"{name} returned a successful result with no provenance; every statement "
                        "in a report must be traceable to a source (Blueprint section 5).",
                        context={"tool": name, "direction": "output"},
                    )
            except SchemaValidationError as exc:
                final = run.attempts[-1]
                last = failed_attempt(
                    number=final.attempt,
                    tool=name,
                    exc=exc,
                    policy=self._errors,
                    delay_ms=final.delay_ms,
                    jitter_ms=final.jitter_ms,
                    latency_ms=final.latency_ms,
                )
                attach_trail(exc, (*run.attempts[:-1], last))
                raise
        return result, run.attempts

    # ------------------------------------------------------------------ steps
    def _check_breaker(self, name: str, span: Span | None) -> None:
        """Consult the breaker hook.

        Raises:
            ara.errors.CircuitOpenError: If the breaker refuses the call.
        """
        state = self._breaker.state(name)
        if span is not None:
            span.attrs["breaker_state"] = state.value
        if not self._breaker.allows(name):
            raise CircuitOpenError(
                f"circuit for {name} is {state.value}; the call is refused without spending quota "
                "(ERR-003).",
                tool=name,
                context={"tool": name, "breaker_state": state.value},
            )

    def _check_budget(self, spec: ToolSpec) -> float:
        """Check the deadline and the provider quota, then account for the logical call.

        The order inside this step matters too: the quota is checked *before* the logical call is
        counted, so a call refused for an exhausted allowance does not also spend the run's
        research budget. It never reached a provider, and charging it twice would make an exhausted
        free tier look like an over-ambitious plan.

        Returns:
            The rate-limiter permits this call needs.

        Raises:
            ara.errors.BudgetExhaustedError: If the run's call budget or deadline is spent.
            ara.errors.QuotaExhaustedError: If the provider's published allowance is spent.
            ara.errors.ConfigError: If the provider is disabled in configuration.
        """
        if self._task_budget is not None:
            self._task_budget.check_deadline()
        if spec.provider is not None and self._governor is not None:
            self._governor.check(
                spec.provider, requests=spec.cost_requests, credits=spec.cost_credits
            )
        if self._task_budget is not None:
            self._task_budget.begin_call()
        return float(max(spec.cost_requests, 1))

    async def _acquire(self, spec: ToolSpec, permits: float) -> float:
        """Wait for a rate-limit permit, bounded by the task deadline.

        Returns:
            Seconds actually waited, for the attempt record.

        Raises:
            ara.errors.BudgetExhaustedError: If the required wait exceeds the time left.
        """
        if self._limiter is None or spec.provider is None or permits <= 0:
            return 0.0
        max_wait = None if self._task_budget is None else self._task_budget.remaining_seconds()
        return await self._limiter.acquire(spec.provider, permits, max_wait_s=max_wait)

    def _check_quota(self, spec: ToolSpec) -> None:
        """Re-check the provider allowance before a retry (a retry is another request).

        Raises:
            ara.errors.QuotaExhaustedError: If the provider's published allowance is spent.
        """
        if spec.provider is not None and self._governor is not None:
            self._governor.check(
                spec.provider, requests=spec.cost_requests, credits=spec.cost_credits
            )

    def _consume(self, spec: ToolSpec) -> None:
        """Record provider consumption, whether the attempt succeeded or not.

        A 429 still moved the provider's own counter, so a failed attempt is billed; that is why
        this runs in both paths.
        """
        if self._governor is not None and spec.provider is not None:
            self._governor.consume(
                spec.provider, requests=spec.cost_requests, credits=spec.cost_credits
            )

    # ------------------------------------------------------------------ cache
    def _cache_get(self, key: str, *, allow_stale: bool) -> CacheEntry | None:
        """Read the cache, treating a cache failure as a miss.

        A broken cache costs quota, never correctness, so the call proceeds to the live source. The
        counterfactual — raising — would let an unreachable cache file abort a run that could still
        answer.
        """
        if self._cache is None:
            return None
        try:
            return self._cache.get(key, allow_stale=allow_stale)
        except CacheError:
            return None

    def _cache_set(
        self, name: str, key: str, payload: Mapping[str, Any], cache_class: str | None
    ) -> None:
        """Store a successful payload, if its class has a lifetime."""
        if self._cache is None or not payload:
            return
        try:
            self._cache.set(key, tool=name, payload=payload, cache_class=cache_class)
        except CacheError:
            return

    def _stale_fallback(self, name: str, key: str, started: float) -> ToolResult | None:
        """Return an expired cache entry when policy allows it, else None.

        The last resort before reporting failure, and always disclosed: the result is marked
        ``cache_hit`` and carries a confidence penalty, so a stale figure cannot reach a report
        looking fresh (Blueprint §9).
        """
        if not self._stale_if_error:
            return None
        entry = self._cache_get(key, allow_stale=True)
        if entry is None or not entry.stale:
            return None
        return self._from_cache(name, entry.payload, started, stale=True)

    def _from_cache(
        self, name: str, payload: Mapping[str, Any], started: float, *, stale: bool
    ) -> ToolResult:
        """Build a result served from cache. A cache hit records no attempts, by construction."""
        return ToolResult(
            tool=name,
            status=ToolStatus.OK,
            data=dict(payload),
            cache_hit=True,
            latency_ms=self._elapsed_ms(started),
            confidence_penalty=self._stale_penalty if stale else 0.0,
        )

    # ------------------------------------------------------------------ failure
    def _failure(
        self, name: str, exc: BaseException, started: float, *, delay_ms: int = 0
    ) -> ToolResult:
        """Build an error result with a redacted message and a classified attempt record."""
        return failure_result(
            name,
            exc,
            latency_ms=self._elapsed_ms(started),
            delay_ms=delay_ms,
            policy=self._errors,
        )

    def _elapsed_ms(self, started: float) -> int:
        """Return milliseconds elapsed since ``started`` on the monotonic clock."""
        return max(0, int((self._clock.monotonic() - started) * 1000))


@runtime_checkable
class ToolRunner(Protocol):
    """Anything that can run a logical tool call and return its :class:`ToolResult`.

    Exists so that a caller can be wrapped. :class:`ToolExecutor` is the real implementation and
    ``agent.fault_injection.FaultInjector`` is a decorator over one; the graph depends on this
    protocol, so inserting the injector for Challenge 8 changes a constructor argument rather than
    any call site.
    """

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        """Run one logical call to ``name``."""
        ...


def failure_result(
    tool: str,
    exc: BaseException,
    *,
    latency_ms: int,
    delay_ms: int = 0,
    attempt: int = 1,
    policy: ErrorPolicy | None = None,
) -> ToolResult:
    """Build an error :class:`ToolResult` from ``exc``, with a classified attempt record.

    Module-level rather than a method, because two callers need this exact translation and a second
    copy would drift: :class:`ToolExecutor` uses it for real failures and
    ``agent.fault_injection.FaultInjector`` for injected ones, so an injected 429 and a real 429
    produce the same shape. That is what makes a fault-injected run a rehearsal rather than a
    different code path.

    Args:
        tool: Tool the failure is attributed to.
        exc: The failure. An :class:`~ara.errors.AraError` supplies its own redacted message and
            :class:`~ara.models.enums.ErrorClass`; anything else is treated as permanent, because an
            exception that never declared itself retryable must not be retried on a guess.
        latency_ms: Wall time already spent.
        delay_ms: Backoff or pacing delay that preceded the attempt.
        attempt: 1-based attempt number.
        policy: The error policy; the shipped one by default.
    """
    chosen = policy or default_error_policy()
    verdict = chosen.classify(exc)
    message = exc.message if isinstance(exc, AraError) else str(exc)
    trail = trail_of(exc)
    if trail:
        first = trail[0].model_copy(update={"delay_ms": max(delay_ms, trail[0].delay_ms)})
        return ToolResult(
            tool=tool,
            status=ToolStatus.ERROR,
            error=message[:500],
            latency_ms=latency_ms,
            attempts=(first, *trail[1:]),
        )
    return ToolResult(
        tool=tool,
        status=ToolStatus.ERROR,
        error=message[:500],
        latency_ms=latency_ms,
        attempts=(
            AttemptRecord(
                attempt=attempt,
                tool=tool,
                outcome=verdict.outcome,
                delay_ms=delay_ms,
                latency_ms=latency_ms,
                error_class=verdict.error_class.value,
                error_kind=verdict.kind.value,
                message=message[:500],
            ),
        ),
    )


def _ms(seconds: float) -> int:
    """Return ``seconds`` as whole milliseconds, never negative."""
    return max(0, int(seconds * 1000))


def _canonical_args(model: BaseModel) -> dict[str, Any]:
    """Return the cache-key form of validated arguments.

    Dumped from the *validated model* rather than the raw mapping, so two calls differing only in
    which defaults they spelled out produce one cache entry and one fingerprint. ``mode="json"``
    because the key must survive :func:`json.dumps` — :func:`~ara.ids.args_fingerprint` rejects
    anything that does not.
    """
    dumped: dict[str, Any] = model.model_dump(mode="json")
    return dumped
