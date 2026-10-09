"""The minimal gap checker: each branch of the decision, as a function of its arguments (P25)."""

from __future__ import annotations

from agent.exec_models import StepRun
from ara.models.enums import CoverageState, ErrorClass, ReportSection, StepStatus, ToolStatus
from ara.models.evidence import ToolCallRecord, ToolResult
from ara.models.runtime import ErrorRecord
from graph.config import RoutingConfig
from graph.gap import GapDecision, check_gaps, gap_notes, stopped_early
from graph.progress import retryable_failures
from tests.unit.plan_support import NOW, plan_of, step

ROUTING = RoutingConfig(max_replans=2, max_plan_repairs=1, max_corrections=2, recursion_limit=400)
REPORT = "report_generator"
REQUIRED = ["executive_summary", "company_overview", "financial_analysis"]
COMPOSED = ["executive_summary"]
DONE, PENDING, FAILED = StepStatus.DONE, StepStatus.PENDING, StepStatus.FAILED
PLAN = plan_of(
    step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
    step(
        "s2", ("financial_data_api", "sec_filing_search"), target_sections=("financial_analysis",)
    ),
    step("report", (REPORT,)),
)


def run(step_id: str, status: StepStatus = DONE, **kw: object) -> StepRun:
    return StepRun(step_id=step_id, status=status, iterations=1, observations=1, **kw)  # type: ignore[arg-type]


def decide(status: dict[str, StepStatus], runs: list[StepRun], **kw: object) -> GapDecision:
    args: dict[str, object] = {
        "plan": PLAN,
        "required": REQUIRED,
        "composed": COMPOSED,
        "report_tool": REPORT,
        "status": {**status, "report": PENDING},
        "runs": runs,
        "calls": (),
        "last": runs[-1] if runs else None,
        "replans": 0,
        "routing": ROUTING,
        "budget_reason": None,
        "steps_left": 10,
    }
    args.update(kw)
    return check_gaps(**args)  # type: ignore[arg-type]


def error_call(step_id: str, tool: str) -> ToolCallRecord:
    return ToolCallRecord(
        call_id=f"call_{step_id}_{tool}",
        step_id=step_id,
        tool=tool,
        args_fingerprint="f" * 16,
        reason="test",
        result=ToolResult(tool=tool, status=ToolStatus.ERROR, error="boom"),
        started_at=NOW,
    )


# ---------------------------------------------------------------------------- continue
def test_a_healthy_run_with_work_left_asks_for_nothing() -> None:
    d = decide({"s1": DONE, "s2": PENDING}, [run("s1")])
    assert (d.replan_reason, d.degrade_reason, d.notes) == (None, None, ())
    assert d.coverage["company_overview"] is CoverageState.COMPLETE
    assert d.coverage["financial_analysis"] is CoverageState.MISSING


def test_a_finished_covered_run_synthesizes_without_notes() -> None:
    d = decide({"s1": DONE, "s2": DONE}, [run("s1"), run("s2")])
    assert d.report.can_synthesize
    assert (d.replan_reason, d.degrade_reason, d.notes) == (None, None, ())
    assert set(d.coverage.values()) == {CoverageState.COMPLETE}


# ---------------------------------------------------------------------------- degrade
def test_a_spent_budget_degrades_and_says_so_even_with_no_uncovered_section() -> None:
    d = decide({"s1": DONE, "s2": DONE}, [run("s1"), run("s2")], budget_reason="calls spent")
    assert d.degrade_reason == "calls spent"
    assert [n.cause for n in d.notes] == ["calls spent"]
    assert d.notes[0].section is ReportSection.DATA_LIMITATIONS


def test_a_spent_budget_also_discloses_every_section_left_uncovered() -> None:
    d = decide({"s1": DONE, "s2": PENDING}, [run("s1")], budget_reason="calls spent")
    sections = {n.section for n in d.notes}
    assert ReportSection.FINANCIAL_ANALYSIS in sections
    assert ReportSection.DATA_LIMITATIONS in sections
    assert d.coverage["financial_analysis"] is CoverageState.DISCLOSED_GAP


def test_the_step_limit_degrades_only_while_steps_remain() -> None:
    limited = decide({"s1": DONE, "s2": PENDING}, [run("s1")], steps_left=0)
    assert limited.degrade_reason == "the step limit for this run was reached"
    finished = decide({"s1": DONE, "s2": DONE}, [run("s1"), run("s2")], steps_left=0)
    assert finished.degrade_reason is None


def test_an_earlier_degrade_reason_is_kept_and_not_announced_twice() -> None:
    d = decide(
        {"s1": DONE, "s2": DONE},
        [run("s1"), run("s2")],
        budget_reason="a later reason",
        already_degraded="the first reason",
    )
    assert d.degrade_reason == "the first reason"
    assert d.notes == ()  # the node that set it already disclosed it


