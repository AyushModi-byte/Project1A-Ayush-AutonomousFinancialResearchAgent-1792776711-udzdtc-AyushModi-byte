"""Builders for the ``report_generator`` tests (P17): a synthetic, fully verified report.

Everything here is invented test data (a fictional "Acme Corp"); nothing is a real figure.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from ara.models.enums import CalcType, ClaimKind, ReportSection, Unit, Verdict
from ara.models.primitives import Quantity
from ara.models.report import Citation, VerifResult
from ara.models.report_blocks import (
    ChartBlock,
    ChartSeries,
    ChartSpec,
    ParagraphBlock,
    Statement,
    TableBlock,
)
from ara.models.synthesis import CalcRecord
from tools.report_models import ReportGeneratorArgs, SectionInput

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
K = ClaimKind


class FakeClock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def cite(n: int, *, tier: int = 1, title: str | None = None) -> Citation:
    return Citation(
        marker=f"[E{n}]",
        evidence_id=f"E{n}",
        source_type="10-K" if tier == 1 else "web_page",
        title=title or f"Acme Corp annual report, extract {n}",
        url=f"https://www.sec.gov/Archives/acme/{n}.htm"
        if tier == 1
        else f"https://example.com/{n}",
        accession=f"0000000000-25-00000{n}" if tier == 1 else None,
        published_at=datetime(2025, 7, 30, tzinfo=UTC),
        retrieved_at=NOW,
        tier=tier,
    )


def calc(n: int = 1, *, evidence: str = "E1") -> CalcRecord:
    return CalcRecord(
        calc_id=f"C{n}",
        calc_type=CalcType.GROWTH_YOY,
        inputs={"current": Quantity(value=Decimal(110), unit=Unit.RATIO)},
        input_evidence_ids=(evidence,),
        formula="current / prior - 1",
        result=Quantity(value=Decimal("0.10"), unit=Unit.RATIO),
        input_evidence={"current": evidence},
    )


def fact(text: str = "Acme reported revenue of 110 in FY2025.", *ids: str, **kw: Any) -> Statement:
    return Statement(text=text, kind=K.FACT, evidence_ids=ids or ("E1",), **kw)


def calc_stmt(text: str = "Revenue grew 10% year on year.", *ids: str) -> Statement:
    return Statement(text=text, kind=K.CALCULATION, calc_ids=ids or ("C1",))


def para(*statements: Statement, priority: int = 3) -> ParagraphBlock:
    return ParagraphBlock(statements=statements or (fact(),), priority=priority)


def table(
    title: str = "Revenue by year", *, priority: int = 3, ids: tuple[str, ...] = ("E1",)
) -> TableBlock:
    return TableBlock(
        title=title,
        columns=("Year", "Revenue"),
        rows=(("FY2024", "100"), ("FY2025", "110")),
        evidence_ids=ids,
        priority=priority,
    )


def chart(title: str = "Revenue", *, kind: str = "bar", priority: int = 4) -> ChartBlock:
    return ChartBlock(
        chart=ChartSpec(
            kind=kind,  # type: ignore[arg-type]
            title=title,
            x_labels=("FY2024", "FY2025"),
            series=(ChartSeries(name="Revenue", values=(Decimal(100), Decimal(110))),),
            y_label="USD m",
        ),
        evidence_ids=("E1",),
        priority=priority,
    )


def section_blocks(section: ReportSection) -> list[Any]:
    """Plausible blocks for any content section; the outlook gets assumption-bearing analysis."""
    name = section.value.replace("_", " ")
    if section is ReportSection.OUTLOOK_SCENARIOS:
        return [
            para(
                Statement(
                    text="If growth held at the FY2025 rate, FY2026 revenue would be 121.",
                    kind=K.INTERPRETATION,
                    calc_ids=("C1",),
                    assumptions=("growth stays at 10%", "no change in scope"),
                )
            )
        ]
    claim_id = "cl1" if section is ReportSection.EXECUTIVE_SUMMARY else None
    return [
        para(fact(f"The {name} is supported by the filing.", "E1", "E2", claim_id=claim_id)),
        table(f"{name} data"),
    ]


CONTENT_SECTIONS = [
    s
    for s in ReportSection
    if s
    not in {
        ReportSection.DATA_LIMITATIONS,
        ReportSection.SOURCES,
        ReportSection.CONFIDENCE_AND_VERIFICATION,
    }
]


def sections(*which: ReportSection) -> list[SectionInput]:
    return [
        SectionInput(section=s, blocks=tuple(section_blocks(s)))
        for s in (which or CONTENT_SECTIONS)
    ]


def args(template: str = "full_report", **over: Any) -> ReportGeneratorArgs:
    base: dict[str, Any] = {
        "template": template,
        "title": "Acme Corp research report",
        "sections": sections(),
        "sources": [cite(1), cite(2, tier=4)],
        "calculations": [calc()],
        "report_id": "rep_test0001",
    }
    base.update(over)
    return ReportGeneratorArgs.model_validate(base)


def verified(claim_id: str) -> VerifResult:
    return VerifResult(claim_id=claim_id, verdict=Verdict.VERIFIED, confidence=0.9)
