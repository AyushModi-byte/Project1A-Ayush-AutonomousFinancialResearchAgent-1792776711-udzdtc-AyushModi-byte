"""The premise tests of Challenge 5 (P46): growth against struggle claims, with a conflict log."""

from __future__ import annotations

from typing import Any

from agent.draft_config import load_drafter_config
from agent.draft_inquiry_log import build_log, growth_by_key
from ara.models.evidence import Evidence
from ara.models.report_blocks import ParagraphBlock, TableBlock
from tests.unit.conflict_support import make_evidence
from tests.unit.draft_support import bundle_for, draft


def figure(evidence_id: str, metric: str, label: str, value: str) -> Evidence:
    return make_evidence(
        evidence_id, value, entity="ACME", metric=metric, period=label, doc_type="10-K", tier=1
    )


def press(evidence_id: str, body: str, as_of: str) -> Evidence:
    return make_evidence(
        evidence_id,
        None,
        entity="ACME",
        metric=None,
        period=None,
        kind="textual",
        text=body,
        doc_type="web_page",
        tier=5,
        as_of=as_of,
        url=f"https://news.example.test/{evidence_id}",
    )


def growing() -> list[Evidence]:
    return [
        figure("E1", "Revenue", "FY2025", "150"),
        figure("E2", "Revenue", "FY2024", "100"),
        figure("E3", "NetIncome", "FY2025", "30"),
        figure("E4", "NetIncome", "FY2024", "20"),
    ]


MARKET = "Acme shares fell sharply this week as investors questioned the stock valuation."
OPERATING = (
    "Analysts say Acme lost a customer and revenue growth is slowing across its main business."
)


def with_news(*bodies: str) -> list[Evidence]:
    news = [press(f"E{10 + i}", b, f"2026-10-0{i + 1}T00:00:00") for i, b in enumerate(bodies)]
    return [*growing(), *news]


def node(result: Any, name: str) -> list[Any]:
    return list(next(s for s in result.doc.sections if s.section.value == name).blocks)


def texts(blocks: list[Any]) -> list[str]:
    return [s.text for b in blocks if isinstance(b, ParagraphBlock) for s in b.statements]


def table(blocks: list[Any], start: str) -> TableBlock:
    return next(b for b in blocks if isinstance(b, TableBlock) and b.title.startswith(start))


async def test_premise_one_is_tested_from_engine_growth_records() -> None:
    result, _ = await draft(with_news(MARKET), template="investigation")
    blocks = node(result, "financial_analysis")
    rows = {r[0]: r for r in table(blocks, "Premise 1").rows}
    assert rows["Revenue"][2] == "+50.0%"
    assert rows["NetIncome"][2] == "+50.0%"
    assert any("Premise 1 holds on the filings" in t for t in texts(blocks))


async def test_a_market_claim_is_logged_as_untestable_not_as_refuted() -> None:
    result, _ = await draft(with_news(MARKET), template="investigation")
    ledger = table(node(result, "key_developments"), "Premise 2")
    row = ledger.rows[0]
    assert "not testable from filings" in row[4]
    assert "neither support nor refute" in row[5]
    assert "unverified press" in row[5]
    log = table(node(result, "cross_source_findings"), "Conflict log")
    assert "valuation vs operations" in log.rows[0][1]


async def test_an_operating_claim_is_tested_against_the_growth_records() -> None:
    result, _ = await draft(with_news(OPERATING), template="investigation")
    row = table(node(result, "key_developments"), "Premise 2").rows[0]
    assert row[4] == "against the filings"
    assert row[5].startswith("not supported by the filings: every tested measure grew")


async def test_the_conflict_log_says_what_stays_unresolved() -> None:
    result, _ = await draft(with_news(MARKET), template="investigation")
    said = " ".join(texts(node(result, "cross_source_findings")))
    assert "no quantitative conflict" in said
    assert "cannot be settled from filings" in said
    assert "no sentiment score was retrieved" in said


