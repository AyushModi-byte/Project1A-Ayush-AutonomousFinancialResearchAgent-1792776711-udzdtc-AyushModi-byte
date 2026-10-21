"""The segment comparison of Challenge 4 (P45): invented figures for fictional segments."""

from __future__ import annotations

from typing import Any

from ara.models.enums import ClaimKind
from ara.models.evidence import Evidence
from ara.models.report_blocks import ChartBlock, ParagraphBlock, TableBlock
from tests.unit.conflict_support import make_evidence
from tests.unit.draft_support import draft

# (entity, segment, convention, current label, current, prior label, prior) - revenue then income.
SEGMENTS = (
    ("AMZN", "AWS", "calendar_jan_dec", "FY2025", "FY2024", ("120", "100"), ("40", "30")),
    (
        "MSFT",
        "Intelligent Cloud",
        "fiscal_jul_jun",
        "FY2026",
        "FY2025",
        ("150", "100"),
        ("60", "40"),
    ),
    ("GOOGL", "Google Cloud", "calendar_jan_dec", "FY2025", "FY2024", ("60", "40"), ("12", "4")),
)


def segment_evidence() -> list[Evidence]:
    items: list[Evidence] = []
    n = 1
    for entity, segment, convention, now, before, revenue, income in SEGMENTS:
        for metric, (cur, old) in (("SegmentRevenue", revenue), ("SegmentOperatingIncome", income)):
            for label, value in ((now, cur), (before, old)):
                items.append(
                    make_evidence(
                        f"E{n}",
                        value,
                        entity=entity,
                        metric=metric,
                        period=label,
                        convention=convention,
                        scope=segment,
                        doc_type="10-K",
                        tier=1,
                        accession=f"0000000000-26-{n:06d}",
                    )
                )
                n += 1
    return items


def share(evidence_id: str, text: str) -> Evidence:
    return make_evidence(
        evidence_id,
        None,
        entity=None,
        metric=None,
        period=None,
        kind="textual",
        text=text,
        doc_type="web_page",
        tier=5,
        as_of="2026-10-01T00:00:00",
    )


def node(result: Any, name: str) -> list[Any]:
    return list(next(s for s in result.doc.sections if s.section.value == name).blocks)


def texts(blocks: list[Any]) -> list[str]:
    return [s.text for b in blocks if isinstance(b, ParagraphBlock) for s in b.statements]


async def test_the_segment_table_shows_each_segment_with_engine_growth_and_margin() -> None:
    result, _ = await draft(segment_evidence(), template="comparison")
    table = next(b for b in node(result, "financial_analysis") if isinstance(b, TableBlock))
    rows = {r[0].split(": ")[-1]: r for r in table.rows}
    assert set(rows) == {"AWS", "Intelligent Cloud", "Google Cloud"}
    assert rows["AWS"][5] == "+20.0%"  # 120 against 100
    assert rows["Google Cloud"][7] == "20.0%"  # 12 on 60
    assert rows["Intelligent Cloud"][1] == "proxy"
    assert rows["Intelligent Cloud"][2].startswith("FY2026")
    assert table.calc_ids  # every derived cell comes from a calculation record


async def test_the_report_states_that_fiscal_years_differ_and_azure_is_not_disclosed() -> None:
    result, _ = await draft(segment_evidence(), template="comparison")
    said = " ".join(texts(node(result, "financial_analysis")))
    assert "do not cover the same twelve months" in said
    assert "Azure is NOT separately disclosed" in said


async def test_market_share_is_quoted_with_tier_and_date_never_computed() -> None:
    quote = "Synergy Research reported AWS held 28% market share in the quarter."
    result, _ = await draft([*segment_evidence(), share("E90", quote)], template="comparison")
    said = texts(node(result, "competitive_position"))
    assert any("28% market share" in t and "tier 5" in t for t in said)
    assert any("not in SEC filings" in t for t in said)


async def test_without_a_market_share_source_the_gap_is_disclosed() -> None:
    result, _ = await draft(segment_evidence(), template="comparison")
    said = " ".join(texts(node(result, "competitive_position")))
    assert "No third-party market-share estimate was found" in said


async def test_the_ordering_is_an_interpretation_with_assumptions() -> None:
    result, _ = await draft(segment_evidence(), template="comparison")
    claim = next(c for c in result.claims if c.kind is ClaimKind.INTERPRETATION)
    assert "grew revenue fastest" in claim.text
    assert claim.calc_ids


async def test_a_growth_and_margin_chart_is_cited_to_calculation_records() -> None:
    result, _ = await draft(segment_evidence(), template="comparison")
    chart = next(b for b in node(result, "quantitative_analysis") if isinstance(b, ChartBlock))
    assert len(chart.chart.x_labels) == 3
    assert chart.calc_ids


async def test_one_segment_alone_is_not_a_comparison() -> None:
    result, _ = await draft(segment_evidence()[:4], template="comparison")
    sections = {s.section.value for s in result.doc.sections} if result.doc else set()
    blocks = node(result, "financial_analysis") if "financial_analysis" in sections else []
    assert not any(isinstance(b, TableBlock) and "Cloud segments" in b.title for b in blocks)
