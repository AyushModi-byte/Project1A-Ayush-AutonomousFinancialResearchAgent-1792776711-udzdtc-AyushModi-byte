"""Component tests for ``sec_filing_search`` against real recorded EDGAR traffic (P07).

Every response replayed here is what SEC actually sent (``scripts/record_sec_cassettes.py``,
recorded 2026-10-04): five real 10-Ks, an older 10-K, a 10-Q, an 8-K, a proxy statement, and the
XBRL endpoints. The expected values below — accession numbers, risk-factor counts, section names —
are therefore *observations of real filings*, not constants chosen to make the code pass. If a
count is off by one after a parser change, that is information; the ranges are deliberately wide
enough to survive a heuristic improvement and narrow enough to catch a regression that halves them.

The span checks are the most important ones. They compare the tool's output against an
**independent re-parse** of the recorded bytes (``sec_support.cassette_document``), so a
``char_span`` is verified against a second computation of the same text, not against itself.
"""

from __future__ import annotations

import re
from itertools import pairwise

import pytest

from ara.models.enums import DocType, ToolStatus
from tests.component.sec_support import (
    CONTACT,
    cassette_document,
    make_tool,
    replay,
    run_tool,
)
from tests.component.test_sec_tool_support import (
    FILINGS,
    RISK_FACTOR_RANGE,
    all_risk_factors,
    fetch,
)
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.sec_client import SEC_PUBLISHED_RPS
from tools.sec_models import SecFilingData


# =========================================================================== acceptance (P07)
async def test_tesla_risk_factors_arrive_as_separate_chunks_with_accession_provenance(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The prompt's acceptance criterion, end to end through the real parser and real bytes."""
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("TSLA",),
        ticker="TSLA",
        filing_type="10-K",
        section="risk_factors",
        max_chars=200_000,
    )
    accession, period, tail = FILINGS["TSLA"]
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]
    assert data.section is not None
    chunks = data.section.chunks
    low, high = RISK_FACTOR_RANGE["TSLA"]
    assert low <= len(chunks) <= high
    assert data.section.split_method == "risk_factor_headings"
    assert data.section.truncated is False

    # Separate chunks: each one is exactly one risk factor, titled by its own headline.
    assert all(chunk.kind == "risk_factor" for chunk in chunks)
    assert all(chunk.title and chunk.title.endswith(".") for chunk in chunks)
    assert all(chunk.text.startswith(chunk.title or "?") for chunk in chunks)
    spans = [chunk.char_span for chunk in chunks]
    assert spans == sorted(spans)
    assert all(a[1] <= b[0] for a, b in pairwise(spans))
    assert chunks[0].title is not None
    assert chunks[0].title.startswith("We may experience issues or delays in developing")

    # Accession provenance on every chunk, and it is the filing's.
    assert data.filing.accession == accession
    provenance = result.provenance  # type: ignore[attr-defined]
    assert len(provenance) == len(chunks)
    for entry in provenance:
        assert entry.accession == accession
        assert entry.doc_type is DocType.FILING_10K
        assert entry.tier == 1
        assert entry.url is not None
        assert entry.url.endswith(tail)
        assert entry.as_of == period
        assert entry.retrieved_at == fake_clock.now()
        assert entry.raw_hash is not None
        assert re.fullmatch(r"[0-9a-f]{64}", entry.raw_hash)


async def test_every_returned_span_reproduces_its_text_in_an_independent_reparse(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """A citation's span is only worth anything if re-slicing the document reproduces the quote."""
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("TSLA",),
        ticker="TSLA",
        filing_type="10-K",
        section="risk_factors",
        max_chars=200_000,
    )
    document = cassette_document("TSLA")
    assert data.filing.document_chars == len(document.text)
    assert data.section is not None
    for chunk in data.section.chunks:
        start, end = chunk.char_span
        assert document.text[start:end] == chunk.text
    for entry in result.provenance:  # type: ignore[attr-defined]
        assert entry.char_span is not None
        start, end = entry.char_span
        assert document.text[start:end] == entry.snippet


