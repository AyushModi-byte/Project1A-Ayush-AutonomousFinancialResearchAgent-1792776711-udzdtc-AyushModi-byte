"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.models.enums import ReportSection, Verdict
from ara.models.report import VerifResult
from ara.models.report_blocks import Statement
from tests.unit.report_support import (
    args,
    calc_stmt,
    chart,
    cite,
    fact,
    para,
    sections,
    verified,
)
from tests.unit.test_report_generator_support import (
    K,
    long_secs,
    policy_with,
    render,
    tool,
)
from tools.report_models import SectionInput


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
