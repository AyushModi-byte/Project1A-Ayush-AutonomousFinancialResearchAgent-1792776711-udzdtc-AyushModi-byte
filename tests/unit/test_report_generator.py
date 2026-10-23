"""``report_generator`` (T10): acceptance, grounding refusals, degradation, tags, length (P17)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ara.models.enums import CoverageState, DocType, ReportSection, ToolStatus
from ara.models.report_blocks import Statement
from tests.unit.report_support import (
    CONTENT_SECTIONS,
    args,
    calc,
    calc_stmt,
    chart,
    cite,
    fact,
    para,
    sections,
    table,
    verified,
)
from tests.unit.test_report_generator_support import (
    GOLDEN,
    NOTE,
    K,
    bad,
    render,
    tool,
    without,
)
from tools.executor import ToolExecutor
from tools.report_config import load_policy
from tools.report_generator import ReportGeneratorTool
from tools.report_models import ReportGeneratorData, SectionInput
from tools.report_render import ReportRenderError
from tools.tool_registry import ToolRegistry


# ============================================================================ acceptance
async def test_a_verified_synthetic_report_renders_every_section_and_citation(
    tmp_path: Path,
) -> None:
    data = await render(tmp_path)
    md = data.report.markdown or ""
    for section in ReportSection:
        assert f"## {load_policy().headings[section]}" in md
    assert not data.not_completed
    assert data.citation_map == {"[E1]": "E1", "[E2]": "E2"}
    assert "| [E2] | web_page |" in md
    assert "| [E1] | 10-K |" in md
    assert data.calculation_map == {"[C1]": "C1"}
    assert "[C1] growth_yoy" in md.replace("- ", "") or "[C1] growth_yoy" in md
    assert md.startswith("# Acme Corp research report")
    assert "not investment advice" in md
    assert data.coverage[ReportSection.EXECUTIVE_SUMMARY] is CoverageState.COMPLETE
    assert all(c is CoverageState.COMPLETE for c in data.coverage.values())


async def test_the_rendered_report_matches_the_golden_file(tmp_path: Path) -> None:
    data = await render(tmp_path, args(verification=[verified("cl1")]))
    golden = (GOLDEN / "full_report.md").read_text(encoding="utf-8")
    assert (data.report.markdown or "") == golden


async def test_the_result_is_a_valid_report_doc_with_a_report_provenance(tmp_path: Path) -> None:
    result = await tool(tmp_path).run(args())
    (prov,) = result.provenance
    assert prov.doc_type is DocType.REPORT
    assert prov.tier == 4  # the weakest cited source, as for a calculation
    assert result.status is ToolStatus.OK
    data = ReportGeneratorData.model_validate(result.data)
    assert data.report.generated_at.year == 2026
    assert data.report.disclaimer == load_policy().disclaimer.strip()


async def test_the_tool_runs_through_the_registry_and_executor(tmp_path: Path) -> None:
    registry = ToolRegistry()
    registry.register(tool(tmp_path))
    raw = args().model_dump(mode="json")  # what a model would send: plain JSON
    result = await ToolExecutor(registry).execute("report_generator", raw)
    assert result.status is ToolStatus.OK
    assert registry.spec("report_generator").provider is None
    assert "report" in result.data


def test_the_published_schema_is_buildable() -> None:
    schema = ReportGeneratorTool.published_schema()
    assert schema["additionalProperties"] is False
    assert "template" in schema["properties"]
    assert "sections" in schema["properties"]
    assert "template" in ReportGeneratorTool.argument_schema()["properties"]


@pytest.mark.parametrize(
    ("block", "fragment"),
    [
        (para(Statement(text="Revenue was 110.", kind=K.FACT)), "FACT statement cites no evidence"),
        (
            para(Statement(text="Growth was 10%.", kind=K.CALCULATION, evidence_ids=("E1",))),
            "CALCULATION statement cites no calculation",
        ),
        (
            para(Statement(text="Margins look durable.", kind=K.INTERPRETATION)),
            "INTERPRETATION names no premises",
        ),
        (
            para(Statement(text="Revenue could be $110 million.", kind=K.UNCERTAINTY)),
            "UNCERTAINTY statement states a figure",
        ),
        (para(fact("Revenue was 110.", "E99")), "evidence 'E99' is not part of this run"),
        (para(calc_stmt("Growth was 10%.", "C9")), "calculation 'C9' is not part of this run"),
        (table(ids=()), "a table of figures cites no evidence"),
        (chart().model_copy(update={"evidence_ids": ()}), "a chart of figures cites no evidence"),
        (table(ids=("E77",)), "evidence 'E77' is not part of this run"),
    ],
)
async def test_an_ungrounded_block_is_refused(tmp_path: Path, block: Any, fragment: str) -> None:
    with pytest.raises(ReportRenderError, match=fragment):
        await render(tmp_path, bad(ReportSection.EXECUTIVE_SUMMARY, block))


async def test_every_violation_is_listed_not_just_the_first(tmp_path: Path) -> None:
    a = bad(
        ReportSection.EXECUTIVE_SUMMARY,
        para(Statement(text="One.", kind=K.FACT)),
        para(Statement(text="Two.", kind=K.FACT)),
    )
    with pytest.raises(ReportRenderError, match="2 grounding") as info:
        await render(tmp_path, a)
    assert "block 1" in str(info.value)
    assert "block 2" in str(info.value)


async def test_an_outlook_interpretation_must_state_its_assumptions(tmp_path: Path) -> None:
    unassumed = Statement(text="Revenue would reach 121.", kind=K.INTERPRETATION, calc_ids=("C1",))
    with pytest.raises(ReportRenderError, match="states no assumptions"):
        await render(tmp_path, bad(ReportSection.OUTLOOK_SCENARIOS, para(unassumed)))
    # the same sentence elsewhere needs only its premises
    await render(tmp_path, bad(ReportSection.FINANCIAL_ANALYSIS, para(unassumed)))


async def test_assumptions_are_printed_beside_the_interpretation(tmp_path: Path) -> None:
    data = await render(tmp_path)
    md = data.report.markdown or ""
    assert "_Assumptions: growth stays at 10%; no change in scope._" in md
    assert "_(INTERPRETATION)_" in md


@pytest.mark.parametrize(
    "text",
    [
        "We recommend that investors buy the stock.",
        "Investors should buy Acme now.",
        "You should sell before earnings.",
        "I advise holding the shares.",
    ],
)
async def test_a_recommendation_in_any_statement_is_refused(tmp_path: Path, text: str) -> None:
    block = para(Statement(text=text, kind=K.FACT, evidence_ids=("E1",)))
    with pytest.raises(ReportRenderError, match="recommendation or price prediction"):
        await render(tmp_path, bad(ReportSection.EXECUTIVE_SUMMARY, block))


@pytest.mark.parametrize(
    "text",
    [
        "The price target is $150.",
        "This merits a buy rating.",
        "The shares will climb to 150 within a year.",
    ],
)
async def test_a_prediction_or_rating_in_an_interpretation_is_refused(
    tmp_path: Path, text: str
) -> None:
    block = para(Statement(text=text, kind=K.INTERPRETATION, calc_ids=("C1",)))
    with pytest.raises(ReportRenderError, match="recommendation or price prediction"):
        await render(tmp_path, bad(ReportSection.FINANCIAL_ANALYSIS, block))


async def test_a_third_partys_rating_may_be_reported_as_a_cited_fact(tmp_path: Path) -> None:
    block = para(fact("Broker X published a buy rating on Acme.", "E2"))
    data = await render(tmp_path, bad(ReportSection.EXECUTIVE_SUMMARY, block))
    assert "buy rating" in (data.report.markdown or "")


async def test_a_supplied_auto_section_is_refused(tmp_path: Path) -> None:
    a = args(sections=[*sections(), SectionInput(section=ReportSection.SOURCES, blocks=(para(),))])
    with pytest.raises(ReportRenderError, match="written by the renderer"):
        await render(tmp_path, a)


async def test_a_section_outside_the_template_is_refused(tmp_path: Path) -> None:
    a = args("executive_brief", sections=sections(ReportSection.COMPETITIVE_POSITION))
    with pytest.raises(ReportRenderError, match="not part of template executive_brief"):
        await render(tmp_path, a)


async def test_duplicate_evidence_ids_or_markers_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ReportRenderError, match="lists evidence 'E1' twice"):
        await render(tmp_path, args(sources=[cite(1), cite(1)]))
    clash = cite(2).model_copy(update={"marker": "[E1]"})
    with pytest.raises(ReportRenderError, match=r"marker \[E1\] is used by two"):
        await render(tmp_path, args(sources=[cite(1), clash]))
    with pytest.raises(ReportRenderError, match="calc_id twice"):
        await render(tmp_path, args(calculations=[calc(), calc()]))


def test_arguments_reject_an_unknown_template_and_a_repeated_section() -> None:
    with pytest.raises(ValueError, match="unknown template 'nope'"):
        args("nope")
    with pytest.raises(ValueError, match="lists a section twice"):
        args(sections=[*sections(ReportSection.EXECUTIVE_SUMMARY)] * 2)


async def test_a_missing_required_section_renders_its_degradation_note(tmp_path: Path) -> None:
    a = args(sections=without(ReportSection.FINANCIAL_ANALYSIS), degradations=[NOTE])
    result = await tool(tmp_path).run(a)
    data = ReportGeneratorData.model_validate(result.data)
    md = data.report.markdown or ""
    assert result.status is ToolStatus.PARTIAL
    assert data.not_completed == (ReportSection.FINANCIAL_ANALYSIS,)
    assert data.coverage[ReportSection.FINANCIAL_ANALYSIS] is CoverageState.DISCLOSED_GAP
    assert "_Not completed: The financial data API returned no statements for FY2025." in md
    assert "Tried: financial_data_api; sec_filing_search." in md
    assert "Suggested action: Retry after the next filing is available." in md
    # and the same fact reaches Data Limitations, with its confidence adjustment
    limits = md.split("## Data Limitations")[1].split("## Sources")[0]
    assert "Sections not completed:** Financial Analysis" in limits
    assert "Confidence adjustment: -0.20" in limits


async def test_a_missing_section_with_no_recorded_reason_says_so_and_invents_nothing(
    tmp_path: Path,
) -> None:
    data = await render(tmp_path, args(sections=without(ReportSection.KEY_DEVELOPMENTS)))
    md = data.report.markdown or ""
    assert "no content was produced for this section and no reason was recorded" in md
    assert data.not_completed == (ReportSection.KEY_DEVELOPMENTS,)


async def test_an_optional_section_left_out_is_not_rendered(tmp_path: Path) -> None:
    only = [s for s in CONTENT_SECTIONS if s.value in {"executive_summary", "key_developments"}]
    data = await render(tmp_path, args("executive_brief", sections=sections(*only)))
    md = data.report.markdown or ""
    assert "## Risk Assessment" not in md
    assert not data.not_completed


async def test_a_banner_sits_atop_its_section_and_the_caveat_above_the_summary(
    tmp_path: Path,
) -> None:
    gap = "Incomplete section (disclosed gap): all sources failed"
    caveat = "This report is incomplete. Financial analysis is missing."
    banners = {ReportSection.FINANCIAL_ANALYSIS: gap, ReportSection.EXECUTIVE_SUMMARY: caveat}
    secs = without(ReportSection.FINANCIAL_ANALYSIS)
    data = await render(tmp_path, args(sections=secs, degradations=[NOTE], banners=banners))
    md = data.report.markdown or ""
    summary = md.split("## Executive Summary")[1].split("\n## ")[0]
    assert summary.lstrip().startswith(f"> **{caveat}**")
    analysis = md.split("## Financial Analysis")[1].split("\n## ")[0]
    assert analysis.lstrip().startswith(f"> **{gap}**")
    assert "_Not completed:" in analysis  # the banner adds to the note, it does not replace it
    assert data.report.sections[0].body_markdown.lstrip().startswith("> **This report is")


async def test_no_banner_means_no_blockquote_above_a_section(tmp_path: Path) -> None:
    md = (await render(tmp_path)).report.markdown or ""
    assert "## Executive Summary\n\n>" not in md


async def test_a_partial_section_shows_content_and_the_reason(tmp_path: Path) -> None:
    part = SectionInput(section=ReportSection.FINANCIAL_ANALYSIS, blocks=(para(),), partial=True)
    others = without(ReportSection.FINANCIAL_ANALYSIS)
    data = await render(tmp_path, args(sections=[*others, part], degradations=[NOTE]))
    md = data.report.markdown or ""
    assert data.coverage[ReportSection.FINANCIAL_ANALYSIS] is CoverageState.PARTIAL
    assert "_Partial: The financial data API returned no statements for FY2025._" in md
    assert "Sections marked partial:** Financial Analysis" in md


async def test_data_limitations_lists_stated_uncertainties(tmp_path: Path) -> None:
    unsure = Statement(text="Segment margins are not disclosed.", kind=K.UNCERTAINTY)
    secs = [
        *without(ReportSection.RISK_ASSESSMENT),
        SectionInput(section=ReportSection.RISK_ASSESSMENT, blocks=(para(unsure),)),
    ]
    md = (await render(tmp_path, args(sections=secs))).report.markdown or ""
    assert "- Segment margins are not disclosed." in md.split("## Data Limitations")[1]


async def test_with_nothing_recorded_data_limitations_says_exactly_that(tmp_path: Path) -> None:
    md = (await render(tmp_path)).report.markdown or ""
    assert "No degradation, gap, truncation or uncertainty was recorded for this run." in md


# ============================================================================ citations and tags
async def test_markers_are_the_evidence_ids_and_do_not_move(tmp_path: Path) -> None:
    base = await render(tmp_path)
    reordered = args(
        sections=list(reversed(sections())),
        sources=[cite(2, tier=4), cite(1), cite(3)],  # a third source nobody cites
    )
    again = await render(tmp_path, reordered)
    assert again.citation_map == base.citation_map  # E1 stays [E1] whatever the input order
    assert "never cited were left out of the bibliography: [E3]" in " ".join(again.warnings)
    assert "[E3]" not in (again.report.markdown or "")