async def test_no_request_leaves_without_the_descriptive_user_agent(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """SEC-003 end to end: the requests the *tool* really made, not the client's intentions."""
    with replay("registry", "TSLA") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            await run_tool(tool, ticker="TSLA", filing_type="10-K", section="risk_factors")
    assert len(played.requests) == 3, "ticker file, submissions index, the 10-K"
    for request in played.requests:
        assert CONTACT in request.headers["user-agent"], f"{request.url} had no contact address"
        assert request.headers["user-agent"].startswith("ARA-1")


async def test_the_recorded_requests_themselves_carry_a_descriptive_user_agent() -> None:
    """The cassettes document that the *recording* was made compliantly, address redacted."""
    import json

    from tests.cassettes import cassette_path

    for name in ("registry", "TSLA", "AAPL_2014"):
        document = json.loads(cassette_path("sec_filing_search", name).read_text(encoding="utf-8"))
        for interaction in document["interactions"]:
            agent = interaction["request_headers"].get("user-agent", "")
            assert agent.startswith("ARA-1"), f"{name}: {interaction['url']} had no ARA-1 agent"
            assert "@" in agent


async def test_the_request_rate_never_exceeds_the_published_ceiling(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Five filings through one tool and the shipped 5 req/s config: measured, not assumed."""
    with replay("registry", *FILINGS, clock=fake_clock) as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            for ticker in FILINGS:
                await run_tool(tool, ticker=ticker, filing_type="10-K")
    stamps = played.stamps
    assert len(stamps) == 11, "one ticker file, then an index and a document per company"
    for start in stamps:
        in_window = [stamp for stamp in stamps if start <= stamp < start + 1.0]
        assert len(in_window) <= SEC_PUBLISHED_RPS, "SEC's 10 requests/second ceiling was exceeded"
    # Burst of five, then one every 0.2 s: 6 further requests wait 1.2 s in total.
    assert fake_sleeper.total == pytest.approx(1.2)
    assert stamps[-1] - stamps[0] == pytest.approx(1.2)


# =========================================================================== golden: five filings
@pytest.mark.parametrize("ticker", list(FILINGS))
async def test_each_filing_resolves_to_the_recorded_accession_and_period(
    ticker: str, fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock, fake_sleeper, (ticker,), ticker=ticker, filing_type="10-K"
    )
    accession, period, tail = FILINGS[ticker]
    assert data.company.ticker == ticker
    assert data.filing.accession == accession
    assert data.filing.period_of_report == period
    assert data.filing.form == "10-K"
    assert data.filing.url is not None
    assert data.filing.url.endswith(tail)
    assert data.filing.is_inline_xbrl is True
    assert data.company.cik.isdigit()
    assert len(data.company.cik) == 10
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]


@pytest.mark.parametrize("ticker", list(FILINGS))
async def test_item_boundaries_are_ordered_contiguous_and_start_at_their_headings(
    ticker: str, fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Golden Item boundaries: the sections tile the filing, each beginning at its own heading."""
    data, _, _ = await fetch(fake_clock, fake_sleeper, (ticker,), ticker=ticker, filing_type="10-K")
    document = cassette_document(ticker)
    keys = [item.key for item in data.outline]
    for required in ("business", "risk_factors", "mdna", "financial_statements", "market_risk"):
        assert required in keys, f"{ticker}: {required} not located (found {keys})"

    spans = [item.char_span for item in data.outline]
    assert spans == sorted(spans)
    for before, after in pairwise(spans):
        assert after[0] == before[1] + 1, f"{ticker}: a gap or overlap between Items"
    assert spans[-1][1] <= len(document.text)

    heading = {
        "business": r"(?i)^item\s*1\b",
        "risk_factors": r"(?i)^item\s*1a\b",
        "mdna": r"(?i)^item\s*7\b",
        "market_risk": r"(?i)^item\s*7a\b",
        "financial_statements": r"(?i)^item\s*8\b",
    }
    for item in data.outline:
        assert item.chars == item.char_span[1] - item.char_span[0]
        if item.key in heading:
            opening = document.text[item.char_span[0] : item.char_span[0] + 80]
            assert re.match(heading[item.key], opening), f"{ticker} {item.key}: {opening!r}"


@pytest.mark.parametrize("ticker", list(FILINGS))
async def test_risk_factor_counts_are_sane_and_each_has_a_headline(
    ticker: str, fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    chunks, _ = await all_risk_factors(fake_clock, fake_sleeper, ticker)
    low, high = RISK_FACTOR_RANGE[ticker]
    assert low <= len(chunks) <= high, f"{ticker}: {len(chunks)} risk factors"
    assert len({chunk.title for chunk in chunks}) == len(chunks), "no headline appears twice"
    sizes = [len(chunk.text) for chunk in chunks]
    assert min(sizes) > 100, "a risk factor is a headline plus a body, not a bare headline"
    assert max(sizes) < 60_000, "no single chunk swallowed a large share of the section"
    assert [chunk.index for chunk in chunks] == list(range(len(chunks)))


async def test_a_section_larger_than_the_budget_ceiling_is_still_fully_reachable(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """PLTR's risk factors are 297 k characters; one page holds at most 200 k."""
    chunks, pages = await all_risk_factors(fake_clock, fake_sleeper, "PLTR")
    assert pages >= 2
    assert len(chunks) > 49, "the first page alone holds only 49; the rest must be reachable"


async def test_group_headings_label_the_risk_factors_beneath_them(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """AAPL's five groups, in the order the filing prints them."""
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL",),
        ticker="AAPL",
        filing_type="10-K",
        section="risk_factors",
        max_chars=200_000,
    )
    assert data.section is not None
    groups: list[str] = []
    for chunk in data.section.chunks:
        assert chunk.category is not None
        if not groups or groups[-1] != chunk.category:
            groups.append(chunk.category)
    assert groups == [
        "Macroeconomic and Industry Risks",
        "Business Risks",
        "Legal and Regulatory Compliance Risks",
        "Financial Risks",
        "General Risks",
    ]


async def test_msfts_bold_lead_in_headlines_are_recovered(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """MSFT prints some headlines as a bold opening sentence inside an ordinary paragraph."""
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("MSFT",),
        ticker="MSFT",
        filing_type="10-K",
        section="risk_factors",
        max_chars=200_000,
    )
    assert data.section is not None
    titles = [chunk.title or "" for chunk in data.section.chunks]
    assert any(
        title.startswith("We face risks related to the protection and utilization")
        for title in titles
    )
    assert all(not title.startswith("ITEM 1A") for title in titles)


@pytest.mark.parametrize("ticker", list(FILINGS))
async def test_every_filing_has_a_segment_note(
    ticker: str, fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Five different layouts: ``Note 13 -``, ``NOTE 18 -``, Item 15, and a bare ``13.``."""
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        (ticker,),
        ticker=ticker,
        filing_type="10-K",
        section="segment_note",
    )
    assert data.section is not None
    assert data.section.key == "segment_note"
    assert "segment" in data.section.title.lower()
    assert data.section.total_chars > 1_000
    document = cassette_document(ticker)
    start, end = data.section.char_span
    assert "segment" in document.text[start : start + 200].lower()
    assert end > start


async def test_nvidias_item_8_pointer_is_replaced_by_item_15_and_the_swap_is_disclosed(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """NVIDIA's Item 8 is a 206-character pointer; the statements are printed under Item 15."""
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("NVDA",),
        ticker="NVDA",
        filing_type="10-K",
        section="financial_statements",
    )
    assert data.section is not None
    assert data.section.item == "15"
    assert data.section.total_chars > 50_000
    assert any("Item 15" in note and "pointer" in note for note in data.notes)
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]


async def test_a_filing_whose_item_8_is_substantial_is_not_redirected(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("TSLA",),
        ticker="TSLA",
        filing_type="10-K",
        section="financial_statements",
    )
    assert data.section is not None
    assert data.section.item == "8"
    assert not data.notes


# =========================================================================== paging and budgets
async def test_paging_through_the_risk_factors_visits_every_one_exactly_once(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """At the default budget TSLA's risk factors do not fit; paging must still reach all of them."""
    with replay("registry", "TSLA") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            titles: list[str] = []
            offset = 0
            pages = 0
            while True:
                result = await run_tool(
                    tool,
                    ticker="TSLA",
                    filing_type="10-K",
                    section="risk_factors",
                    max_chars=25_000,
                    chunk_offset=offset,
                )
                section = SecFilingData.model_validate(result.data).section
                assert section is not None
                assert section.returned_chars <= 25_000 or len(section.chunks) == 1
                titles.extend(chunk.title or "" for chunk in section.chunks)
                pages += 1
                if section.next_chunk_offset is None:
                    break
                offset = section.next_chunk_offset
    assert pages > 1
    assert len(titles) == len(set(titles)) == 40
    assert len(played.requests) == 3, "the filing is downloaded once and reused across pages"


async def test_the_default_budget_flags_truncation_and_says_where_to_resume(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("TSLA",),
        ticker="TSLA",
        filing_type="10-K",
        section="risk_factors",
    )
    assert data.section is not None
    assert data.section.truncated is True
    assert data.section.returned_chars <= 40_000
    assert data.section.next_chunk_offset == len(data.section.chunks)
    assert data.section.omitted_chunks == data.section.total_chunks - len(data.section.chunks)


async def test_a_long_section_is_returned_as_paragraph_aligned_chunks(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("TSLA",),
        ticker="TSLA",
        filing_type="10-K",
        section="mdna",
        max_chars=200_000,
    )
    assert data.section is not None
    assert data.section.split_method == "whole"
    assert data.section.total_chunks > 5
    document = cassette_document("TSLA")
    for chunk in data.section.chunks:
        assert document.text[chunk.char_span[0] : chunk.char_span[1]] == chunk.text
        assert chunk.kind == "section"
