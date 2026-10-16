"""``report_generator`` (T10): acceptance, grounding refusals, degradation, tags, length (P17)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ara.errors import ConfigError
from ara.models.enums import ClaimKind, CoverageState, DocType, ReportSection, ToolStatus, Verdict
from ara.models.report import DegradationNote, VerifResult
from ara.models.report_blocks import Statement
from tests.unit.report_support import (
    CONTENT_SECTIONS,
    FakeClock,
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
from tools.executor import ToolExecutor
from tools.report_config import load_policy
from tools.report_generator import ReportGeneratorTool
from tools.report_models import ReportGeneratorArgs, ReportGeneratorData, SectionInput
from tools.report_render import ReportRenderError
from tools.tool_registry import ToolRegistry

K = ClaimKind
GOLDEN = Path(__file__).resolve().parents[1] / "fixtures" / "report_generator"


def tool(tmp_path: Path, **kw: Any) -> ReportGeneratorTool:
    return ReportGeneratorTool(assets_dir=tmp_path / "assets", clock=FakeClock(), **kw)


async def render(
    tmp_path: Path, a: ReportGeneratorArgs | None = None, **kw: Any
) -> ReportGeneratorData:
    result = await tool(tmp_path, **kw).run(a or args())
    return ReportGeneratorData.model_validate(result.data)


def policy_with(words_per_page: int) -> Any:
    return load_policy().model_copy(update={"words_per_page": words_per_page})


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


# ============================================================================ grounding refusals
def bad(section: ReportSection, *blocks: Any, **over: Any) -> ReportGeneratorArgs:
    return args(sections=[SectionInput(section=section, blocks=blocks)], **over)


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


# ============================================================================ degradation
NOTE = DegradationNote(
    section=ReportSection.FINANCIAL_ANALYSIS,
    cause="The financial data API returned no statements for FY2025.",
    tried=("financial_data_api", "sec_filing_search"),
    impact="Revenue and margins are not reported.",
    user_suggestion="Retry after the next filing is available.",
    confidence_delta=-0.2,
)


def without(section: ReportSection) -> list[SectionInput]:
    return [s for s in sections() if s.section is not section]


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


async def test_the_bibliography_sorts_numerically_not_alphabetically(tmp_path: Path) -> None:
    secs = sections(ReportSection.EXECUTIVE_SUMMARY)
    secs[0] = SectionInput(
        section=ReportSection.EXECUTIVE_SUMMARY,
        blocks=(para(fact("Ten.", "E10"), fact("Two.", "E2"), fact("One.", "E1")),),
    )
    data = await render(
        tmp_path,
        args("executive_brief", sections=secs, sources=[cite(10), cite(2), cite(1)]),
    )
    table_rows = [
        line.split("|")[1].strip()
        for line in (data.report.markdown or "").splitlines()
        if line.startswith("| [E")
    ]
    assert table_rows == ["[E1]", "[E2]", "[E10]"]


async def test_dropping_a_block_changes_the_bibliography_not_the_markers(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(
                para(fact("Kept finding.", "E1"), priority=1),
                para(fact("Optional " + "word " * 80, "E2"), priority=5),
            ),
        )
    ]
    a = args("executive_brief", sections=secs, target_pages=1)
    full = await render(tmp_path, a)
    trimmed = await render(tmp_path, a, policy=policy_with(60))
    assert not full.truncated
    assert trimmed.truncated
    assert full.citation_map == {"[E1]": "E1", "[E2]": "E2"}
    assert trimmed.citation_map == {"[E1]": "E1"}  # E1 is still [E1]; E2 left with its block


async def test_each_kind_renders_its_tag_and_markers(tmp_path: Path) -> None:
    md = (await render(tmp_path)).report.markdown or ""
    assert "The executive summary is supported by the filing. [E1][E2] _(FACT)_" in md
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(
                para(
                    calc_stmt(),
                    Statement(text="We cannot see segments.", kind=K.UNCERTAINTY),
                    Statement(
                        text="Low confidence fact.",
                        kind=K.FACT,
                        evidence_ids=("E1",),
                        confidence=0.4,
                    ),
                ),
            ),
        )
    ]
    out = (await render(tmp_path, args("executive_brief", sections=secs))).report.markdown or ""
    assert "Revenue grew 10% year on year. [C1] _(CALCULATION)_" in out
    assert "We cannot see segments. _(UNCERTAINTY)_" in out
    assert "Low confidence fact. [E1] _(FACT, confidence 0.40)_" in out


async def test_the_legend_and_disclaimer_head_every_report(tmp_path: Path) -> None:
    md = (
        await render(
            tmp_path,
            args(
                "data_table",
                sections=sections(
                    ReportSection.SCOPE_AND_ASSUMPTIONS, ReportSection.QUANTITATIVE_ANALYSIS
                ),
            ),
        )
    ).report.markdown or ""
    head = md.split("## ")[0]
    assert "**Statement tags.**" in head
    assert "not investment advice" in head


async def test_callouts_and_table_cells_render_safely(tmp_path: Path) -> None:
    from ara.models.report_blocks import CalloutBlock, TableBlock

    callout = CalloutBlock(level="key_finding", statements=(fact("Revenue grew.", "E1"),))
    pipes = TableBlock(
        title="Mix", columns=("A|B", "C"), rows=(("x | y", "line\nbreak"),), evidence_ids=("E1",)
    )
    secs = [SectionInput(section=ReportSection.EXECUTIVE_SUMMARY, blocks=(callout, pipes))]
    md = (await render(tmp_path, args("executive_brief", sections=secs))).report.markdown or ""
    assert "> **Key finding.** Revenue grew. [E1] _(FACT)_" in md
    assert "| A\\|B | C |" in md
    assert "| x \\| y | line break |" in md


# ============================================================================ verification section
async def test_without_verification_results_the_report_says_it_is_unverified(
    tmp_path: Path,
) -> None:
    md = (await render(tmp_path)).report.markdown or ""
    assert "every statement is an unverified draft" in md


async def test_verification_results_are_tallied_and_exceptions_listed(tmp_path: Path) -> None:
    stmt = fact("Revenue was 110.", "E1", claim_id="cl1")
    other = fact("Margin was 20%.", "E1", claim_id="cl2")
    secs = [SectionInput(section=ReportSection.EXECUTIVE_SUMMARY, blocks=(para(stmt, other),))]
    results = [
        verified("cl1"),
        VerifResult(
            claim_id="cl2", verdict=Verdict.DOWNGRADED, confidence=0.4, note="only one source"
        ),
        verified("elsewhere"),
    ]
    data = await render(tmp_path, args("executive_brief", sections=secs, verification=results))
    md = data.report.markdown or ""
    assert "| verified | 1 |" in md
    assert "| downgraded | 1 |" in md
    assert "- cl2 - downgraded: only one source" in md
    assert "0 statement(s) carry no verification result" in md
    assert any("not in this report" in w for w in data.warnings)


# ============================================================================ sources
async def test_calculation_records_are_listed_with_their_inputs(tmp_path: Path) -> None:
    md = (await render(tmp_path)).report.markdown or ""
    assert "**Calculation records.**" in md
    assert "[C1] growth_yoy: `current / prior - 1` = 0.10 ratio. Inputs from current: E1." in md


async def test_an_uncited_report_has_an_honest_empty_bibliography(tmp_path: Path) -> None:
    unsure = Statement(text="Nothing is known.", kind=K.UNCERTAINTY)
    secs = [SectionInput(section=ReportSection.EXECUTIVE_SUMMARY, blocks=(para(unsure),))]
    data = await render(tmp_path, args("executive_brief", sections=secs))
    assert "No evidence is cited in this report." in (data.report.markdown or "")
    result = await tool(tmp_path).run(args("executive_brief", sections=secs))
    assert result.provenance[0].tier == 5


# ============================================================================ length control
def long_secs() -> list[SectionInput]:
    keep = para(fact("Essential finding.", "E1"), priority=1)
    filler = [
        para(fact(f"Optional detail number {i} " + "word " * 40, "E1"), priority=5)
        for i in range(1, 4)
    ]
    return [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY, blocks=(keep, *filler, table(priority=4))
        )
    ]


async def test_low_priority_blocks_are_dropped_latest_first_and_disclosed(tmp_path: Path) -> None:
    a = args("executive_brief", sections=long_secs(), target_pages=1)
    data = await render(tmp_path, a, policy=policy_with(150))
    md = data.report.markdown or ""
    assert data.truncated
    assert "Essential finding." in md
    # priority 5 goes before priority 4, and the later of equals goes first
    assert "Optional detail number 3" in data.truncated[0]
    assert "Optional detail number 2" in data.truncated[1]
    limits = md.split("## Data Limitations")[1].split("## Sources")[0]
    assert "Omitted for length" in limits
    assert "Optional detail number 3" in limits
    for entry in data.truncated:
        assert entry.split(" - ", 1)[1] not in md.split("## Data Limitations")[0]


async def test_priority_three_and_above_are_never_dropped(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=tuple(
                para(fact(f"Essential {i} " + "word " * 60, "E1"), priority=3) for i in range(5)
            ),
        )
    ]
    data = await render(
        tmp_path, args("executive_brief", sections=secs, target_pages=1), policy=policy_with(100)
    )
    assert not data.truncated
    assert data.words > 100
    assert any("over the 1-page target" in w for w in data.warnings)


async def test_a_sections_last_block_is_never_dropped(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(para(fact("Only block " + "word " * 80, "E1"), priority=5),),
        )
    ]
    data = await render(
        tmp_path, args("executive_brief", sections=secs, target_pages=1), policy=policy_with(100)
    )
    assert not data.truncated
    assert "Only block" in (data.report.markdown or "")


async def test_a_dropped_chart_is_never_drawn(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(para(fact("Keep " + "word " * 10, "E1"), priority=1), chart(priority=5)),
        )
    ]
    a = args("executive_brief", sections=secs, target_pages=1)
    kept = await render(tmp_path, a)  # roomy: the chart is drawn
    assert kept.chart_files
    for png in (tmp_path / "assets").glob("*.png"):
        png.unlink()
    tight = await render(tmp_path, a, policy=policy_with(20))
    assert tight.truncated
    assert not tight.chart_files
    assert not list((tmp_path / "assets").glob("*.png"))


async def test_a_report_below_the_template_minimum_is_flagged(tmp_path: Path) -> None:
    data = await render(
        tmp_path, args("company_profile", sections=sections(ReportSection.EXECUTIVE_SUMMARY))
    )
    assert any("under the template minimum" in w for w in data.warnings)


async def test_the_page_target_can_be_overridden(tmp_path: Path) -> None:
    data = await render(tmp_path, args(target_pages=3))
    assert data.max_pages == 3


async def test_a_missing_template_directory_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="unknown report template"):
        await render(tmp_path, args(), templates_dir=tmp_path)


async def test_a_repeated_evidence_id_in_one_statement_prints_one_marker(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(para(fact("Twice cited.", "E1", "E1")),),
        )
    ]
    md = (await render(tmp_path, args("executive_brief", sections=secs))).report.markdown or ""
    assert "Twice cited. [E1] _(FACT)_" in md


async def test_priority_four_blocks_may_be_dropped(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(
                para(fact("Kept.", "E1"), priority=1),
                para(fact("Four " + "word " * 80, "E1"), priority=4),
            ),
        )
    ]
    a = args("executive_brief", sections=secs, target_pages=1)
    data = await render(tmp_path, a, policy=policy_with(60))
    assert len(data.truncated) == 1
    assert "priority 4" in data.truncated[0]


async def test_a_report_exactly_at_the_target_is_not_cut(tmp_path: Path) -> None:
    secs = [
        SectionInput(
            section=ReportSection.EXECUTIVE_SUMMARY,
            blocks=(para(fact("Kept.", "E1"), priority=1), para(fact("Spare.", "E1"), priority=5)),
        )
    ]
    a = args("executive_brief", sections=secs, target_pages=1)
    words = (await render(tmp_path, a)).words
    exact = await render(tmp_path, a, policy=policy_with(words))
    assert not exact.truncated
    assert exact.words == words
    under = await render(tmp_path, a, policy=policy_with(words - 1))
    assert under.truncated
