"""Budget governor: free-tier quotas, per-task call budgets and deadlines (PRD §51, §83).

Three budgets are enforced here, and they are deliberately distinct because they fail for
different reasons and recover on different timescales:

* **Provider quota** — "Tavily has 1,000 credits this month". Counted in :mod:`ara.quota`, which
  persists it, because the allowance outlives the process. Exceeding it raises
  :class:`~ara.errors.QuotaExhaustedError`, which is classed ``QUOTA`` and therefore *not*
  retried: the window resets long after the run ends, so the only useful response is the fallback
  chain.
* **Task call budget** — "this report may make 20 logical calls and 40 attempts" (ADR-007).
  Logical calls and physical attempts are counted separately so that a flaky API cannot consume
  the research budget through retries. Exceeding it raises
  :class:`~ara.errors.BudgetExhaustedError`, which triggers graceful degradation rather than
  failure (ERR-004).
* **Deadline** — the stakeholder SLA from ``config/budgets.yaml`` (4 h standard, 1 h urgent,
  30 min critical; source B4.1, ledger B-16). A call that cannot finish inside the remaining time
  is refused before it starts, so an urgent run degrades on time instead of overrunning quietly.

**A null limit means unmeasurable, never unlimited.** Google stopped publishing Gemini's
free-tier RPD and returns no quota headers (TD-012), so the governor cannot pre-check it. Rather
than pretend, :meth:`BudgetGovernor.remaining` returns ``None`` for that metric, the report
discloses that the remaining quota could not be determined, and
:meth:`BudgetGovernor.mark_exhausted` lets the caller record a 429 that *named* an exhausted
allowance so the rest of the run stops asking.

Rate limiting is a separate concern and lives in :mod:`ara.ratelimit`: a quota says how many calls
are allowed, a rate limit says how fast they may be spent, and conflating them would make a paced
call look like an exhausted one.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ara.clock import Clock, SystemClock
from ara.config import BudgetsConfig, ProviderBudget
from ara.errors import BudgetExhaustedError, ConfigError, QuotaExhaustedError
from ara.models.planning import Budgets
from ara.quota import LIMIT_FIELDS, QuotaSnapshot, QuotaStore

__all__ = [
    "BudgetGovernor",
    "TaskBudget",
]


class BudgetGovernor:
    """Checks and records free-tier consumption per provider (ADR-006).

    Args:
        budgets: Verified limits from ``config/budgets.yaml``.
        store: Persisted counters.
        clock: Injected time source.

    Every external call passes :meth:`check` before it is made and :meth:`consume` after it
    returns. They are separate because a call that is never made must not be billed, and a 429
    that arrives anyway still spent the provider's counter — :meth:`consume` is called in both the
    success and the failure path, which is why it never raises.
    """

    __slots__ = ("_budgets", "_clock", "_store")

    def __init__(
        self, *, budgets: BudgetsConfig, store: QuotaStore, clock: Clock | None = None
    ) -> None:
        self._budgets = budgets
        self._store = store
        self._clock = clock or SystemClock()

    @property
    def store(self) -> QuotaStore:
        """Return the backing quota store."""
        return self._store

    def check(self, provider: str, *, requests: int = 1, tokens: int = 0, credits: int = 0) -> None:
        """Refuse a call that would exceed a published allowance.

        Args:
            provider: Provider key from ``config/budgets.yaml``.
            requests: Requests this call will make.
            tokens: Tokens it is expected to spend, when that is known in advance.
            credits: Provider credits it will cost (Tavily).

        Raises:
            ara.errors.ConfigError: If the provider has no budget entry, or is configured
                ``enabled: false`` (GDELT, NewsAPI, Alpha Vantage — each with a documented reason).
            ara.errors.QuotaExhaustedError: If a published limit would be exceeded, or the
                provider has been marked exhausted for the current window.
        """
        budget = self._budgets.provider(provider)
        if not budget.enabled:
            raise ConfigError(
                f"provider {provider!r} is disabled in config/budgets.yaml ({budget.evidence}); "
                "enable it there or route to a fallback.",
                context={"provider": provider},
            )
        now = self._clock.now()
        block = self._store.blocked_reason(provider, now=now)
        if block is not None:
            window, reason = block
            raise QuotaExhaustedError(
                f"{provider} reported its allowance exhausted for this {window}: {reason}",
                tool=provider,
                context={"provider": provider, "window": window},
            )
        wanted = {"requests": requests, "tokens": tokens, "credits": credits}
        for metric, window, field in LIMIT_FIELDS:
            limit = getattr(budget, field)
            amount = wanted[metric]
            if limit is None or amount == 0:
                continue
            used = self._store.used(provider, metric, window, now=now)
            if used + amount > limit:
                raise QuotaExhaustedError(
                    f"{provider} {metric} allowance for this {window} is spent: "
                    f"{used}/{limit} used, this call needs {amount}.",
                    tool=provider,
                    context={
                        "provider": provider,
                        "metric": metric,
                        "window": window,
                        "used": used,
                        "limit": limit,
                    },
                )

    def consume(
        self, provider: str, *, requests: int = 1, tokens: int = 0, credits: int = 0
    ) -> None:
        """Record consumption. Never raises on an over-spend: the call already happened."""
        now = self._clock.now()
        wanted = {"requests": requests, "tokens": tokens, "credits": credits}
        for metric, window, _field in LIMIT_FIELDS:
            amount = wanted[metric]
            if amount:
                self._store.add(provider, metric, window, amount, now=now)

    def mark_exhausted(self, provider: str, reason: str, *, window: str = "day") -> None:
        """Record that ``provider`` said its allowance is spent.

        This is the honest answer to an unmeasurable quota (TD-012): Gemini publishes no limit, so
        the only evidence that it is spent is the provider saying so. Recording it stops the rest
        of the run from re-discovering the same 429 once per call.
        """
        self._store.block(provider, window, reason, now=self._clock.now())

    def remaining(self, provider: str) -> QuotaSnapshot:
        """Return what is left of ``provider``'s allowance."""
        budget = self._budgets.provider(provider)
        now = self._clock.now()
        used: dict[str, int] = {}
        limits: dict[str, int | None] = {}
        for metric, window, field in LIMIT_FIELDS:
            limits[metric] = getattr(budget, field)
            used[metric] = self._store.used(provider, metric, window, now=now)
        block = self._store.blocked_reason(provider, now=now)
        return QuotaSnapshot(
            provider,
            used=used,
            limits=limits,
            blocked=block is not None,
            blocked_reason=None if block is None else block[1],
        )

    def snapshot(self) -> dict[str, QuotaSnapshot]:
        """Return a snapshot for every configured provider."""
        return {name: self.remaining(name) for name in sorted(self._budgets.providers)}

    def provider_budget(self, provider: str) -> ProviderBudget:
        """Return the configured budget for ``provider``."""
        return self._budgets.provider(provider)


