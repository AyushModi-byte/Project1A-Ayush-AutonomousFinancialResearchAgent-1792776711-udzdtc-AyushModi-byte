"""The graceful-degradation protocol: which sections are incomplete, why, and what to do (P36)."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent.degradation import (
    GENERIC_GAP_TRIED,
    WEAK_SECTION_TRIED,
    DegradationReport,
    build_degradation,
    load_degradation_config,
)
from agent.degradation_config import GapType
from ara.errors import ConfigError
from ara.models.enums import (
    AttemptOutcome,
    BreakerState,
    CoverageState,
    ReportSection,
    StepStatus,
    ToolStatus,
)
from ara.models.evidence import AttemptRecord, ToolCallRecord, ToolResult
from ara.models.report import DegradationNote
from tests.unit.gap_support import record
from tests.unit.plan_support import plan_of, step

CFG = load_degradation_config()
NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)
FA = "financial_analysis"
CO = "company_overview"

PLAN = plan_of(
    step("s1", ("company_profile",), target_sections=(CO,)),
    step("s2", ("financial_data_api", "sec_filing_search"), target_sections=(FA,)),
    step("s3", ("web_search",), target_sections=("outlook_scenarios",)),
)
DONE = {"s1": StepStatus.DONE, "s2": StepStatus.FAILED, "s3": StepStatus.DONE}


def failed(tool: str, kind: str, step_id: str = "s2", call_id: str = "c1") -> ToolCallRecord:
    outcome = {
        "outage": AttemptOutcome.SERVER_ERROR,
        "circuit_open": AttemptOutcome.CIRCUIT_OPEN,
        "quota_exhausted": AttemptOutcome.BUDGET_EXHAUSTED,
        "rate_limited": AttemptOutcome.RATE_LIMITED,
        "auth": AttemptOutcome.AUTH_ERROR,
        "configuration": AttemptOutcome.AUTH_ERROR,
    }[kind]
    result = ToolResult(
        tool=tool,
        status=ToolStatus.ERROR,
        error=f"{kind} for {tool}",
        attempts=(
            AttemptRecord(
                attempt=1,
                tool=tool,
                outcome=outcome,
                error_class="transient",
                error_kind=kind,
                message=kind,
            ),
        ),
    )
    base = record(tool, step_id=step_id, call_id=call_id)
    return base.model_copy(update={"result": result})


def build(
    coverage: dict[str, CoverageState],
    *,
    calls: tuple[ToolCallRecord, ...] = (),
    plan: Any = PLAN,
    status: dict[str, StepStatus] | None = None,
    runs: dict[str, Any] | None = None,
    circuits: dict[str, BreakerState] | None = None,
    weak: dict[str, str] | None = None,
    notes: tuple[DegradationNote, ...] = (),
) -> DegradationReport:
    return build_degradation(
        coverage=coverage,
        plan=plan,
        step_status=status or DONE,
        step_runs=runs or {},
        calls=calls,
        circuit_state=circuits or {},
        section_confidence=weak or {},
        notes=notes,
        config=CFG,
    )


def only(report: DegradationReport) -> Any:
    (finding,) = report.sections
    return finding


GAP = CoverageState.DISCLOSED_GAP


# ---------------------------------------------------------------------------- configuration
def test_every_gap_type_has_text_and_a_non_positive_delta() -> None:
    assert set(CFG.gap_types) == set(GapType)
    assert all(t.confidence_delta <= 0 for t in CFG.gap_types.values())


def test_a_gap_type_without_text_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "degradation.yaml").write_text("version: 1\ngap_types: {}\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_degradation_config(tmp_path)
    with pytest.raises(ConfigError, match="cannot read"):
        load_degradation_config(tmp_path / "nowhere")


# ---------------------------------------------------------------------------- classification
def test_a_section_whose_sources_all_failed_is_a_disclosed_gap_with_the_tools_tried() -> None:
    calls = (
        failed("financial_data_api", "outage"),
        failed("sec_filing_search", "outage", call_id="d1"),
    )
    f = only(build({FA: GAP}, calls=calls))
    assert f.gap_type is GapType.ALL_TOOLS_FAILED
    assert f.state is GAP
    assert f.tools_tried == ("financial_data_api", "sec_filing_search")
    assert f.note.section is ReportSection.FINANCIAL_ANALYSIS
    assert f.note.tried == (
        "financial_data_api: failed (outage)",
        "sec_filing_search: failed (outage)",
    )
    assert f.confidence_delta == -0.30


def test_the_suggestion_names_where_a_person_can_look_for_each_failed_tool() -> None:
    calls = (failed("financial_data_api", "outage"),)
    text = only(build({FA: GAP}, calls=calls)).note.user_suggestion
    assert "10-K" in text
    assert "Check the network" in text
    assert text.count("10-K") == 1


def test_a_tool_that_answered_gets_no_alternative_suggested() -> None:
    ok = record("web_search", step_id="s2", call_id="ok1")
    calls = (ok, failed("financial_data_api", "outage"))
    f = only(build({FA: GAP}, calls=calls))
    assert f.gap_type is GapType.NO_DATA_FOUND
    assert "investor-relations page and a news archive" not in f.note.user_suggestion


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("circuit_open", GapType.CIRCUIT_OPEN),
        ("quota_exhausted", GapType.QUOTA_EXHAUSTED),
        ("rate_limited", GapType.QUOTA_EXHAUSTED),
        ("auth", GapType.TOOL_UNAVAILABLE),
        ("configuration", GapType.TOOL_UNAVAILABLE),
        ("outage", GapType.ALL_TOOLS_FAILED),
    ],
)
def test_the_gap_is_classified_by_the_error_kinds_the_run_recorded(
    kind: str, expected: GapType
) -> None:
    f = only(build({FA: GAP}, calls=(failed("financial_data_api", kind),)))
    assert f.gap_type is expected


def test_mixed_failures_are_not_called_a_quota_or_circuit_gap() -> None:
    calls = (failed("financial_data_api", "quota_exhausted"), failed("sec_filing_search", "outage"))
    assert only(build({FA: GAP}, calls=calls)).gap_type is GapType.ALL_TOOLS_FAILED


def test_an_open_circuit_in_the_state_classifies_a_gap_as_circuit_open() -> None:
    calls = (failed("financial_data_api", "outage"),)
    open_ = {"financial_data_api": BreakerState.OPEN}
    assert only(build({FA: GAP}, calls=calls, circuits=open_)).gap_type is GapType.CIRCUIT_OPEN


def test_a_section_no_step_targeted_is_not_planned() -> None:
    assert only(build({"risk_assessment": GAP})).gap_type is GapType.NOT_PLANNED


def test_steps_that_were_all_skipped_are_a_dependency_gap() -> None:
    f = only(build({FA: GAP}, status={"s2": StepStatus.SKIPPED}))
    assert f.gap_type is GapType.DEPENDENCY


def test_a_step_cut_off_by_the_budget_is_a_budget_gap() -> None:
    runs = {"s2": SimpleNamespace(budget_exhausted=True)}
    assert only(build({FA: GAP}, runs=runs)).gap_type is GapType.BUDGET_STOPPED


def test_steps_that_ran_without_calling_a_tool_say_so() -> None:
    f = only(build({FA: GAP}))
    assert f.gap_type is GapType.NO_TOOL_CALLED
    assert f.note.tried == ("no tool was called for this section",)


def test_a_partial_section_keeps_its_flag_and_is_not_a_gap_section() -> None:
    report = build({FA: CoverageState.PARTIAL}, weak={FA: "rests on a penalised fallback"})
    f = only(report)
    assert f.gap_type is GapType.PARTIAL_DATA
    assert f.state is CoverageState.PARTIAL
    assert "penalised fallback" in f.note.cause
    assert report.gap_sections == ()
    assert report.partial_sections == (FA,)


def test_a_missing_section_is_flagged_as_a_disclosed_gap() -> None:
    report = build({FA: CoverageState.MISSING})
    assert report.completeness[FA] is GAP
    assert report.gap_sections == (FA,)


def test_complete_and_not_applicable_sections_produce_nothing() -> None:
    report = build({CO: CoverageState.COMPLETE, FA: CoverageState.NOT_APPLICABLE})
    assert report.complete
    assert report.sections == ()
    assert report.banners == {}
    assert report.caveat is None
    assert report.drafter_rule == ""
    assert report.confidence_delta == 0.0


def test_the_sections_the_renderer_writes_itself_are_never_content_gaps() -> None:
    report = build({"data_limitations": GAP, "sources": GAP, "confidence_and_verification": GAP})
    assert report.complete


def test_a_replan_that_removed_the_step_does_not_hide_what_it_tried() -> None:
    # s9 targeted the section, ran, failed, and was replaced; the plan no longer lists it.
    calls = (failed("company_profile", "outage", step_id="s9", call_id="r1"),)
    producers = {CO: ("company_profile", "sec_filing_search")}
    report = build_degradation(
        coverage={CO: GAP},
        plan=plan_of(step("s3", ("web_search",), target_sections=("outlook_scenarios",))),
        step_status={},
        step_runs={},
        calls=calls,
        circuit_state={},
        section_confidence={},
        notes=(),
        producers=producers,
        config=CFG,
    )
    f = only(report)
    assert f.gap_type is GapType.ALL_TOOLS_FAILED
    assert f.tools_tried == ("company_profile",)


def test_a_call_from_a_removed_step_by_a_tool_that_does_not_produce_the_section_is_not_its() -> (
    None
):
    calls = (failed("news_sentiment", "outage", step_id="s9", call_id="r1"),)
    report = build_degradation(
        coverage={CO: GAP},
        plan=PLAN,
        step_status={},
        step_runs={},
        calls=calls,
        circuit_state={},
        section_confidence={},
        notes=(),
        producers={CO: ("company_profile",)},
        config=CFG,
    )
    assert only(report).tools_tried == ()


def test_a_producer_tools_call_for_another_step_in_the_plan_is_not_this_sections() -> None:
    # company_profile also produces the overview, but this call was made for s2 (financials).
    calls = (failed("company_profile", "outage", step_id="s2", call_id="r2"),)
    report = build_degradation(
        coverage={CO: GAP},
        plan=PLAN,
        step_status={},
        step_runs={},
        calls=calls,
        circuit_state={},
        section_confidence={},
        notes=(),
        producers={CO: ("company_profile",)},
        config=CFG,
    )
    assert only(report).tools_tried == ()


def test_with_no_evidence_a_required_section_the_checker_never_judged_is_a_gap() -> None:
    report = build_degradation(
        coverage={},
        plan=PLAN,
        step_status={},
        step_runs={},
        calls=(),
        circuit_state={},
        section_confidence={},
        notes=(),
        required=["risk_assessment", "scope_and_assumptions", "research_methodology", "sources"],
        has_evidence=False,
        config=CFG,
    )
    assert report.gap_sections == ("risk_assessment",)  # the run's own sections are never gaps


def test_with_evidence_a_section_the_checker_never_judged_is_left_to_the_drafter() -> None:
    report = build_degradation(
        coverage={},
        plan=PLAN,
        step_status={},
        step_runs={},
        calls=(),
        circuit_state={},
        section_confidence={},
        notes=(),
        required=["risk_assessment"],
        has_evidence=True,
        config=CFG,
    )
    assert report.complete


def test_a_run_that_gathered_nothing_cannot_have_an_executive_summary() -> None:
    report = build_degradation(
        coverage={FA: GAP},
        plan=PLAN,
        step_status=DONE,
        step_runs={},
        calls=(failed("financial_data_api", "outage"),),
        circuit_state={},
        section_confidence={},
        notes=(),
        required=["executive_summary", FA],
        has_evidence=False,
        config=CFG,
    )
    summary = next(f for f in report.sections if f.section is ReportSection.EXECUTIVE_SUMMARY)
    assert summary.gap_type is GapType.NOTHING_GATHERED
    assert "executive_summary" in report.gap_sections
    assert summary.confidence_delta == 0.0  # the deduction is already counted in the sections


# ---------------------------------------------------------------------------- the notes
def test_the_protocol_note_replaces_the_generic_notes_for_the_same_section() -> None:
    generic = DegradationNote(
        section=ReportSection.FINANCIAL_ANALYSIS,
        cause="boom",
        tried=(GENERIC_GAP_TRIED,),
        impact="x",
        user_suggestion="y",
    )
    weak = generic.model_copy(update={"tried": (WEAK_SECTION_TRIED,)})
    other = DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause="stopped early",
        tried=("the loop ran until the limit",),
        impact="x",
        user_suggestion="y",
    )
    elsewhere = generic.model_copy(update={"section": ReportSection.COMPANY_OVERVIEW})
    report = build(
        {FA: GAP},
        calls=(failed("financial_data_api", "outage"),),
        notes=(generic, weak, other, elsewhere),
    )
    assert generic not in report.notes
    assert weak not in report.notes
    assert other in report.notes  # a different kind of note is kept
    assert elsewhere in report.notes  # a section the protocol did not explain is kept
    assert only(report).note in report.notes


# ---------------------------------------------------------------------------- banners, caveat
def test_every_incomplete_section_gets_a_banner_naming_its_state_and_cause() -> None:
    report = build({FA: GAP}, calls=(failed("financial_data_api", "outage"),))
    assert report.banners[FA].startswith("Incomplete section (disclosed gap): Every source tried")


def test_a_critical_gap_puts_a_caveat_above_the_executive_summary() -> None:
    report = build({FA: GAP, CO: GAP})
    assert report.caveat is not None
    assert "Financial analysis and company overview" in report.caveat
    assert report.banners["executive_summary"] == report.caveat


def test_one_critical_gap_reads_in_the_singular() -> None:
    caveat = build({FA: GAP}).caveat
    assert caveat is not None
    assert caveat.startswith("This report is incomplete. Financial analysis could not be")
    assert "depend on it" in caveat


def test_a_gap_in_a_non_critical_section_gets_a_banner_but_no_caveat() -> None:
    report = build({"outlook_scenarios": GAP})
    assert report.caveat is None
    assert "executive_summary" not in report.banners
    assert "outlook_scenarios" in report.banners


# ---------------------------------------------------------------------------- confidence, drafter
def test_the_report_confidence_deduction_is_the_sum_capped() -> None:
    one = build({FA: GAP}, calls=(failed("financial_data_api", "outage"),))
    assert one.confidence_delta == -0.30
    many = build({FA: GAP, CO: GAP, "risk_assessment": GAP, "key_developments": GAP})
    assert many.confidence_delta == CFG.max_report_confidence_delta


def test_the_drafter_is_told_which_sections_it_may_not_write() -> None:
    report = build({FA: GAP, CO: CoverageState.PARTIAL})
    assert FA in report.drafter_rule
    assert CO not in report.drafter_rule  # a partial section is written, with a banner
    assert "Write NO claim" in report.drafter_rule


def test_no_text_the_protocol_writes_contains_a_figure_about_the_company() -> None:
    report = build({FA: GAP, CO: GAP}, calls=(failed("financial_data_api", "outage"),))
    text = " ".join(
        [report.caveat or "", *report.banners.values(), *(n.cause + n.impact for n in report.notes)]
    )
    assert not any(ch.isdigit() for ch in text)


def test_notes_recorded_after_the_report_was_built_are_kept_unless_superseded() -> None:
    generic = DegradationNote(
        section=ReportSection.FINANCIAL_ANALYSIS,
        cause="boom",
        tried=(GENERIC_GAP_TRIED,),
        impact="x",
        user_suggestion="y",
    )
    later = DegradationNote(
        section=ReportSection.EXECUTIVE_SUMMARY,
        cause="not_yet_implemented: the drafter stage is not built yet",
        tried=("the drafter ran as a pass-through",),
        impact="x",
        user_suggestion="y",
    )
    report = build({FA: GAP}, calls=(failed("financial_data_api", "outage"),))
    merged = report.notes_with((generic, later, *report.notes))
    assert later in merged
    assert generic not in merged
    assert merged.count(only(report).note) == 1  # nothing is listed twice
