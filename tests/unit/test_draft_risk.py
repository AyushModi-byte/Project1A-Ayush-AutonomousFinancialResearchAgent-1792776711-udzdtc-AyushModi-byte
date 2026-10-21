"""The risk register of a risk assessment (P44): invented data about a fictional company."""

from __future__ import annotations

from typing import Any

from ara.models.evidence import Evidence
from ara.models.report_blocks import ParagraphBlock, TableBlock
from tests.unit.conflict_support import make_evidence
from tests.unit.draft_support import draft

DEBT = (
    "We have substantial debt and may be unable to refinance it on acceptable terms, which "
    "could harm our liquidity. Our credit agreements restrict how we may use cash."
)
SUPPLY = (
    "Our suppliers may fail to deliver components on schedule, and production at our factory "
    "could be delayed. Delays would reduce deliveries."
)
RULES = (
    "Changes in government regulation and emission rules could adversely affect our products. "
    "Compliance is costly."
)


def filing(evidence_id: str, body: str) -> Evidence:
    return make_evidence(
        evidence_id,
        None,
        entity="ACME",
        metric=None,
        period=None,
        kind="textual",
        text=body,
        doc_type="10-K",
        scope="risk_factors",
        tier=1,
        as_of=f"2026-02-0{evidence_id[1:]}T00:00:00",
        url=f"https://example.test/{evidence_id}",
    )


def news(evidence_id: str, body: str, as_of: str) -> Evidence:
    return make_evidence(
        evidence_id,
        None,
        entity="ACME",
        metric=None,
        period=None,
        kind="textual",
        text=body,
        doc_type="web_page",
        tier=4,
        as_of=as_of,
        url=f"https://example.test/{evidence_id}",
    )


def balance(evidence_id: str, metric: str, value: str) -> Evidence:
    return make_evidence(evidence_id, value, entity="ACME", metric=metric, period="FY2025")


def run_evidence(*, with_balance: bool = True) -> list[Evidence]:
    items = [
        filing("E1", DEBT),
        filing("E2", SUPPLY),
        filing("E3", RULES),
        news(
            "E4",
            "Acme faces fresh scrutiny: suppliers failed to deliver components and its factory "
            "production slowed, a risk analysts flag.",
            "2026-09-30T00:00:00",
        ),
        news(
            "E5",
            "A cyberattack on a payment processor raised the risk of outages for Acme dealers.",
            "2026-10-05T00:00:00",
        ),
    ]
    if with_balance:
        items += [
            balance("E6", "TotalCurrentAssets", "200"),
            balance("E7", "TotalCurrentLiabilities", "100"),
        ]
    return items


def blocks_of(result: Any) -> list[Any]:
    node = next(s for s in result.doc.sections if s.section.value == "risk_assessment")
    return list(node.blocks)


def statements(blocks: list[Any]) -> list[str]:
    return [s.text for b in blocks if isinstance(b, ParagraphBlock) for s in b.statements]


def table(blocks: list[Any], start: str) -> TableBlock:
    return next(b for b in blocks if isinstance(b, TableBlock) and b.title.startswith(start))


async def test_each_filing_risk_factor_is_registered_with_a_category_and_its_citation() -> None:
    result, _ = await draft(run_evidence(), template="risk_assessment")
    register = table(blocks_of(result), "Risk register")
    by_id = {row[0]: row for row in register.rows}
    assert len(register.rows) == 3
    assert by_id["R1"][1] == "Financial"
    assert by_id["R2"][1] == "Operational"
    assert by_id["R3"][1] == "Regulatory"
    assert "[E2]" in by_id["R2"][2]
    assert {"E1", "E2", "E3"} <= set(register.evidence_ids)


async def test_severity_is_qualitative_and_follows_the_stated_rule() -> None:
    result, _ = await draft(run_evidence(), template="risk_assessment")
    register = table(blocks_of(result), "Risk register")
    severity = {row[0]: row[5] for row in register.rows}
    assert severity["R1"].startswith("Moderate")  # a liquidity indicator, no news
    assert severity["R2"].startswith("Moderate")  # one dated news item, no indicator
    assert severity["R3"].startswith("Disclosed")  # nothing but the filing
    assert "No probability is estimated" in (register.note or "")


async def test_indicators_come_from_calculation_records() -> None:
    result, _ = await draft(run_evidence(), template="risk_assessment")
    indicators = table(blocks_of(result), "Quantified risk indicators")
    assert indicators.calc_ids
    assert any(row[0] == "Current ratio" and row[3].startswith("200") for row in indicators.rows)
    register = table(blocks_of(result), "Risk register")
    assert any("Current ratio" in row[3] and "[C" in row[3] for row in register.rows)


async def test_without_statements_the_absence_of_quantification_is_disclosed() -> None:
    result, _ = await draft(run_evidence(with_balance=False), template="risk_assessment")
    said = statements(blocks_of(result))
    assert any("no leverage, liquidity or margin indicator is quantified" in s for s in said)


async def test_news_that_matches_no_filing_heading_is_an_emerging_risk_with_its_date() -> None:
    result, _ = await draft(run_evidence(), template="risk_assessment")
    said = statements(blocks_of(result))
    emerging = [s for s in said if s.startswith("Emerging risk")]
    assert len(emerging) == 1
    assert "2026-10-05" in emerging[0]
    assert "cyberattack" in emerging[0]


async def test_the_mapping_method_and_its_limits_are_stated() -> None:
    result, _ = await draft(run_evidence(), template="risk_assessment")
    said = statements(blocks_of(result))
    assert any("3 risk factors were retrieved" in s and "lexical" in s for s in said)
    assert any(s.startswith("Severity ratings") for s in said)


async def test_the_heat_map_counts_the_register_rows() -> None:
    result, _ = await draft(run_evidence(), template="risk_assessment")
    heat = table(blocks_of(result), "Heat map")
    assert heat.columns == ("Category", "Elevated", "Moderate", "Disclosed")
    assert sum(int(c) for row in heat.rows for c in row[1:]) == 3


async def test_with_no_filing_text_the_gap_is_disclosed_and_no_register_is_invented() -> None:
    items = [i for i in run_evidence() if i.source.doc_type.value != "10-K"]
    result, _ = await draft(items, template="risk_assessment")
    blocks = blocks_of(result)
    assert not [b for b in blocks if isinstance(b, TableBlock) and "register" in b.title]
    assert any("No risk factor text from a filing was retrieved" in s for s in statements(blocks))


async def test_other_templates_get_no_register() -> None:
    result, _ = await draft(run_evidence(), template="full_report")
    assert result.doc is not None
    sections = {s.section.value for s in result.doc.sections}
    if "risk_assessment" in sections:
        assert not [
            b
            for b in blocks_of(result)
            if isinstance(b, TableBlock) and b.title.startswith("Risk register")
        ]


async def test_an_emerging_risk_quotes_the_headline_without_the_scorers_suffix() -> None:
    items = run_evidence()
    items[4] = news(
        "E5",
        "A cyberattack on a payment processor raised the risk of outages - neutral "
        "(score +23.50, finbert, scored on title+snippet)",
        "2026-10-05T00:00:00",
    )
    result, _ = await draft(items, template="risk_assessment")
    emerging = [s for s in statements(blocks_of(result)) if s.startswith("Emerging risk")]
    assert emerging
    assert "finbert" not in emerging[0]
    assert emerging[0].endswith("outages")