class TaskBudget:
    """One research task's call, attempt, token and time allowance (ADR-007).

    Wraps the :class:`~ara.models.planning.Budgets` state model rather than duplicating it, so the
    numbers the graph checkpoints and the numbers the executor enforces are the same object.

    Args:
        budgets: The mutable allowance, normally built by :meth:`for_report`.
        clock: Injected time source, so deadline tests need no waiting.
        max_attempts_per_call: Ceiling on attempts inside one logical call, so a single flaky tool
            cannot drain the allowance the rest of the plan needs.
    """

    __slots__ = ("_attempts_this_call", "_clock", "_max_attempts_per_call", "budgets")

    def __init__(
        self,
        budgets: Budgets,
        *,
        clock: Clock | None = None,
        max_attempts_per_call: int = 6,
    ) -> None:
        self.budgets = budgets
        self._clock = clock or SystemClock()
        self._max_attempts_per_call = max_attempts_per_call
        self._attempts_this_call = 0

    @classmethod
    def for_report(
        cls,
        report_type: str,
        urgency: str,
        *,
        config: BudgetsConfig,
        clock: Clock | None = None,
        started_at: datetime | None = None,
    ) -> TaskBudget:
        """Build the budget for a run from configuration alone.

        The caps, the attempt multiplier, the token allowance and the SLA all come from
        ``config/budgets.yaml``; nothing is hardcoded, which is what lets a challenge run be
        re-budgeted without touching code.

        Raises:
            ara.errors.ConfigError: If the report type or the urgency level is not configured.
        """
        resolved_clock = clock or SystemClock()
        max_calls = config.logical_call_cap(report_type)
        sla = config.sla_seconds(urgency)
        start = started_at or resolved_clock.now()
        budgets = Budgets(
            max_logical_calls=max_calls,
            max_attempts=max(max_calls, int(max_calls * config.attempt_multiplier)),
            max_tokens=config.task_token_budget,
            deadline=start + timedelta(seconds=sla),
        )
        return cls(
            budgets,
            clock=resolved_clock,
            max_attempts_per_call=config.max_attempts_per_call,
        )

    # ------------------------------------------------------------------ accounting
    def begin_call(self) -> None:
        """Account for one logical tool call.

        Raises:
            ara.errors.BudgetExhaustedError: If the call budget or the deadline is spent. The
                caller degrades and discloses (ERR-004); it does not retry.
        """
        self.check_deadline()
        if self.budgets.calls_remaining == 0:
            raise BudgetExhaustedError(
                f"logical-call budget spent: {self.budgets.logical_calls_used} of "
                f"{self.budgets.max_logical_calls} used (ADR-007).",
                context={
                    "max_logical_calls": self.budgets.max_logical_calls,
                    "used": self.budgets.logical_calls_used,
                },
            )
        self.budgets.logical_calls_used += 1
        self._attempts_this_call = 0

    def begin_attempt(self) -> None:
        """Account for one physical attempt within the current logical call.

        Raises:
            ara.errors.BudgetExhaustedError: If the attempt allowance, the per-call attempt
                ceiling or the deadline is spent.
        """
        self.check_deadline()
        if self._attempts_this_call >= self._max_attempts_per_call:
            raise BudgetExhaustedError(
                f"this call has already made {self._attempts_this_call} attempts, the per-call "
                f"ceiling (ERR-001 allows {self._max_attempts_per_call}).",
                context={"max_attempts_per_call": self._max_attempts_per_call},
            )
        if self.budgets.attempts_used >= self.budgets.max_attempts:
            raise BudgetExhaustedError(
                f"attempt budget spent: {self.budgets.attempts_used} of "
                f"{self.budgets.max_attempts} used (ADR-007).",
                context={
                    "max_attempts": self.budgets.max_attempts,
                    "used": self.budgets.attempts_used,
                },
            )
        self.budgets.attempts_used += 1
        self._attempts_this_call += 1

    def can_attempt(self) -> bool:
        """Return True when :meth:`begin_attempt` would be allowed, without spending anything.

        The retry policy asks this before it waits, so a retry that the run could not afford is
        declined instead of slept for.
        """
        remaining = self.remaining_seconds()
        return (
            (remaining is None or remaining > 0)
            and self._attempts_this_call < self._max_attempts_per_call
            and self.budgets.attempts_used < self.budgets.max_attempts
        )

    def add_tokens(self, tokens: int) -> None:
        """Record LLM tokens spent by this task."""
        if tokens < 0:
            raise ValueError(f"token count must not be negative, got {tokens}")
        self.budgets.tokens_used += tokens

    def mark_degraded(self) -> None:
        """Flag that a budget or breaker forced degradation, which the report must disclose."""
        self.budgets.degraded = True

    # ------------------------------------------------------------------ time
    def remaining_seconds(self) -> float | None:
        """Return the seconds left before the deadline, or None when there is no deadline."""
        if self.budgets.deadline is None:
            return None
        return (self.budgets.deadline - self._clock.now()).total_seconds()

    def check_deadline(self) -> None:
        """Raise when the SLA deadline has passed.

        Raises:
            ara.errors.BudgetExhaustedError: If the deadline is reached or passed.
        """
        deadline = self.budgets.deadline
        remaining = self.remaining_seconds()
        if deadline is not None and remaining is not None and remaining <= 0:
            raise BudgetExhaustedError(
                f"task deadline passed {abs(remaining):.0f}s ago; the run degrades rather than "
                "overrunning its SLA (PRD §7).",
                context={"deadline": deadline.isoformat()},
            )

    def exhausted(self) -> bool:
        """Return True when any dimension of the budget is spent."""
        return self.budgets.exhausted(self._clock.now())

    @property
    def attempts_in_current_call(self) -> int:
        """Return how many attempts the current logical call has made."""
        return self._attempts_this_call
