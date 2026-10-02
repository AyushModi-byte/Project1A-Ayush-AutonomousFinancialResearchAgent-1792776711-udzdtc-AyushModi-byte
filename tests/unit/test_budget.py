"""Tests for the budget governor (:mod:`ara.budget`).

Three allowances are enforced and they are deliberately distinct, so the tests keep them distinct
too: a provider quota that resets on the provider's calendar, a per-task call/attempt budget
(ADR-007), and a wall-clock deadline from the urgency SLA. The invariant running through all of them
is the one in CLAUDE.md §0.3: an unpublished limit is *unmeasurable*, never unlimited.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from ara.budget import BudgetGovernor, TaskBudget
from ara.config import BudgetsConfig, ProviderBudget
from ara.errors import BudgetExhaustedError, ConfigError, QuotaExhaustedError
from ara.models.planning import Budgets
from ara.quota import MEMORY_DB, QuotaStore
from tests.fixtures.tools import FakeClock

START = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)


def config() -> BudgetsConfig:
    """A budgets config covering every limit shape the governor must handle."""
    return BudgetsConfig(
        verified_on="2026-10-01",
        providers={
            "fmp": ProviderBudget(requests_per_day=250, evidence="API_VIABILITY §3"),
            "tavily": ProviderBudget(credits_per_month=1000, evidence="API_VIABILITY §5"),
            "groq": ProviderBudget(tokens_per_day=200_000, evidence="API_VIABILITY §4"),
            "gemini": ProviderBudget(evidence="publishes no free-tier RPD (TD-012)"),
            "gdelt": ProviderBudget(enabled=False, evidence="documented but unusable"),
        },
        logical_call_caps={"company_profile": 4, "deep_dive": 20},
        urgency_sla_seconds={"standard": 14400, "urgent": 3600, "critical": 1800},
        attempt_multiplier=2.0,
        task_token_budget=25_000,
        max_attempts_per_call=3,
    )


@pytest.fixture
def clock() -> FakeClock:
    """A hand-advanced clock."""
    return FakeClock(START)


@pytest.fixture
def store(clock: FakeClock) -> Iterator[QuotaStore]:
    """An in-memory quota store, closed on teardown."""
    instance = QuotaStore(MEMORY_DB, clock=clock)
    yield instance
    with contextlib.suppress(sqlite3.Error):
        instance.close()


@pytest.fixture
def governor(store: QuotaStore, clock: FakeClock) -> BudgetGovernor:
    """A governor over the in-memory store."""
    return BudgetGovernor(budgets=config(), store=store, clock=clock)


# --------------------------------------------------------------------------- quota checks
def test_a_call_inside_the_allowance_is_permitted(governor: BudgetGovernor) -> None:
    """The ordinary path spends no time and raises nothing."""
    governor.check("fmp", requests=1)


def test_a_call_that_would_exceed_the_daily_allowance_is_refused(
    governor: BudgetGovernor,
) -> None:
    """Refused *before* the call, so the provider's own limit is never actually hit."""
    governor.consume("fmp", requests=250)
    with pytest.raises(QuotaExhaustedError, match="allowance for this day is spent"):
        governor.check("fmp", requests=1)


def test_the_last_call_inside_the_allowance_is_permitted(governor: BudgetGovernor) -> None:
    """Off-by-one here would waste a call a day, or spend one too many."""
    governor.consume("fmp", requests=249)
    governor.check("fmp", requests=1)


def test_a_multi_unit_call_is_checked_against_its_whole_cost(governor: BudgetGovernor) -> None:
    """A call costing five must not slip through on a remaining allowance of one."""
    governor.consume("fmp", requests=248)
    with pytest.raises(QuotaExhaustedError):
        governor.check("fmp", requests=5)


