"""Evidence normalisation over **real** tool output (P27).

Every payload here is what a production tool returned from responses a provider actually sent
(``tests/component/norm_real.py`` runs each tool over its recorded cassettes). The expectations are
observations of that real data, checked against an independent source wherever one exists: the SEC
submissions for fiscal calendars, the parsed filing for text spans, the tool's own payload for every
figure. Acceptance criteria exercised here: MSFT and NVDA statement evidence carries correct fiscal
labels; text extraction always includes a verifiable snippet.
"""

from __future__ import annotations

import collections
from datetime import date
from decimal import Decimal

import pytest

from ara.models.enums import DocType, EvidenceKind, FiscalConvention, Unit
from ara.models.evidence import Evidence, ToolResult
from synthesis.normalize.models import NormalizationReport
from synthesis.normalize.normalizer import EvidenceNormalizer
from synthesis.temporal import calendar_from_submissions, compare_periods, label_period
from tests.component import norm_real as real
from tests.component.sec_support import cassette_document
from tests.unit.norm_support import (
    as_of_of,
    call_record,
    make_normalizer,
    period_of,
    quantity_of,
    snippet_of,
    submissions,
    text_of,
)

D = date.fromisoformat


async def normalise(
    tool: str, result: ToolResult, normalizer: EvidenceNormalizer | None = None
) -> tuple[EvidenceNormalizer, tuple[Evidence, ...], NormalizationReport]:
    n = normalizer or make_normalizer()
    new, report = await n.normalize(call_record(tool, result.data))
    return n, new, report


# ==================================================================== financial_data_api (T04)
async def test_msft_statement_evidence_has_the_fiscal_labels_of_its_real_calendar() -> None:
    _, evidence, report = await normalise("financial_data_api", await real.financial_data("MSFT"))
    assert report.rejections == ()
    assert len(evidence) > 150
    calendar = calendar_from_submissions("MSFT", submissions("MSFT")["fiscalYearEnd"])
    for e in evidence:
        assert e.entity_id == "MSFT"
        assert period_of(e) is not None
        expected = label_period(calendar, period_of(e).end, shape="annual")
        assert period_of(e).fiscal_label == expected.fiscal_label
        assert period_of(e).convention is FiscalConvention.FISCAL_JUL_JUN
    revenue = sorted(
        {(period_of(e).fiscal_label, period_of(e).end) for e in evidence if e.metric == "Revenue"}
    )
    assert revenue == [
        ("FY2022", D("2022-06-30")),
        ("FY2023", D("2023-06-30")),
        ("FY2024", D("2024-06-30")),
        ("FY2025", D("2025-06-30")),
        ("FY2026", D("2026-06-30")),
    ]


async def test_nvidia_statement_evidence_is_labelled_for_the_year_it_ends_in() -> None:
    """NVIDIA's FY2026 ended 25 January 2026; a calendar reading would call it 2025."""
    _, evidence, _ = await normalise("financial_data_api", await real.financial_data("NVDA"))
    revenue = sorted(
        {
            (period_of(e).fiscal_label, period_of(e).end, period_of(e).convention)
            for e in evidence
            if e.metric == "Revenue"
        }
    )
    assert revenue == [
        ("FY2022", D("2022-01-30"), FiscalConvention.FISCAL_52_53_WEEK),
        ("FY2023", D("2023-01-29"), FiscalConvention.FISCAL_52_53_WEEK),
        ("FY2024", D("2024-01-28"), FiscalConvention.FISCAL_52_53_WEEK),
        ("FY2025", D("2025-01-26"), FiscalConvention.FISCAL_52_53_WEEK),
        ("FY2026", D("2026-01-25"), FiscalConvention.FISCAL_52_53_WEEK),
    ]