# ---------------------------------------------------------------------------- replan
def test_an_executor_replan_request_is_passed_on() -> None:
    last = run("s2", FAILED, replan_requested=True, replan_reason="two repeats")
    d = decide({"s1": DONE, "s2": FAILED}, [run("s1"), last])
    assert d.replan_reason == "two repeats"
    assert d.degrade_reason is None
    assert d.notes == ()  # a replan is under way; nothing is disclosed yet


def test_the_replan_bound_turns_a_request_into_a_disclosed_degradation() -> None:
    last = run("s2", FAILED, replan_requested=True, replan_reason="two repeats")
    d = decide({"s1": DONE, "s2": FAILED}, [run("s1"), last], replans=2)
    assert d.replan_reason is None
    assert d.degrade_reason == "replan bound reached (2): two repeats"
    assert any(d.degrade_reason in n.cause for n in d.notes)


def test_a_coverage_gap_with_an_untried_tool_asks_for_a_replan() -> None:
    d = decide(
        {"s1": DONE, "s2": FAILED},
        [run("s1"), StepRun(step_id="s2", status=FAILED, iterations=1)],
        calls=(error_call("s2", "financial_data_api"),),
    )
    assert d.replan_reason is not None
    assert "financial_analysis" in d.replan_reason
    assert "s2" in d.replan_reason


def test_a_coverage_gap_nothing_can_fix_is_disclosed_not_replanned() -> None:
    failed = StepRun(step_id="s2", status=FAILED, iterations=1)
    d = decide(
        {"s1": DONE, "s2": FAILED},
        [run("s1"), failed],
        calls=(error_call("s2", "financial_data_api"), error_call("s2", "sec_filing_search")),
    )
    assert d.replan_reason is None
    assert d.degrade_reason is None
    assert [n.section for n in d.notes] == [ReportSection.FINANCIAL_ANALYSIS]
    assert d.coverage["financial_analysis"] is CoverageState.DISCLOSED_GAP


def test_a_failed_step_is_disclosed_with_its_recorded_reason() -> None:
    err = ErrorRecord(
        error_id="err_1",
        error_class=ErrorClass.PERMANENT,
        exception_type="ToolAuthError",
        message="the key was rejected",
        component="executor",
        occurred_at=NOW,
        disclosed=True,
    )
    failed = StepRun(step_id="s2", status=FAILED, iterations=1, error=err)
    d = decide(
        {"s1": DONE, "s2": FAILED},
        [run("s1"), failed],
        calls=(error_call("s2", "financial_data_api"), error_call("s2", "sec_filing_search")),
    )
    assert d.report.can_synthesize  # the gap is disclosed, so synthesis may proceed
    [note] = d.notes
    assert note.section is ReportSection.FINANCIAL_ANALYSIS
    assert "the key was rejected" in note.cause


# ---------------------------------------------------------------------------- helpers
def test_retryable_failures_need_an_untried_candidate() -> None:
    status = {"s1": FAILED, "s2": FAILED}
    both = (error_call("s2", "financial_data_api"), error_call("s2", "sec_filing_search"))
    assert retryable_failures(PLAN, status, both) == ("s1",)
    assert retryable_failures(PLAN, status, both[:1]) == ("s1", "s2")


def test_gap_notes_cover_each_section_once_and_state_the_cause() -> None:
    notes = gap_notes(["company_overview", "risk_assessment"], "ran out of budget")
    assert [n.section for n in notes] == [
        ReportSection.COMPANY_OVERVIEW,
        ReportSection.RISK_ASSESSMENT,
    ]
    assert all(n.cause == "ran out of budget" and n.tried for n in notes)
    assert stopped_early("because").cause == "because"


def test_a_coverage_gap_is_not_replanned_while_steps_are_still_pending() -> None:
    d = decide(
        {"s1": FAILED, "s2": PENDING},
        [StepRun(step_id="s1", status=FAILED, iterations=1)],
        calls=(error_call("s1", "company_profile"),),  # s1 has an untried tool, but s2 still runs
    )
    assert d.replan_reason is None
    assert d.notes == ()


def test_the_cause_of_a_gap_is_the_degrade_reason_or_the_sections_recorded_note() -> None:
    spent = decide({"s1": DONE, "s2": PENDING}, [run("s1")], budget_reason="calls spent")
    gap = next(n for n in spent.notes if n.section is ReportSection.FINANCIAL_ANALYSIS)
    assert gap.cause == "calls spent"
    orphan_plan = plan_of(
        step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
        step("report", (REPORT,)),
    )
    quiet = decide(
        {"s1": DONE}, [run("s1")], plan=orphan_plan
    )  # nothing targets financial_analysis
    [note] = quiet.notes
    assert note.cause == "no step targets this section and no gap is declared"


def test_a_call_with_no_step_is_not_a_retryable_failure() -> None:
    stray = error_call("s1", "company_profile").model_copy(update={"step_id": None})
    assert retryable_failures(PLAN, {"s1": FAILED}, (stray,)) == ("s1",)
    assert retryable_failures(PLAN, {"s1": FAILED}, ()) == ("s1",)
