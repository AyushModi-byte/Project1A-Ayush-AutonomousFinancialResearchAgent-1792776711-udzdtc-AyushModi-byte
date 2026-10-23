"""Shared helpers and fixtures for test_report_generator and its parts (split in P57)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ara.models.enums import ClaimKind, ReportSection
from ara.models.report import DegradationNote
from tests.unit.report_support import (
    FakeClock,
    args,
    fact,
    para,
    sections,
    table,
)
from tools.report_config import load_policy
from tools.report_generator import ReportGeneratorTool
from tools.report_models import ReportGeneratorArgs, ReportGeneratorData, SectionInput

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


# ============================================================================ grounding refusals
def bad(section: ReportSection, *blocks: Any, **over: Any) -> ReportGeneratorArgs:
    return args(sections=[SectionInput(section=section, blocks=blocks)], **over)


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


__all__ = ["GOLDEN", "NOTE", "K", "bad", "long_secs", "policy_with", "render", "tool", "without"]