async def test_with_no_struggle_claim_premise_two_is_disclosed_untested() -> None:
    result, _ = await draft(
        with_news("Acme opened a new office in Denver last month."), template="investigation"
    )
    said = " ".join(texts(node(result, "key_developments")))
    assert "no claim could be tested" in said


async def test_the_executive_summary_states_a_verdict_on_each_premise() -> None:
    result, _ = await draft(with_news(MARKET), template="investigation")
    said = " ".join(texts(node(result, "executive_summary")))
    assert "The filings show growth: 2 of 2" in said
    assert "mostly about price, valuation" in said


async def test_the_log_is_built_from_records_alone() -> None:
    evidence = with_news(MARKET, OPERATING)
    held = await bundle_for(evidence)
    cfg = load_drafter_config()
    calcs = {c.calc_id: c for c in held.calculations}
    by_id = {e.evidence_id: e for e in evidence}
    assert growth_by_key(calcs, by_id)
    log = build_log(evidence, calcs, by_id, cfg)
    assert [e.entry_id for e in log] == ["CL-1", "CL-2"]
    assert {e.test for e in log} == {"market", "operating"}
    operating = next(e for e in log if e.test == "operating")
    assert operating.opposing_calcs
    assert operating.opposing_evidence


def scored(evidence_id: str, value: str) -> Evidence:
    return make_evidence(
        evidence_id,
        value,
        entity="ACME",
        metric="SentimentScore",
        period=None,
        kind="sentiment",
        text=f"Acme headline {evidence_id} - scored {value}",
        doc_type="news_article",
        tier=4,
        as_of="2026-10-02T00:00:00",
        url=f"https://news.example.test/{evidence_id}",
    )


async def test_coverage_tone_tests_the_premise_that_the_news_is_negative() -> None:
    evidence = [
        *with_news(MARKET),
        scored("E20", "0.40"),
        scored("E21", "0.30"),
        scored("E22", "0.01"),
    ]
    result, _ = await draft(evidence, template="investigation")
    blocks = node(result, "key_developments")
    row = table(blocks, "Premise 2 - tone").rows[0]
    assert row[:5] == ("3", "+0.24", "2", "1", "0")
    said = " ".join(texts(blocks))
    assert "not supported by the tone of the retrieved coverage" in said
    summary = " ".join(texts(node(result, "executive_summary")))
    assert "0 of 3 scored articles negative" in summary


async def test_mostly_negative_coverage_supports_the_premise() -> None:
    evidence = [
        *with_news(MARKET),
        scored("E20", "-0.40"),
        scored("E21", "-0.30"),
        scored("E22", "0.30"),
    ]
    result, _ = await draft(evidence, template="investigation")
    said = " ".join(texts(node(result, "key_developments")))
    assert "Premise 2 is supported by the tone" in said


async def test_an_aligned_tone_is_stated_with_its_score_and_the_growth() -> None:
    evidence = [*growing(), scored("E20", "0.40"), scored("E21", "0.50"), scored("E22", "0.60")]
    result, _ = await draft(evidence, template="investigation")
    said = " ".join(texts(node(result, "cross_source_findings")))
    assert "news sentiment is positive (over 3 items)" in said
    assert "rose 50.0%" in said
    assert "the two point the same way" in said


async def test_a_neutral_tone_is_stated_as_not_comparable() -> None:
    evidence = [*growing(), scored("E20", "0.10"), scored("E21", "0.20"), scored("E22", "0.15")]
    result, _ = await draft(evidence, template="investigation")
    said = " ".join(texts(node(result, "cross_source_findings")))
    assert "news sentiment is neutral (over 3 items)" in said
    assert "cannot be compared in direction" in said


async def test_a_missing_earnings_call_is_disclosed_as_open() -> None:
    result, _ = await draft(with_news(MARKET), template="investigation")
    said = " ".join(texts(node(result, "cross_source_findings")))
    assert "no earnings-call content was retrieved" in said