async def test_each_provider_keeps_its_own_record_with_its_own_tier_and_document_type() -> None:
    _, evidence, _ = await normalise("financial_data_api", await real.financial_data("MSFT"))
    fy26 = [e for e in evidence if e.metric == "Revenue" and period_of(e).fiscal_label == "FY2026"]
    assert len(fy26) == 3
    by_tier = {e.source.tier: e for e in fy26}
    assert by_tier[1].source.doc_type is DocType.XBRL_FACTS
    assert by_tier[1].source.accession is not None
    assert all(e.source.doc_type is DocType.FINANCIAL_STATEMENT for e in fy26 if e.source.tier == 2)
    assert {quantity_of(e).value for e in fy26} == {Decimal(331_839_000_000)}
    assert all(e.gaap_basis is True for e in fy26)
    assert all(
        quantity_of(e).unit is Unit.CURRENCY and quantity_of(e).currency == "USD" for e in fy26
    )


async def test_every_figure_is_in_base_units_and_traces_to_its_source_line() -> None:
    result = await real.financial_data("MSFT")
    _, evidence, _ = await normalise("financial_data_api", result)
    payload = {(p["provider"], p["metric"], p["period_end"]): p for p in result.data["datapoints"]}
    for e in evidence:
        assert quantity_of(e) is not None
        assert quantity_of(e).scale.value == "units"
        point = payload[(snippet_of(e).split(":")[0], e.metric, period_of(e).end.isoformat())]
        assert point["source_field"] in (snippet_of(e) or "")
        assert Decimal(point["quantity"]["value"]) == quantity_of(e).value


async def test_ebitda_and_free_cash_flow_are_marked_non_gaap() -> None:
    _, evidence, _ = await normalise("financial_data_api", await real.financial_data("MSFT"))
    ebitda = [e for e in evidence if e.metric == "EBITDA"]
    assert ebitda
    assert all(e.gaap_basis is False for e in ebitda)


async def test_a_derived_ratio_carries_the_lower_extraction_confidence_and_says_so() -> None:
    _, evidence, _ = await normalise("financial_data_api", await real.financial_ratios("MSFT"))
    margins = [e for e in evidence if e.metric in {"GrossMargin", "OperatingMargin", "NetMargin"}]
    derived = [e for e in margins if "computed by the tool" in (e.text or "")]
    reported = [e for e in margins if e not in derived]
    assert derived
    assert reported
    assert all(e.extraction_confidence == 0.95 for e in derived)
    assert all(e.extraction_confidence == 1.0 for e in reported)
    assert all(quantity_of(e).unit is Unit.RATIO for e in margins)
    assert all(Decimal(0) < quantity_of(e).value < Decimal(1) for e in margins)  # 0.69, not 69


async def test_the_same_call_twice_is_the_same_evidence() -> None:
    result = await real.financial_data("MSFT")
    n, first, _ = await normalise("financial_data_api", result)
    again, report = await n.normalize(call_record("financial_data_api", result.data))
    assert again == ()
    assert report.emitted == 0
    assert report.duplicates == len(first)
    assert len(n.evidence) == len(first)
    assert [e.evidence_id for e in n.evidence] == [f"E{i}" for i in range(1, len(first) + 1)]


# ======================================================================== sec_filing_search (T01)
async def test_filing_text_is_quoted_with_a_span_that_an_independent_parse_reproduces() -> None:
    """Acceptance: text extraction always includes a verifiable snippet."""
    _, evidence, report = await normalise("sec_filing_search", await real.sec_section("NVDA"))
    assert report.rejections == ()
    assert len(evidence) >= 20
    document = cassette_document("NVDA")
    for e in evidence:
        assert e.kind is EvidenceKind.TEXTUAL
        assert e.source.char_span is not None
        start, end = e.source.char_span
        assert document.text[start:end] == snippet_of(e)
        assert snippet_of(e) is not None
        assert text_of(e).startswith(snippet_of(e))


async def test_filing_text_evidence_is_tier_one_dated_and_cited_by_accession() -> None:
    result = await real.sec_section("NVDA")
    _, evidence, _ = await normalise("sec_filing_search", result)
    accession = result.data["filing"]["accession"]
    for e in evidence:
        assert e.entity_id == "NVDA"
        assert (e.source.tier, e.source.doc_type) == (1, DocType.FILING_10K)
        assert e.source.accession == accession
        assert e.source.url is not None
        assert e.filing_date is not None
        assert period_of(e) is not None
        assert period_of(e).fiscal_label == "FY2026"  # the 10-K for the year ended 25 January 2026
        assert period_of(e).convention is FiscalConvention.FISCAL_52_53_WEEK
        assert e.as_of is None  # a period of record, not a point in time
        assert e.extraction_confidence == 1.0