def test_credits_are_metered_on_the_monthly_window(governor: BudgetGovernor) -> None:
    """Tavily bills a monthly credit pool, not daily requests (ERROR_LOG R8)."""
    governor.consume("tavily", requests=0, credits=1000)
    with pytest.raises(QuotaExhaustedError, match="credits allowance for this month"):
        governor.check("tavily", requests=0, credits=1)


def test_requests_do_not_deplete_the_credit_pool(governor: BudgetGovernor) -> None:
    """Counting requests alone would let a run exhaust the credit allowance unnoticed."""
    governor.consume("tavily", requests=5000)
    governor.check("tavily", requests=0, credits=1)


def test_tokens_are_metered_on_the_daily_window(governor: BudgetGovernor) -> None:
    """Groq publishes a daily token ceiling."""
    governor.consume("groq", requests=0, tokens=200_000)
    with pytest.raises(QuotaExhaustedError, match="tokens allowance for this day"):
        governor.check("groq", requests=0, tokens=1)


def test_a_zero_cost_metric_is_not_checked(governor: BudgetGovernor) -> None:
    """A tool that spends no credits must not be refused by an exhausted credit pool."""
    governor.consume("tavily", requests=0, credits=1000)
    governor.check("tavily", requests=1, credits=0)


def test_an_unpublished_limit_cannot_refuse_a_call(governor: BudgetGovernor) -> None:
    """Gemini publishes no RPD (TD-012): the governor cannot pre-check it and must not pretend."""
    governor.consume("gemini", requests=10_000)
    governor.check("gemini", requests=1)


def test_a_disabled_provider_is_a_config_error_not_a_quota_error(
    governor: BudgetGovernor,
) -> None:
    """Different cause, different fix: a disabled provider is configuration, not an allowance."""
    with pytest.raises(ConfigError, match=r"is disabled in config/budgets\.yaml"):
        governor.check("gdelt")


def test_an_unknown_provider_is_a_config_error(governor: BudgetGovernor) -> None:
    """A tool pointed at a provider with no budget entry would otherwise be unmetered."""
    with pytest.raises(ConfigError):
        governor.check("nonesuch")


# --------------------------------------------------------------------------- blocks
def test_a_blocked_provider_is_refused_whatever_the_counters_say(
    governor: BudgetGovernor,
) -> None:
    """The honest answer to an unmeasurable quota: record the 429 and stop asking."""
    governor.mark_exhausted("gemini", "429: free-tier quota exceeded")
    with pytest.raises(QuotaExhaustedError, match="reported its allowance exhausted"):
        governor.check("gemini")


def test_a_block_lifts_when_its_window_rolls_over(
    governor: BudgetGovernor, clock: FakeClock
) -> None:
    """A spent allowance comes back, so a block must not strand the provider forever."""
    governor.mark_exhausted("gemini", "quota exceeded")
    clock.advance(12 * 3600)
    governor.check("gemini")


def test_a_monthly_block_outlives_a_day(governor: BudgetGovernor, clock: FakeClock) -> None:
    """A monthly pool exhausted on the 2nd is still exhausted on the 3rd."""
    governor.mark_exhausted("tavily", "credits spent", window="month")
    clock.advance(24 * 3600)
    with pytest.raises(QuotaExhaustedError):
        governor.check("tavily")


# --------------------------------------------------------------------------- consumption
def test_consume_never_raises_even_past_the_limit(governor: BudgetGovernor) -> None:
    """The call already happened; refusing to record it would hide the over-spend."""
    governor.consume("fmp", requests=500)
    assert governor.remaining("fmp").used["requests"] == 500


def test_consumption_resets_with_the_provider_window(
    governor: BudgetGovernor, clock: FakeClock
) -> None:
    """A daily allowance that never reset would stop the project after one day."""
    governor.consume("fmp", requests=250)
    clock.advance(12 * 3600)
    governor.check("fmp", requests=1)


