"""Cross-company themes read from recalled memory (P48): shared themes, divergence, freshness."""

from __future__ import annotations

from typing import Any

from agent.draft_config import load_drafter_config
from agent.drafter import Drafter, DraftInputs
from ara.models.enums import EntityKind
from ara.models.evidence import Evidence
from ara.models.primitives import EntityRef
from ara.models.report_blocks import ParagraphBlock, TableBlock
from tests.unit.conflict_support import make_evidence
from tests.unit.draft_support import NOW, bundle_for, with_tool
from tools.report_config import load_policy, load_template

COMPANIES = tuple(
    EntityRef(name=f"{n} CORP", kind=EntityKind.COMPANY, ticker=t, cik=f"000000000{i}")
    for i, (n, t) in enumerate((("ACME", "ACME"), ("BOLT", "BOLT"), ("CRUX", "CRUX")), start=1)
)
REGULATION = (
    "We are subject to extensive regulation, and a government investigation could limit how we "
    "operate our business."
)
AI_UP = (
    "Strong demand for artificial intelligence services is accelerating growth across our "
    "platform offerings."
)
AI_DOWN = (
    "Our significant investments in artificial intelligence may not achieve expected returns and "
    "are uncertain."
)
COMPETITION = "We face intense competition from companies that compete with every product we sell."


def recalled(
    evidence_id: str, ticker: str, text: str, as_of: str = "2026-07-29", doc_type: str = "10-K"
) -> Evidence:
    """A passage as the memory extractor emits it: textual, from the memory tool, with its date."""
    item = make_evidence(
        evidence_id,
        None,
        entity=ticker,
        metric=None,
        period=None,
        kind="textual",
        text=text,
        doc_type=doc_type,
        tier=1,
        as_of=f"{as_of}T00:00:00",
        url=f"https://sec.example.test/{evidence_id}",
    )
    return with_tool(item, "vector_db_search")


async def drafted(evidence: list[Evidence]) -> Any:
    held = await bundle_for(evidence)
    inputs = DraftInputs(
        report_id="rep_test",
        now=NOW,
        template=load_template("sector_thematic"),
        policy=load_policy(),
        entities=COMPANIES,
        evidence=tuple(evidence),
        calculations=held.calculations,
        bundle=held,
        confidence=held.confidence,
        degradation=None,
    )
    return Drafter(load_drafter_config()).draft(inputs)


def section(result: Any, name: str) -> list[Any]:
    return list(next(s for s in result.doc.sections if s.section.value == name).blocks)


def texts(blocks: list[Any]) -> list[str]:
    return [s.text for b in blocks if isinstance(b, ParagraphBlock) for s in b.statements]


async def test_a_risk_two_companies_share_is_a_theme_and_each_company_is_quoted() -> None:
    result = await drafted([recalled("E1", "ACME", REGULATION), recalled("E2", "BOLT", REGULATION)])
    said = texts(section(result, "risk_assessment"))
    assert any("Acme" in t and "Bolt" in t and "regulation and legal exposure" in t for t in said)
    assert any(t.startswith("Acme Corp (10-K, 2026-07-29)") and "investigation" in t for t in said)
    assert any(t.startswith("Bolt Corp (10-K, 2026-07-29)") for t in said)


async def test_a_risk_only_one_company_raises_is_not_a_theme() -> None:
    result = await drafted(
        [recalled("E1", "ACME", REGULATION), recalled("E2", "BOLT", COMPETITION)]
    )
    said = texts(section(result, "risk_assessment"))
    assert not any("regulation and legal exposure" in t for t in said)
    assert not any("competition as a cross-cutting" in t for t in said)


async def test_an_opportunity_goes_to_competitive_position() -> None:
    result = await drafted([recalled("E1", "ACME", AI_UP), recalled("E2", "CRUX", AI_UP)])
    said = texts(section(result, "competitive_position"))
    assert any("artificial intelligence" in t and "opportunity" in t for t in said)


async def test_companies_leaning_opposite_ways_are_reported_as_a_divergence() -> None:
    result = await drafted([recalled("E1", "ACME", AI_UP), recalled("E2", "BOLT", AI_DOWN)])
    said = texts(section(result, "cross_source_findings"))
    assert any(
        "Acme" in t and "upside" in t and "Bolt" in t and "downside" in t and "do not agree" in t
        for t in said
    )


async def test_no_divergence_is_stated_as_an_uncertainty_not_as_agreement() -> None:
    result = await drafted([recalled("E1", "ACME", REGULATION), recalled("E2", "BOLT", REGULATION)])
    said = texts(section(result, "cross_source_findings"))
    assert any("found no divergence" in t and "does not show" in t for t in said)


async def test_the_freshness_table_counts_findings_older_than_the_limit() -> None:
    result = await drafted(
        [
            recalled("E1", "ACME", REGULATION, as_of="2026-09-01"),
            recalled("E2", "BOLT", REGULATION, as_of="2026-01-15"),
        ]
    )
    table = next(
        b
        for b in section(result, "quantitative_analysis")
        if isinstance(b, TableBlock) and b.title.startswith("What memory supplied")
    )
    rows = {r[0]: r for r in table.rows}
    assert rows["Acme Corp"][3] == "2026-09-01"
    assert rows["Acme Corp"][5] == "0"
    assert rows["Bolt Corp"][3] == "2026-01-15"
    assert rows["Bolt Corp"][5] == "1"


async def test_the_summary_names_the_shared_themes_and_the_companies() -> None:
    result = await drafted([recalled("E1", "ACME", REGULATION), recalled("E2", "CRUX", REGULATION)])
    said = texts(section(result, "executive_summary"))
    assert any("Regulation and legal exposure is a shared risk" in t and "Crux" in t for t in said)


async def test_passages_not_from_memory_are_not_read_for_themes() -> None:
    web = with_tool(recalled("E1", "ACME", REGULATION), "web_search")
    result = await drafted([web, recalled("E2", "BOLT", REGULATION)])
    said = texts(section(result, "risk_assessment"))
    assert not any("regulation and legal exposure" in t for t in said)


async def test_a_matrix_lists_each_shared_theme_with_its_companies_and_lean() -> None:
    result = await drafted([recalled("E1", "ACME", AI_UP), recalled("E2", "BOLT", AI_DOWN)])
    matrix = next(
        b
        for b in section(result, "cross_source_findings")
        if isinstance(b, TableBlock) and b.title.startswith("Themes shared")
    )
    row = matrix.rows[0]
    assert "artificial intelligence" in row[0]
    assert row[2] == "Acme Corp, Bolt Corp"
    assert "Acme Corp: upside" in row[4]
    assert "Bolt Corp: downside" in row[4]


async def test_a_company_with_only_profile_facts_is_named_as_supporting_no_theme() -> None:
    profile = recalled("E3", "CRUX", "CRUX headquarters: 1 Crux Way", doc_type="company_profile")
    result = await drafted(
        [recalled("E1", "ACME", REGULATION), recalled("E2", "BOLT", REGULATION), profile]
    )
    said = texts(section(result, "cross_source_findings"))
    assert any("only profile facts" in t and "Crux" in t for t in said)