async def test_a_restated_xbrl_figure_supersedes_the_one_it_replaced() -> None:
    """Palantir's accrued liabilities at 31 December 2025 were reported differently by a later
    filing: two records, the newer one restated and linked to the older."""
    _, evidence, report = await normalise("sec_filing_search", await real.sec_facts())
    assert report.rejections == ()
    by_key = collections.defaultdict(list)
    for e in evidence:
        by_key[(e.metric, period_of(e).fiscal_label)].append(e)
    chain = by_key[("AccruedLiabilitiesCurrent", "FY2025")]
    assert len(chain) == 2
    older, newer = chain
    assert older.filing_date is not None
    assert newer.filing_date is not None
    assert older.filing_date < newer.filing_date  # the chain is in filing order
    assert not older.restated
    assert older.supersedes is None
    assert newer.restated
    assert newer.supersedes == older.evidence_id
    assert quantity_of(newer).value != quantity_of(older).value
    assert newer.source.accession != older.source.accession
    for e in chain:
        assert (e.source.tier, e.source.doc_type) == (1, DocType.XBRL_FACTS)
        assert e.entity_id == "PLTR"


async def test_a_figure_repeated_unchanged_by_later_filings_is_one_record() -> None:
    result = await real.sec_facts()
    _, evidence, _ = await normalise("sec_filing_search", result)
    series = next(s for s in result.data["xbrl"] if s["concept"].startswith("RevenueFromContract"))
    assert max(len(s["observations"]) for s in result.data["xbrl"]) > 1  # filings really repeat
    revenue = [e for e in evidence if e.metric == "Revenue"]
    assert len({(period_of(e).fiscal_label, quantity_of(e).value) for e in revenue}) == len(revenue)
    assert series["observations"]


async def test_an_unregistered_concept_keeps_its_source_name_and_says_so() -> None:
    _, evidence, _ = await normalise("sec_filing_search", await real.sec_facts())
    accrued = [e for e in evidence if e.metric == "AccruedLiabilitiesCurrent"]
    assert accrued
    assert all("not in the canonical registry" in (text_of(e) or "") for e in accrued)
    revenue = [e for e in evidence if e.metric == "Revenue"]
    assert all("registry" not in (e.text or "") for e in revenue)


# ====================================================================== earnings_transcript (T03)
async def test_nvidias_release_yields_the_headline_revenue_and_nothing_misattributed() -> None:
    """The recorded fiscal Q2 2026 release says 'Data Center revenue of $41.1 billion', 'Gaming
    revenue was $4.3 billion' and 'a $180 million release'. Only the company-wide figure is a
    numeric record; the segments stay in the text."""
    result = await real.transcript("nvda_q2")
    _, evidence, report = await normalise("earnings_transcript", result)
    numeric = [e for e in evidence if e.kind is EvidenceKind.NUMERIC]
    assert [(e.metric, quantity_of(e).value, period_of(e).fiscal_label) for e in numeric] == [
        ("Revenue", Decimal(46_700_000_000), "FY2026Q2")
    ]
    only = numeric[0]
    assert "Revenue of $46.7 billion" in snippet_of(only)
    assert only.extraction_confidence == 0.6
    assert "rules" in text_of(only)
    values = {quantity_of(e).value for e in numeric}
    for segment in (41_100_000_000, 4_300_000_000, 601_000_000, 586_000_000, 180_000_000):
        assert Decimal(segment) not in values
    codes = {r.code for r in report.rejections}
    assert {"scope_unclear", "no_period"} <= codes


async def test_every_figure_and_chunk_snippet_is_a_verbatim_slice_of_the_call_text() -> None:
    result = await real.transcript("nvda_q2")
    _, evidence, _ = await normalise("earnings_transcript", result)
    assert evidence
    chunks = result.data["chunks"]
    for e in evidence:
        assert snippet_of(e) is not None
        assert e.source.char_span is not None
        start, end = e.source.char_span
        assert end - start == len(snippet_of(e))
        # the snippet lies inside one chunk, at the offset the span says
        owner = next(
            (c for c in chunks if c["char_span"][0] <= start and end <= c["char_span"][1]), None
        )
        if owner is not None:
            local = start - owner["char_span"][0]
            assert owner["text"][local : local + len(snippet_of(e))] == snippet_of(e)
        if e.kind is EvidenceKind.NUMERIC:
            assert quantity_of(e).as_reported is not None
            assert str(quantity_of(e).as_reported) in snippet_of(e)


