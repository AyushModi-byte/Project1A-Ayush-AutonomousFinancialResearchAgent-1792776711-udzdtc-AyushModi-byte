"""Loop-guard unit tests (P24; PRD §56, §57, ADR-007): no model, no tools, just the rules."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agent.guards import (
    BudgetGuard,
    CallGuard,
    CoverageChecklist,
    CoverageReport,
    FinishGuard,
    SectionState,
    call_fingerprint,
)
from ara.budget import TaskBudget
from ara.models.enums import StepStatus
from ara.models.planning import Budgets, PlanGap, ResearchPlan
from tests.unit.plan_support import plan_of, step
from tests.unit.query_support import FixedClock


# ---------------------------------------------------------------------------- CallGuard
def test_a_new_call_is_not_a_duplicate_and_a_repeat_is() -> None:
    guard = CallGuard()
    assert not guard.check("web_search", {"q": "a"}).duplicate
    guard.record("web_search", {"q": "a"}, "call_1", "observed")
    verdict = guard.check("web_search", {"q": "a"})
    assert verdict.duplicate
    assert verdict.cached == "observed"
    assert verdict.first_call_id == "call_1"


def test_the_fingerprint_ignores_argument_order_and_distinguishes_tool_and_values() -> None:
    assert call_fingerprint("t", {"a": 1, "b": 2}) == call_fingerprint("t", {"b": 2, "a": 1})
    assert call_fingerprint("t", {"a": 1}) != call_fingerprint("u", {"a": 1})
    assert call_fingerprint("t", {"a": 1}) != call_fingerprint("t", {"a": 2})
    assert call_fingerprint("t", {"a": [1, 2]}) != call_fingerprint("t", {"a": [2, 1]})


def test_checking_does_not_register_only_recording_does() -> None:
    guard = CallGuard()
    guard.check("t", {"a": 1})
    assert len(guard) == 0
    guard.record("t", {"a": 1}, "c", "o")
    assert len(guard) == 1
    guard.record("t", {"a": 1}, "c2", "other")  # a second record of the same call keeps the first
    assert guard.check("t", {"a": 1}).cached == "o"


def test_the_replan_threshold_is_the_second_blocked_repeat() -> None:
    guard = CallGuard(replan_after=2)
    guard.record("t", {"a": 1}, "c", "o")
    first = guard.check("t", {"a": 1})
    second = guard.check("t", {"a": 1})
    assert (first.blocked_total, first.replan) == (1, False)
    assert (second.blocked_total, second.replan) == (2, True)
    assert guard.blocked == 2


def test_blocked_repeats_are_counted_across_different_calls() -> None:
    guard = CallGuard(replan_after=2)
    guard.record("t", {"a": 1}, "c1", "o")
    guard.record("t", {"a": 2}, "c2", "o")
    assert not guard.check("t", {"a": 1}).replan
    assert guard.check("t", {"a": 2}).replan  # a second blocked repeat anywhere in the session


def test_reset_clears_the_blocked_count_but_not_the_memory_of_calls() -> None:
    guard = CallGuard(replan_after=2)
    guard.record("t", {"a": 1}, "c", "o")
    guard.check("t", {"a": 1})
    guard.reset_blocked()
    assert guard.blocked == 0
    assert len(guard) == 1
    assert guard.check("t", {"a": 1}).duplicate


def test_a_replan_threshold_below_one_is_refused() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        CallGuard(replan_after=0)


def test_a_call_that_failed_is_remembered_too() -> None:
    guard = CallGuard()
    guard.record("t", {"a": 1}, "c", "error: 503")
    assert guard.check("t", {"a": 1}).cached == "error: 503"


# ---------------------------------------------------------------------------- FinishGuard
def test_finishing_with_an_observation_is_always_allowed() -> None:
    assert FinishGuard(1).allow(1) == (True, False)
    assert FinishGuard(0).allow(5) == (True, False)


def test_finishing_without_an_observation_is_turned_back_then_given_up_on() -> None:
    guard = FinishGuard(max_rejections=1)
    assert guard.allow(0) == (False, False)
    assert guard.allow(0) == (False, True)
    assert guard.rejected == 2


def test_with_no_rejections_allowed_the_first_empty_finish_gives_up() -> None:
    assert FinishGuard(0).allow(0) == (False, True)


# ---------------------------------------------------------------------------- BudgetGuard
def budget(
    *,
    max_logical_calls: int = 5,
    max_attempts: int = 10,
    max_tokens: int = 1000,
    max_steps: int = 30,
) -> TaskBudget:
    state = Budgets(
        max_logical_calls=max_logical_calls,
        max_attempts=max_attempts,
        max_tokens=max_tokens,
        max_steps=max_steps,
    )
    return TaskBudget(state, clock=FixedClock())


def test_no_budget_never_stops_anything() -> None:
    guard = BudgetGuard(None)
    assert guard.check() is None
    assert guard.steps_left(99) is None


def test_a_fresh_budget_has_no_reason_to_stop() -> None:
    assert BudgetGuard(budget(), FixedClock()).check() is None


def test_each_exhausted_dimension_is_named() -> None:
    calls = budget(max_logical_calls=1, max_attempts=1)
    calls.begin_call()
    assert "logical-call budget is spent (1 of 1)" in (
        BudgetGuard(calls, FixedClock()).check() or ""
    )
    attempts = budget(max_logical_calls=1, max_attempts=1)
    attempts.budgets.attempts_used = 1
    attempts.budgets.logical_calls_used = 0
    assert "attempt budget is spent" in (BudgetGuard(attempts, FixedClock()).check() or "")
    tokens = budget(max_tokens=10)
    tokens.add_tokens(10)
    assert "token allowance is spent" in (BudgetGuard(tokens, FixedClock()).check() or "")


def test_the_deadline_is_inclusive() -> None:
    now = FixedClock().now()
    past = budget()
    past.budgets.deadline = now
    assert "deadline" in (BudgetGuard(past, FixedClock()).check() or "")
    future = budget()
    future.budgets.deadline = now + timedelta(seconds=1)
    assert BudgetGuard(future, FixedClock()).check() is None


def test_steps_left_counts_down_to_zero_and_not_below() -> None:
    guard = BudgetGuard(budget(max_steps=3), FixedClock())
    assert [guard.steps_left(n) for n in (0, 2, 3, 9)] == [3, 1, 0, 0]


# ---------------------------------------------------------------------------- CoverageChecklist
REQUIRED = ["executive_summary", "company_overview", "financial_analysis"]


def checklist(
    plan: ResearchPlan | None = None, *, report_tool: str = "report_generator"
) -> tuple[CoverageChecklist, ResearchPlan]:
    plan = plan or plan_of(
        step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
        step(
            "s2",
            ("financial_data_api", "sec_filing_search"),
            target_sections=("financial_analysis",),
        ),
        step("report", ("report_generator",)),
    )
    return CoverageChecklist(plan, REQUIRED, ["executive_summary"], report_tool=report_tool), plan


def states(report: CoverageReport) -> dict[str, SectionState]:
    return {s.section: s.state for s in report.sections}


def test_composed_sections_and_the_report_step_are_not_on_the_checklist() -> None:
    cl, _ = checklist()
    report = cl.report({}, evidenced={}, disclosed={})
    assert set(states(report)) == {"company_overview", "financial_analysis"}
    assert {c.step_id for c in report.criteria} == {"s1", "s2"}


def test_nothing_run_yet_blocks_synthesis() -> None:
    cl, _ = checklist()
    report = cl.report({}, evidenced={}, disclosed={})
    assert not report.can_synthesize
    assert set(report.blocking) == {
        "company_overview",
        "financial_analysis",
    }
    assert all(c.evidenced is None for c in report.criteria)


def test_a_done_step_with_evidence_satisfies_its_section() -> None:
    cl, _ = checklist()
    status = {"s1": StepStatus.DONE, "s2": StepStatus.SATISFIED_BY_MEMORY}
    report = cl.report(status, evidenced={"s1": True, "s2": True}, disclosed={})
    assert set(states(report).values()) == {SectionState.SATISFIED}
    assert report.can_synthesize


def test_a_done_step_without_evidence_does_not_satisfy_anything() -> None:
    cl, _ = checklist()
    report = cl.report({"s1": StepStatus.DONE}, evidenced={"s1": False}, disclosed={})
    assert states(report)["company_overview"] is SectionState.PENDING
    assert next(c for c in report.criteria if c.step_id == "s1").evidenced is False


def test_a_failed_step_closes_its_section_only_if_the_failure_is_disclosed() -> None:
    cl, _ = checklist()
    failed = {"s1": StepStatus.FAILED, "s2": StepStatus.DONE}
    undisclosed = cl.report(failed, evidenced={"s2": True}, disclosed={})
    assert states(undisclosed)["company_overview"] is SectionState.PENDING
    disclosed = cl.report(failed, evidenced={"s2": True}, disclosed={"s1": "the source was down"})
    section = next(s for s in disclosed.sections if s.section == "company_overview")
    assert section.state is SectionState.GAP_DISCLOSED
    assert "the source was down" in (section.note or "")
    assert disclosed.can_synthesize


def test_a_skipped_step_with_a_reason_is_a_disclosed_gap() -> None:
    cl, _ = checklist()
    report = cl.report(
        {"s1": StepStatus.DONE, "s2": StepStatus.SKIPPED},
        evidenced={"s1": True},
        disclosed={"s2": "dependency s1 did not complete"},
    )
    assert states(report)["financial_analysis"] is SectionState.GAP_DISCLOSED


def test_a_gap_declared_in_the_plan_closes_the_section_before_anything_runs() -> None:
    plan = plan_of(
        step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
        step("report", ("report_generator",)),
        gaps=(PlanGap(section="financial_analysis", reason="no structured source"),),
    )
    cl, _ = checklist(plan)
    report = cl.report({}, evidenced={}, disclosed={})
    assert states(report)["financial_analysis"] is SectionState.GAP_DISCLOSED
    assert states(report)["company_overview"] is SectionState.PENDING


def test_a_required_section_no_step_targets_is_pending_and_says_why() -> None:
    plan = plan_of(
        step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
        step("report", ("report_generator",)),
    )
    cl, _ = checklist(plan)
    report = cl.report({"s1": StepStatus.DONE}, evidenced={"s1": True}, disclosed={})
    section = next(s for s in report.sections if s.section == "financial_analysis")
    assert section.state is SectionState.PENDING
    assert "no step targets" in (section.note or "")


def test_one_satisfied_step_is_enough_when_several_target_a_section() -> None:
    plan = plan_of(
        step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
        step("s2", ("web_search", "news_sentiment"), target_sections=("company_overview",)),
        step("report", ("report_generator",)),
    )
    cl = CoverageChecklist(plan, ["company_overview"])
    report = cl.report(
        {"s1": StepStatus.FAILED, "s2": StepStatus.DONE},
        evidenced={"s2": True},
        disclosed={"s1": "down"},
    )
    assert report.sections[0].state is SectionState.SATISFIED
    assert report.sections[0].steps == ("s2",)


def test_the_report_tool_name_is_configurable() -> None:
    plan = plan_of(
        step("s1", ("web_search", "news_sentiment"), target_sections=("company_overview",)),
        step("writer", ("my_reporter",)),
    )
    cl = CoverageChecklist(plan, ["company_overview"], report_tool="my_reporter")
    assert {c.step_id for c in cl.report({}, evidenced={}, disclosed={}).criteria} == {"s1"}
    assert datetime(2026, 1, 1, tzinfo=UTC).year == 2026


def test_a_replan_threshold_of_one_blocks_the_first_repeat() -> None:
    guard = CallGuard(replan_after=1)
    guard.record("t", {"a": 1}, "c", "o")
    assert guard.check("t", {"a": 1}).replan