# --------------------------------------------------------------------------- snapshots
def test_a_snapshot_reports_remaining_for_a_measurable_provider(
    governor: BudgetGovernor,
) -> None:
    """What the report's disclosure section shows."""
    governor.consume("fmp", requests=50)
    snapshot = governor.remaining("fmp")
    assert snapshot.remaining["requests"] == 200
    assert snapshot.measurable is True
    assert snapshot.blocked is False


def test_a_snapshot_reports_none_for_an_unmeasurable_limit(governor: BudgetGovernor) -> None:
    """Returning a number here would be an invented figure in a disclosure section."""
    snapshot = governor.remaining("gemini")
    assert snapshot.remaining["requests"] is None
    assert snapshot.measurable is False


def test_a_snapshot_surfaces_a_block_and_its_reason(governor: BudgetGovernor) -> None:
    """The report must be able to say *why* a provider stopped being used."""
    governor.mark_exhausted("gemini", "429 quota")
    snapshot = governor.remaining("gemini")
    assert snapshot.blocked is True
    assert snapshot.blocked_reason == "429 quota"


def test_the_full_snapshot_covers_every_configured_provider(governor: BudgetGovernor) -> None:
    """Including the disabled one: "we did not use it" is itself a disclosure."""
    assert set(governor.snapshot()) == {"fmp", "tavily", "groq", "gemini", "gdelt"}


def test_the_provider_budget_is_readable(governor: BudgetGovernor) -> None:
    """The executor reads the configured cost shape from here."""
    assert governor.provider_budget("fmp").requests_per_day == 250


def test_the_store_is_exposed_for_disclosure(governor: BudgetGovernor, store: QuotaStore) -> None:
    """The report reads persisted usage through the governor rather than reopening the database."""
    assert governor.store is store


# --------------------------------------------------------------------------- task budget
def budget(
    clock: FakeClock, *, report_type: str = "company_profile", urgency: str = "urgent"
) -> TaskBudget:
    """Build a task budget from configuration alone."""
    return TaskBudget.for_report(
        report_type, urgency, config=config(), clock=clock, started_at=clock.now()
    )


def test_a_task_budget_is_derived_entirely_from_configuration(clock: FakeClock) -> None:
    """Nothing is hardcoded, so a challenge run can be re-budgeted without touching code."""
    task = budget(clock)
    assert task.budgets.max_logical_calls == 4
    assert task.budgets.max_attempts == 8  # attempt_multiplier 2.0
    assert task.budgets.max_tokens == 25_000
    assert task.budgets.deadline == START + timedelta(seconds=3600)


def test_each_urgency_level_sets_its_own_deadline(clock: FakeClock) -> None:
    """4 h / 1 h / 30 min, monotonic as ledger row B-16 found them."""
    deadlines = {
        urgency: budget(clock, urgency=urgency).budgets.deadline
        for urgency in ("standard", "urgent", "critical")
    }
    assert deadlines["standard"] == START + timedelta(hours=4)
    assert deadlines["urgent"] == START + timedelta(hours=1)
    assert deadlines["critical"] == START + timedelta(minutes=30)


def test_an_unconfigured_report_type_is_refused(clock: FakeClock) -> None:
    """Defaulting would let a new report type run with an unintended allowance."""
    with pytest.raises(ConfigError, match="No logical-call cap configured"):
        budget(clock, report_type="nonesuch")


def test_an_unconfigured_urgency_is_refused(clock: FakeClock) -> None:
    """Same reasoning for the SLA."""
    with pytest.raises(ConfigError, match="No SLA configured"):
        budget(clock, urgency="whenever")


def test_logical_calls_are_counted_and_capped(clock: FakeClock) -> None:
    """The cap is what stops a plan expanding until the free tier is gone."""
    task = budget(clock)
    for _ in range(4):
        task.begin_call()
    with pytest.raises(BudgetExhaustedError, match="logical-call budget spent"):
        task.begin_call()