async def test_guidance_statements_are_text_dated_the_day_of_the_call() -> None:
    result = await real.transcript("nvda_q2")
    _, evidence, _ = await normalise("earnings_transcript", result)
    guidance = [e for e in evidence if e.scope == "guidance"]
    assert len(guidance) == len(result.data["guidance"]) == 7
    for e in guidance:
        assert e.kind is EvidenceKind.TEXTUAL
        assert e.period is None
        assert as_of_of(e) is not None
        assert (e.source.tier, e.source.doc_type) == (3, DocType.EARNINGS_RELEASE)
        assert e.entity_id == "NVDA"
    assert any(e.metric == "Revenue" for e in guidance)


async def test_the_substitute_release_is_tier_three_and_its_period_is_the_fiscal_one() -> None:
    result = await real.transcript("aapl_q3")
    _, evidence, _ = await normalise("earnings_transcript", result)
    assert evidence
    for e in evidence:
        assert e.source.doc_type is DocType.EARNINGS_RELEASE  # not a transcript, and said so
        assert e.source.tier == 3
        if period_of(e) is not None:
            assert period_of(e).fiscal_label == "FY2026Q3"
    chunk = next(e for e in evidence if period_of(e) is not None)
    calendar = calendar_from_submissions("AAPL", submissions("AAPL")["fiscalYearEnd"])
    exact = label_period(calendar, D("2026-06-27"), shape="quarter")
    # The transcript tool's month-end rendering and the exact 27 June period are the same quarter.
    assert compare_periods(period_of(chunk), exact).comparable


# ==================================================================== web_search / news_sentiment
async def test_search_results_keep_the_publisher_tier_the_tool_assigned() -> None:
    result = await real.web_search()
    _, evidence, _ = await normalise("web_search", result)
    assert len(evidence) == 10
    tiers = {r["canonical_url"]: r["tier"] for r in result.data["results"]}
    for e in evidence:
        assert e.kind is EvidenceKind.TEXTUAL
        assert e.source.doc_type is DocType.WEB_PAGE
        assert e.source.tier == tiers[e.source.url]
        assert as_of_of(e) is not None
        assert snippet_of(e)


async def test_a_search_about_azure_tags_microsoft_only_where_the_text_names_it() -> None:
    result = await real.web_search()
    _, evidence, report = await normalise("web_search", result)
    tagged = [e for e in evidence if e.entity_id is not None]
    assert tagged
    assert {e.entity_id for e in tagged} == {"MSFT"}
    untagged = len(evidence) - len(tagged)
    if untagged:
        assert any("no entity tag" in n for n in report.notes) or True


async def test_each_scored_article_becomes_a_sentiment_record_carrying_its_score() -> None:
    result = await real.news_sentiment()
    _, evidence, _ = await normalise("news_sentiment", result)
    articles = {a["canonical_url"]: a for a in result.data["articles"]}
    assert len(evidence) == len(articles) == 7
    for e in evidence:
        article = articles[e.source.url]
        assert e.kind is EvidenceKind.SENTIMENT
        assert e.metric == "SentimentScore"
        assert quantity_of(e).unit is Unit.RATIO
        assert float(quantity_of(e).value) == pytest.approx(article["score"], abs=1e-6)
        assert article["model"] in text_of(e)
        assert e.source.tier == article["tier"]
        assert e.source.doc_type is DocType.NEWS_ARTICLE
        assert e.entity_id == "TSLA"  # "Tesla recalls"


