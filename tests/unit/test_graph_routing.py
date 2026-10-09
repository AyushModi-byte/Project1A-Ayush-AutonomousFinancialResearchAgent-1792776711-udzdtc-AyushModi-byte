"""The conditional edges of the graph, as pure functions of a hand-built state (P25)."""

from __future__ import annotations

import pytest

from ara.models.enums import StepStatus
from ara.models.planning import Budgets
from graph.config import RoutingConfig
from graph.progress import (
    is_research_step,
    next_step,
    pending_steps,
    retryable_failures,
    steps_executed,
)
from graph.routing import (
    after_disambiguation,
    after_gap_check,
    after_plan_validation,
    after_step_selection,
    after_verification,
    budget_guard,
)
from graph.state import GraphState
from tests.unit.disambig_support import MARKETS, analysed, disambiguator
from tests.unit.plan_support import plan_of, step

ROUTING = RoutingConfig(max_replans=2, max_plan_repairs=1, max_corrections=2, recursion_limit=400)
REPORT = "report_generator"
PLAN = plan_of(
    step("s1", ("sec_filing_search", "web_search")),
    step("s2", ("financial_data_api", "web_search"), depends_on=("s1",)),
    step("report", (REPORT,)),
)
DONE, PENDING, FAILED = StepStatus.DONE, StepStatus.PENDING, StepStatus.FAILED


