"""The earnings sections of the drafter (P43): invented data about a fictional company."""

from __future__ import annotations

from datetime import date
from typing import Any

from ara.models.enums import FiscalConvention
from ara.models.evidence import Evidence
from ara.models.primitives import Period
from ara.models.report_blocks import ParagraphBlock, TableBlock
from tests.unit.conflict_support import make_evidence
from tests.unit.draft_support import draft

RELEASE = (
    "Acme reports third quarter results. Acme posted quarterly revenue of $109.0 billion. "
    "“Our strongest June quarter ever,” said Dana Roe, Acme's CEO. "
    "This press release contains forward-looking statements, and Acme expects to pay a dividend."
)
PRESS = (
    "Acme beat estimates. EPS of $2.02 was ahead of the $1.89 EPS analysts were anticipating. "
    "Shares fell."
)


def quarter(label: str, start: date, end: date) -> Period:
    return Period(
        start=start,
        end=end,
        fiscal_label=label,
        convention=FiscalConvention.FISCAL_52_53_WEEK,
    )


def figure(evidence_id: str, value: str, period: Period, **kw: Any) -> Evidence:
    item = make_evidence(evidence_id, value, entity="ACME", metric="Revenue", period="FY2023", **kw)
    return item.model_copy(update={"period": period})


def text(evidence_id: str, body: str, doc_type: str, tier: int, as_of: str) -> Evidence:
    return make_evidence(
        evidence_id,
        None,
        entity="ACME",
        metric=None,
        period=None,
        kind="textual",
        text=body,
        doc_type=doc_type,
        tier=tier,
        as_of=as_of,
        url=f"https://example.test/{evidence_id}",
    )


def run_evidence(*, with_press: bool = True, with_quarters: bool = True) -> list[Evidence]:
    items: list[Evidence] = []
    if with_quarters:
        items.append(
            figure("E1", "109000000000", quarter("FY2026Q3", date(2026, 3, 29), date(2026, 6, 27)))
        )
        items.append(
            figure("E2", "94000000000", quarter("FY2025Q3", date(2025, 3, 30), date(2025, 6, 28)))
        )
    items.append(text("E3", RELEASE, "earnings_release", 3, "2026-07-30T00:00:00"))
    if with_press:
        items.append(text("E4", PRESS, "web_page", 4, "2026-07-31T00:00:00"))
    return items


def blocks_of(result: Any, section: str) -> list[Any]:
    node = next(s for s in result.doc.sections if s.section.value == section)
    return list(node.blocks)


def statements(blocks: list[Any]) -> list[str]:
    return [s.text for b in blocks if isinstance(b, ParagraphBlock) for s in b.statements]


async def test_the_latest_quarter_is_shown_against_the_same_quarter_a_year_earlier() -> None:
    result, _ = await draft(run_evidence(), template="earnings_analysis")
    table = next(b for b in blocks_of(result, "financial_analysis") if isinstance(b, TableBlock))
    assert "FY2026Q3" in table.title
    assert "FY2025Q3" in table.title
    assert table.columns == ("Metric", "FY2026Q3", "FY2025Q3", "Year over year")
    assert table.rows[0][3].startswith("+16.0")  # 109 / 94 - 1, from the calculation engine
    assert table.calc_ids


async def test_consensus_is_quoted_with_its_source_and_never_turned_into_a_beat_percentage() -> (
    None
):
    result, _ = await draft(run_evidence(), template="earnings_analysis")
    said = statements(blocks_of(result, "financial_analysis"))
    assert any("“" in s and "$1.89 EPS analysts" in s and "tier 4" in s for s in said)
    assert any("states no beat or miss percentage of its own" in s for s in said)


async def test_without_press_coverage_the_absence_of_consensus_is_disclosed() -> None:
    result, _ = await draft(run_evidence(with_press=False), template="earnings_analysis")
    said = statements(blocks_of(result, "financial_analysis"))
    assert any("No consensus estimate for FY2026Q3 was found" in s for s in said)


async def test_press_outside_the_window_after_the_quarter_is_not_its_consensus() -> None:
    late = text("E4", PRESS, "web_page", 4, "2026-12-30T00:00:00")
    items = [*run_evidence(with_press=False), late]
    result, _ = await draft(items, template="earnings_analysis")
    said = statements(blocks_of(result, "financial_analysis"))
    assert not any("$1.89" in s for s in said)


async def test_a_release_standing_in_for_the_call_is_disclosed() -> None:
    result, _ = await draft(run_evidence(), template="earnings_analysis")
    said = statements(blocks_of(result, "key_developments"))
    assert any("No forward guidance appears" in s for s in said)
    assert any("said Dana Roe" in s for s in said)
    assert any("transcript was not retrieved" in s for s in said)


async def test_other_templates_get_no_earnings_blocks() -> None:
    result, _ = await draft(run_evidence(), template="full_report")
    said = statements(blocks_of(result, "key_developments"))
    assert not any("No forward guidance appears" in s for s in said)


async def test_without_quarterly_figures_the_gap_is_disclosed() -> None:
    result, _ = await draft(run_evidence(with_quarters=False), template="earnings_analysis")
    said = statements(blocks_of(result, "financial_analysis"))
    assert any("No quarterly figures for the latest reported quarter" in s for s in said)


async def test_undated_press_that_names_the_quarter_counts_and_other_quarters_do_not() -> None:
    named = text(
        "E4",
        "Acme posted revenue of $109.4 billion for the quarter ended June 2026, "
        "surpassing the Zacks Consensus Estimate by 0.6%.",
        "web_page",
        4,
        "2026-12-30T00:00:00",
    )
    other = text(
        "E5",
        "Acme posted revenue of $111.2 billion for the quarter ended March 2026, "
        "surpassing the Consensus Estimate by 1.5%.",
        "web_page",
        4,
        "2026-12-30T00:00:00",
    )
    result, _ = await draft(
        [*run_evidence(with_press=False), named, other], template="earnings_analysis"
    )
    said = " ".join(statements(blocks_of(result, "financial_analysis")))
    assert "quarter ended June 2026" in said
    assert "quarter ended March 2026" not in said


async def test_a_quotation_is_wrapped_in_one_pair_of_marks() -> None:
    result, _ = await draft(run_evidence(), template="earnings_analysis")
    quote = next(s for s in statements(blocks_of(result, "key_developments")) if "said Dana" in s)
    assert quote.count("“") == 1
    assert quote.count("”") == 1