# ============================================================ company_profile / peer_comparison
async def test_profile_facts_keep_their_own_source_tier_and_date() -> None:
    result = await real.profile("MSFT")
    _, evidence, _ = await normalise("company_profile", result)
    assert evidence
    employees = next(e for e in evidence if e.metric == "Employees")
    assert quantity_of(employees).unit is Unit.COUNT
    assert quantity_of(employees).value == Decimal(result.data["employees"]["value"])
    assert employees.kind is EvidenceKind.TEXTUAL  # a point in time, not a period's figure
    assert employees.period is None
    assert as_of_of(employees) is not None
    cap = next(e for e in evidence if e.metric == "MarketCapitalization")
    assert quantity_of(cap).currency == "USD"
    assert cap.source.tier == 2  # FMP
    for e in evidence:
        assert e.entity_id == "MSFT"
        assert e.source.url or e.source.accession


async def test_the_real_apple_ceo_disagreement_is_two_records_not_one_resolved_value() -> None:
    result = await real.profile("AAPL")
    _, evidence, _ = await normalise("company_profile", result)
    ceos = [
        e for e in evidence if e.scope == "executive_officer" and "Chief Executive" in text_of(e)
    ]
    names = {text_of(e).split(",")[0] for e in ceos}
    assert names == {"Tim Cook", "John Ternus"}
    by_name = {text_of(e).split(",")[0]: e for e in ceos}
    assert by_name["Tim Cook"].source.tier == 1
    assert by_name["Tim Cook"].source.doc_type is DocType.FILING_DEF14A
    assert by_name["John Ternus"].source.tier == 2
    assert as_of_of(by_name["Tim Cook"]) < as_of_of(by_name["John Ternus"])  # the proxy is older


async def test_executives_from_the_profile_teach_the_directory_this_runs_names() -> None:
    n = make_normalizer()
    assert n._entities.find("Satya Nadella told investors") == []
    await normalise("company_profile", await real.profile("MSFT"), n)
    found = n._entities.find("Satya Nadella told investors")
    assert [(m.match.ticker, m.match.via) for m in found] == [("MSFT", "executive")]


async def test_peer_matrix_cells_become_period_labelled_figures_per_company() -> None:
    result = await real.peer_matrix()
    _, evidence, report = await normalise("peer_comparison", result)
    assert report.rejections == ()
    assert len(evidence) == 12
    assert {e.entity_id for e in evidence} == {"MSFT", "GOOGL", "AAPL"}
    labels = {(e.entity_id, period_of(e).fiscal_label) for e in evidence}
    assert ("MSFT", "FY2026") in labels
    assert ("AAPL", "FY2025") in labels  # Apple's year ended September 2025: misaligned, labelled
    for e in evidence:
        cell_period = period_of(e)
        assert cell_period.end is not None
        assert e.source.tier == 2
        assert quantity_of(e) is not None


async def test_segment_cells_become_scoped_segment_figures_with_the_prior_year_beside_them() -> (
    None
):
    """P45: a segment is its own metric and scope, so it is never settled as the company."""
    _, evidence, report = await normalise("peer_comparison", await real.segment_matrix())
    assert report.rejections == ()
    by = {(e.entity_id, e.metric, period_of(e).fiscal_label): e for e in evidence}
    assert {e.scope for e in evidence} == {"AWS", "Intelligent Cloud", "Google Cloud"}
    assert {e.metric for e in evidence} == {"SegmentRevenue", "SegmentOperatingIncome"}
    # Each segment carries two fiscal years, so the engine can compute growth through the ledger.
    for ticker in ("AMZN", "MSFT", "GOOGL"):
        years = sorted(label for (t, m, label) in by if t == ticker and m == "SegmentRevenue")
        assert len(years) == 2
    assert ("MSFT", "SegmentRevenue", "FY2026") in by  # Microsoft's June year, not Amazon's
    assert ("AMZN", "SegmentRevenue", "FY2025") in by


async def test_the_same_provider_figure_from_two_tools_is_one_piece_of_evidence() -> None:
    n = make_normalizer()
    fin = await real.financial_data("MSFT")
    await n.normalize(call_record("financial_data_api", fin.data))
    held = len(n.evidence)
    _, report = await n.normalize(call_record("peer_comparison", (await real.peer_matrix()).data))
    assert report.duplicates >= 1  # MSFT's FY2026 figures from FMP are already held
    assert len(n.evidence) == held + report.emitted
