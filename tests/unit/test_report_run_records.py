"""Run records, a grouped bibliography and removed claims in the report generator (P37)."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from ara.models.enums import CoverageState, ReportSection, Verdict
from ara.models.report import Citation, VerifResult
from tests.unit.report_support import (
    FakeClock,
    args,
    cite,
    fact,
    para,
    sections,
    verified,
)
from tools.report_generator import ReportGeneratorTool
from tools.report_models import ReportGeneratorData, SectionInput
from tools.report_render import ReportRenderError

SCOPE = ReportSection.SCOPE_AND_ASSUMPTIONS
METHOD = ReportSection.RESEARCH_METHODOLOGY


async def render(tmp_path: Path, **over: object) -> ReportGeneratorData:
    tool = ReportGeneratorTool(assets_dir=tmp_path, clock=FakeClock())
    result = await tool.run(args(**over))  # type: ignore[arg-type]
    return ReportGeneratorData.model_validate(result.data)


def content_without(*dropped: ReportSection) -> list[SectionInput]:
    return [s for s in sections() if s.section not in dropped]


# ------------------------------------------------------------------ run records
async def test_a_run_record_is_shown_verbatim_as_a_complete_section(tmp_path: Path) -> None:
    data = await render(
        tmp_path,
        sections=content_without(SCOPE, METHOD),
        run_records={SCOPE: "**Question asked:** Describe Acme.", METHOD: "Tools: none."},
    )
    md = data.report.markdown or ""
    assert "## Scope & Assumptions\n\n**Question asked:** Describe Acme." in md
    assert "## Research Methodology\n\nTools: none." in md
    assert data.coverage[SCOPE] is CoverageState.COMPLETE
    assert data.coverage[METHOD] is CoverageState.COMPLETE
    assert SCOPE not in data.not_completed
    assert METHOD not in data.not_completed


async def test_a_run_record_is_not_a_statement_so_it_adds_no_tag_or_citation(
    tmp_path: Path,
) -> None:
    without = await render(tmp_path, sections=content_without(SCOPE, METHOD))
    with_records = await render(
        tmp_path,
        sections=content_without(SCOPE, METHOD),
        run_records={SCOPE: "Scope text.", METHOD: "Method text."},
    )
    assert with_records.statements_by_kind == without.statements_by_kind
    assert with_records.citation_map == without.citation_map


async def test_a_section_without_a_record_or_blocks_is_still_not_completed(tmp_path: Path) -> None:
    data = await render(
        tmp_path, sections=content_without(SCOPE, METHOD), run_records={SCOPE: "Scope text."}
    )
    assert SCOPE not in data.not_completed
    assert METHOD in data.not_completed


async def test_a_record_for_a_section_the_template_lacks_is_refused(tmp_path: Path) -> None:
    tool = ReportGeneratorTool(assets_dir=tmp_path, clock=FakeClock())
    with pytest.raises(ReportRenderError, match="not part of template"):
        await tool.run(
            args(
                "executive_brief",
                sections=[
                    s
                    for s in sections()
                    if s.section.value in {"executive_summary", "key_developments"}
                ],
                run_records={METHOD: "Method text."},
            )
        )


async def test_a_section_cannot_be_both_drafted_and_recorded(tmp_path: Path) -> None:
    tool = ReportGeneratorTool(assets_dir=tmp_path, clock=FakeClock())
    with pytest.raises(ReportRenderError, match="both as blocks and as a run record"):
        await tool.run(args(run_records={SCOPE: "Scope text."}))


def test_only_the_scope_and_method_sections_may_be_run_records() -> None:
    with pytest.raises(ValidationError, match="not a run-record section"):
        args(run_records={ReportSection.EXECUTIVE_SUMMARY: "A summary."})
    with pytest.raises(ValidationError, match="is empty"):
        args(run_records={SCOPE: "   "})


# ------------------------------------------------------------------ bibliography
def same_document(n: int, *, title: str = "Acme statements, as of 2025-06-30") -> Citation:
    return cite(n).model_copy(
        update={"url": "https://api.test/statements", "accession": None, "title": title}
    )


async def test_records_from_one_document_share_a_bibliography_row(tmp_path: Path) -> None:
    sources = [same_document(1), same_document(2), same_document(3, title="Acme statements, 2024")]
    blocks = [para(fact("Revenue was 110.", "E1", "E2", "E3"))]
    data = await render(
        tmp_path,
        sections=[SectionInput(section=ReportSection.EXECUTIVE_SUMMARY, blocks=tuple(blocks))],
        template="executive_brief",
        sources=sources,
    )
    md = data.report.markdown or ""
    assert "| [E1], [E2] | 10-K | Acme statements, as of 2025-06-30 |" in md
    assert "| [E3] | 10-K | Acme statements, 2024 |" in md  # a different description stays apart
    assert md.count("https://api.test/statements") == 2


async def test_distinct_documents_keep_their_own_rows(tmp_path: Path) -> None:
    data = await render(tmp_path)
    md = data.report.markdown or ""
    assert "| [E1] |" in md
    assert "| [E2] |" in md


# ------------------------------------------------------------------ removed claims
async def test_removed_claims_are_counted_and_listed_in_the_verification_notes(
    tmp_path: Path,
) -> None:
    gone = VerifResult(
        claim_id="cl9",
        verdict=Verdict.REMOVED,
        confidence=0.0,
        note="the figure '15.8' is in no record",
    )
    data = await render(tmp_path, verification=[verified("cl1"), gone])
    md = data.report.markdown or ""
    notes = md.split("## Confidence & Verification Notes")[1]
    assert "| removed | 1 |" in notes
    assert "**Removed from the draft (not in this report).**" in notes
    assert "- cl9: the figure '15.8' is in no record" in notes
    assert not any("refer to claims not in this report" in w for w in data.warnings)


async def test_a_result_for_an_unknown_claim_that_was_not_removed_is_still_flagged(
    tmp_path: Path,
) -> None:
    data = await render(tmp_path, verification=[verified("cl1"), verified("ghost")])
    assert any("refer to claims not in this report" in w for w in data.warnings)


async def test_claims_whose_block_was_dropped_for_length_are_accounted_not_flagged(
    tmp_path: Path,
) -> None:
    """A checked claim in a block the length control dropped is not in the report; say so."""
    filler = "Acme reported revenue of 110 in FY2025. " + "Filler words follow here. " * 60
    kept = para(fact("Acme reported revenue of 110 in FY2025.", "E1", claim_id="cl1"), priority=1)
    dropped = para(
        *(fact(filler, "E1", claim_id=f"cl{n}") for n in (2, 3, 4)),
        priority=5,
    )
    data = await render(
        tmp_path,
        template="executive_brief",
        target_pages=1,
        sections=[SectionInput(section=ReportSection.EXECUTIVE_SUMMARY, blocks=(kept, dropped))],
        verification=[verified(f"cl{n}") for n in (1, 2, 3, 4)],
        sources=[cite(1)],
    )
    md = data.report.markdown or ""
    assert data.truncated, "the long block should have been dropped"
    notes = md.split("## Confidence & Verification Notes")[1]
    assert "**Omitted for length.** 3 checked claim(s) are not in this report" in notes
    assert "| verified | 1 |" in notes
    assert not any("refer to claims not in this report" in w for w in data.warnings)
