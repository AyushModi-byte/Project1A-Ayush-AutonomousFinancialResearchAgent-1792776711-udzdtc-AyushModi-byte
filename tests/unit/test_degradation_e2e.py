"""A seeded run in which every tool is down produces a valid, honest, partial report (P36).

The acceptance criterion: with every external call failing, the system still finishes, discloses
what is missing and why, offers what the reader can do, and states nothing about the company - no
figure, no citation - which the verifier confirms by removing a claim written for a gap section.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

import pytest

from agent.degradation import DegradationReport, partial_report_args
from ara.models.enums import CoverageState, ReportSection, ToolStatus
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult, run_research
from tests.unit.report_support import FakeClock
from tests.unit.verify_support import claim, verify
from tools.report_auto import LEGEND
from tools.report_generator import ReportGeneratorTool
from tools.report_models import ReportGeneratorData

pytestmark = pytest.mark.slow  # full runs, 3 minutes between them; excluded from `make test-fast`

QUERY = "Describe Microsoft."
ALL_DOWN = RunOptions(interactive=False, mode=OFFLINE_REPLAY, fault_profile="all_down")
FIGURE = re.compile(r"\$\s?\d|\d[\d,]*(\.\d+)?\s?(%|million|billion)|\[E\d+\]", re.IGNORECASE)


@pytest.fixture(scope="module")
def down(tmp_path_factory: pytest.TempPathFactory) -> RunResult:
    """One seeded all-tools-down run, shared by the tests (the run is the slow part)."""
    out = tmp_path_factory.mktemp("all_down")
    return asyncio.run(run_research(QUERY, options=ALL_DOWN, output_dir=out, use_memory=False))


def degradation(down: RunResult) -> DegradationReport:
    report = down.state.get("degradation")
    assert report is not None
    return report


async def render(report: DegradationReport, tmp_path: Path, template: str) -> ReportGeneratorData:
    args = partial_report_args(report, template=template, title="Microsoft")
    result = await ReportGeneratorTool(assets_dir=tmp_path, clock=FakeClock()).run(args)
    assert result.status in {ToolStatus.PARTIAL, ToolStatus.OK}
    return ReportGeneratorData.model_validate(result.data)


async def test_the_run_finishes_having_fetched_nothing(down: RunResult) -> None:
    calls = down.state["tool_calls"]
    assert calls
    assert not any(c.result.succeeded for c in calls)
    assert not down.state.get("evidence")


async def test_the_degradation_report_names_the_incomplete_sections_and_why(
    down: RunResult,
) -> None:
    report = degradation(down)
    assert report.gap_sections
    assert not report.complete
    assert report.caveat is not None
    assert report.confidence_delta < 0
    for finding in report.sections:
        assert finding.state in {CoverageState.DISCLOSED_GAP, CoverageState.PARTIAL}
        assert finding.note.cause
        assert finding.note.user_suggestion
        assert finding.note.tried
    assert {f.gap_type.value for f in report.sections} <= {
        "all_tools_failed",
        "circuit_open",
        "not_planned",
        "dependency",
        "no_tool_called",
        "budget_stopped",
        "nothing_gathered",
    }


async def test_the_failures_are_recorded_not_swallowed(down: RunResult) -> None:
    errors = down.state["errors"]
    assert errors
    assert all(e.disclosed for e in errors if not e.recovered)
    assert not any(e.recovered for e in errors)  # nothing was recovered: nothing answered


async def test_the_partial_report_is_valid_disclosed_and_states_no_figure(
    down: RunResult, tmp_path: Path
) -> None:
    report = degradation(down)
    context = down.state.get("plan_context")
    assert context is not None
    template = context.template.id
    data = await render(report, tmp_path, template)
    md = data.report.markdown or ""
    # every required content section is a disclosed gap with its reason
    assert data.not_completed
    assert "_Not completed:" in md
    # the executive summary carries the caveat; incomplete sections carry a banner
    assert "This report is incomplete." in md
    assert "Incomplete section (disclosed gap)" in md
    # Data Limitations lists the degradations and the suggested actions
    limits = md.split("## Data Limitations")[1].split("## Sources")[0]
    assert "Recorded degradations" in limits
    assert "Suggested action:" in limits
    assert "Sections not completed:" in limits
    # nothing is stated about the company: no statement, no citation, no figure
    assert data.statements_by_kind == {}
    assert data.citation_map == {}
    assert not FIGURE.search(md.replace(LEGEND, ""))  # the legend's [E12] is an example
    assert "No evidence is cited in this report." in md
    for section in report.gap_sections:
        assert data.coverage[ReportSection(section)] is CoverageState.DISCLOSED_GAP


async def test_a_claim_written_anyway_for_a_gap_section_is_removed_by_the_verifier(
    down: RunResult,
) -> None:
    report = degradation(down)
    section = ReportSection(report.gap_sections[0])
    invented = claim("C1", "Microsoft revenue was 999 million in FY2023.", section=section)
    result = await verify([invented], evidence=[], gap_sections=frozenset(report.gap_sections))
    assert result.verdict("C1") == "removed"
    assert result.text("C1") == ""


async def test_the_run_summary_lists_the_protocol_notes(down: RunResult) -> None:
    text = down.summary_path.read_text("utf-8")
    report = degradation(down)
    assert "Degradations and gaps" in text
    assert report.notes
    assert report.sections[0].note.cause.split(".")[0][:40] in text