def test_attempts_are_budgeted_separately_from_calls(clock: FakeClock) -> None:
    """ADR-007: a flaky API must not consume the research budget through retries."""
    task = budget(clock)
    task.begin_call()
    task.begin_attempt()
    assert task.budgets.logical_calls_used == 1
    assert task.budgets.attempts_used == 1


def test_one_call_cannot_spend_the_whole_attempt_allowance(clock: FakeClock) -> None:
    """Without the per-call ceiling, one tool in a retry loop starves the rest of the plan."""
    task = budget(clock)
    task.begin_call()
    for _ in range(3):
        task.begin_attempt()
    with pytest.raises(BudgetExhaustedError, match="per-call ceiling"):
        task.begin_attempt()


def test_the_per_call_attempt_counter_resets_on_the_next_call(clock: FakeClock) -> None:
    """The ceiling is per call, not per task; the task-wide cap is a separate limit."""
    task = budget(clock)
    task.begin_call()
    for _ in range(3):
        task.begin_attempt()
    task.begin_call()
    assert task.attempts_in_current_call == 0
    task.begin_attempt()


def test_the_task_wide_attempt_budget_is_enforced(clock: FakeClock) -> None:
    """Eight attempts across four calls of three is reachable, so the task cap must bite."""
    task = budget(clock)
    for _ in range(3):
        task.begin_call()
        for _ in range(3):
            if task.budgets.attempts_used < task.budgets.max_attempts:
                task.begin_attempt()
    assert task.budgets.attempts_used == 8
    task.begin_call()
    with pytest.raises(BudgetExhaustedError, match="attempt budget spent"):
        task.begin_attempt()


# --------------------------------------------------------------------------- deadlines
def test_a_call_after_the_deadline_is_refused(clock: FakeClock) -> None:
    """An urgent run degrades on time rather than overrunning its SLA quietly (PRD §7)."""
    task = budget(clock)
    clock.advance(3601)
    with pytest.raises(BudgetExhaustedError, match="task deadline passed"):
        task.begin_call()


def test_a_call_just_inside_the_deadline_is_permitted(clock: FakeClock) -> None:
    """The boundary is "remaining > 0"."""
    task = budget(clock)
    clock.advance(3599)
    task.begin_call()


def test_remaining_seconds_counts_down(clock: FakeClock) -> None:
    """The limiter reads this to decide whether a pacing wait still fits."""
    task = budget(clock)
    clock.advance(600)
    assert task.remaining_seconds() == pytest.approx(3000.0)


def test_a_budget_with_no_deadline_has_no_remaining_time(clock: FakeClock) -> None:
    """None means "no deadline", which must not be read as "no time left"."""
    task = TaskBudget(Budgets(max_logical_calls=2, max_attempts=4, max_tokens=1000), clock=clock)
    assert task.remaining_seconds() is None
    task.check_deadline()


# --------------------------------------------------------------------------- tokens & state
def test_tokens_are_recorded(clock: FakeClock) -> None:
    """Token accounting per node feeds the cost-control strategy (PRD §83)."""
    task = budget(clock)
    task.add_tokens(1200)
    task.add_tokens(300)
    assert task.budgets.tokens_used == 1500


def test_a_negative_token_count_is_rejected(clock: FakeClock) -> None:
    """A negative count would silently refund an allowance that was really spent."""
    task = budget(clock)
    with pytest.raises(ValueError, match="must not be negative"):
        task.add_tokens(-1)


def test_degradation_is_flagged_for_the_report(clock: FakeClock) -> None:
    """ERR-004 requires the report to disclose that a budget forced degradation."""
    task = budget(clock)
    assert task.budgets.degraded is False
    task.mark_degraded()
    assert task.budgets.degraded is True


def test_exhausted_reports_true_once_a_dimension_is_spent(clock: FakeClock) -> None:
    """One predicate the executor can ask before planning another step."""
    task = budget(clock)
    assert task.exhausted() is False
    for _ in range(4):
        task.begin_call()
    assert task.exhausted() is True