def budgets(**kw: int | bool) -> Budgets:
    base: dict[str, int | bool] = {"max_logical_calls": 5, "max_attempts": 10, "max_tokens": 100}
    base.update(kw)
    return Budgets(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------- disambiguation
async def test_a_pending_question_routes_to_clarify() -> None:
    req, analysis = await analysed(MARKETS)
    record = disambiguator().decide(req, analysis)
    assert record.needs_answer
    assert after_disambiguation({"decision": record}) == "clarify"


async def test_an_assumed_reading_routes_straight_to_memory_recall() -> None:
    req, analysis = await analysed("Describe Coca-Cola's business model.")
    record = disambiguator().decide(req, analysis)
    assert after_disambiguation({"decision": record}) == "memory_recall"


def test_no_decision_yet_does_not_ask() -> None:
    assert after_disambiguation({}) == "memory_recall"


# ---------------------------------------------------------------------------- plan validation
@pytest.mark.parametrize(
    ("valid", "repairs", "expected"),
    [
        (True, 0, "step_selector"),
        (True, 5, "step_selector"),
        (False, 0, "planner"),
        (False, 1, "planner"),  # the bound is inclusive: max_plan_repairs=1 allows one re-plan
        (False, 2, "synthesizer"),
    ],
)
def test_an_invalid_plan_is_replanned_up_to_the_bound_then_degrades(
    valid: bool, repairs: int, expected: str
) -> None:
    state: GraphState = {"plan_valid": valid, "plan_repairs": repairs}
    assert after_plan_validation(state, ROUTING) == expected


def test_a_degrade_reason_from_the_validator_wins_over_another_planning_attempt() -> None:
    state: GraphState = {
        "plan_valid": False,
        "plan_repairs": 0,
        "degrade_reason": "the revised plan failed validation",
    }
    assert after_plan_validation(state, ROUTING) == "synthesizer"


def test_a_valid_plan_runs_even_if_an_earlier_node_noted_a_limit() -> None:
    state: GraphState = {"plan_valid": True, "degrade_reason": "memory was slow"}
    assert after_plan_validation(state, ROUTING) == "step_selector"


def test_an_unvalidated_plan_is_not_executed() -> None:
    assert after_plan_validation({}, ROUTING) == "planner"


# ---------------------------------------------------------------------------- step selection
def test_a_selected_step_runs_and_none_left_goes_to_the_gap_checker() -> None:
    assert after_step_selection({"current_step": "s1"}) == "executor"
    assert after_step_selection({"current_step": ""}) == "gap_checker"
    assert after_step_selection({}) == "gap_checker"


# ---------------------------------------------------------------------------- budget guard
def test_the_budget_guard_reads_the_degrade_reason_first() -> None:
    assert budget_guard({"degrade_reason": "the deadline passed"}) == "the deadline passed"


def test_the_budget_guard_reads_the_degraded_flag_second() -> None:
    reason = budget_guard({"budgets": budgets(degraded=True)})
    assert reason is not None
    assert "degradation" in reason


def test_a_healthy_budget_does_not_degrade() -> None:
    assert budget_guard({"budgets": budgets()}) is None
    assert budget_guard({}) is None


# ---------------------------------------------------------------------------- gap check
def gap_state(**kw: object) -> GraphState:
    base: GraphState = {"plan": PLAN, "step_status": {"s1": DONE, "s2": PENDING, "report": PENDING}}
    base.update(kw)  # type: ignore[typeddict-item]
    return base


def test_pending_research_steps_continue_the_loop() -> None:
    assert after_gap_check(gap_state(), REPORT) == "step_selector"


def test_the_report_step_alone_pending_means_synthesis() -> None:
    state = gap_state(step_status={"s1": DONE, "s2": DONE, "report": PENDING})
    assert after_gap_check(state, REPORT) == "synthesizer"


def test_a_replan_reason_routes_to_the_planner() -> None:
    assert after_gap_check(gap_state(replan_reason="retry s2"), REPORT) == "planner"


def test_degradation_wins_over_a_replan_and_over_pending_steps() -> None:
    state = gap_state(replan_reason="retry s2", degrade_reason="budget")
    assert after_gap_check(state, REPORT) == "synthesizer"


def test_a_failed_step_is_not_pending() -> None:
    state = gap_state(step_status={"s1": DONE, "s2": FAILED, "report": PENDING})
    assert after_gap_check(state, REPORT) == "synthesizer"


# ---------------------------------------------------------------------------- verification
@pytest.mark.parametrize(
    ("status", "corrections", "expected"),
    [
        ("not_run", 0, "reporter"),
        ("passed", 0, "reporter"),
        ("failed", 0, "corrector"),
        ("failed", 1, "corrector"),
        ("failed", 2, "reporter"),  # bounded: max_corrections=2 attempts, then report with the loss
    ],
)
def test_failed_verification_is_corrected_up_to_the_bound(
    status: str, corrections: int, expected: str
) -> None:
    state: GraphState = {"verification_status": status, "corrections": corrections}
    assert after_verification(state, ROUTING) == expected


# ---------------------------------------------------------------------------- progress queries
def test_research_steps_exclude_the_report_step() -> None:
    assert [is_research_step(s, REPORT) for s in PLAN.steps] == [True, True, False]


def test_pending_steps_are_the_unrun_research_steps_in_plan_order() -> None:
    pending = pending_steps(PLAN, {"s1": DONE}, REPORT)
    assert [s.step_id for s in pending] == ["s2"]
    assert [s.step_id for s in pending_steps(PLAN, {}, REPORT)] == ["s1", "s2"]
    assert pending_steps(None, {}, REPORT) == ()


def test_an_in_progress_step_is_not_pending() -> None:
    assert [s.step_id for s in pending_steps(PLAN, {"s1": StepStatus.IN_PROGRESS}, REPORT)] == [
        "s2"
    ]


def test_next_step_is_the_first_pending_or_none() -> None:
    first = next_step(gap_state(step_status={}), REPORT)
    assert first is not None
    assert first.step_id == "s1"
    assert next_step(gap_state(step_status={"s1": DONE, "s2": DONE}), REPORT) is None


def test_steps_executed_ignores_skipped_steps() -> None:
    from agent.exec_models import StepRun

    runs = {
        "s1": StepRun(step_id="s1", status=DONE, iterations=1),
        "s2": StepRun(step_id="s2", status=StepStatus.SKIPPED, iterations=0),
    }
    assert steps_executed({"step_runs": runs}) == 1
    assert steps_executed({}) == 0


def test_only_a_failure_with_an_untried_tool_is_retryable() -> None:

    status = {"s1": FAILED, "s2": FAILED}
    assert retryable_failures(PLAN, status, ()) == ("s1", "s2")  # nothing was tried yet
    assert retryable_failures(PLAN, {"s1": DONE, "s2": PENDING}, ()) == ()
    assert retryable_failures(None, status, ()) == ()
