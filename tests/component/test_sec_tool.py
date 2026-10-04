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
from datetime import date
from itertools import pairwise

import pytest

from ara.errors import (
    EntityNotFoundError,
    FilingNotFoundError,
)
from ara.models.enums import DocType, ToolStatus
from tests.component.sec_support import (
    CONTACT,
    cassette_document,
    make_tool,
    replay,
    run_tool,
)
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.sec_client import SEC_PUBLISHED_RPS
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_models import SecFilingData, TextChunk

#: What each recorded 10-K is, as observed on 2026-10-04. (accession, period, URL tail)
FILINGS = {
    "TSLA": ("0001628280-26-003952", date(2025, 12, 31), "tsla-20251231.htm"),
    "AAPL": ("0000320193-25-000079", date(2025, 9, 27), "aapl-20250927.htm"),
    "NVDA": ("0001045810-26-000021", date(2026, 1, 25), "nvda-20260125.htm"),
    "MSFT": ("0001193125-26-323660", date(2026, 6, 30), "msft-20260630.htm"),
    "PLTR": ("0001321655-26-000011", date(2025, 12, 31), "pltr-20251231.htm"),
}
#: Plausible bounds on the number of separately-headlined risk factors in each filing.
RISK_FACTOR_RANGE = {
    "TSLA": (35, 46),
    "AAPL": (22, 32),
    "NVDA": (20, 30),
    "MSFT": (15, 26),
    "PLTR": (70, 95),
}
ACCESSION_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")


async def fetch(
    clock: FakeClock, sleeper: FakeSleeper, cassettes: tuple[str, ...], **args: object
) -> tuple[SecFilingData, object, list[str]]:
    """Run the tool against ``cassettes`` and return (typed data, ToolResult, URLs requested)."""
    with replay("registry", *cassettes) as played:
        async with make_tool(clock, sleeper) as tool:
            result = await run_tool(tool, **args)
    return SecFilingData.model_validate(result.data), result, played.urls()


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


async def all_risk_factors(
    clock: FakeClock, sleeper: FakeSleeper, ticker: str
) -> tuple[list[TextChunk], int]:
    """Page through every risk factor of ``ticker``'s 10-K; return them and the page count.

    Paging is the only way to reach all of PLTR's, whose section (297 k characters) is larger
    than the 200 k ceiling on ``max_chars`` — which is exactly why the paging contract exists.
    """
    chunks: list[TextChunk] = []
    pages = 0
    offset = 0
    with replay("registry", ticker):
        async with make_tool(clock, sleeper) as tool:
            while True:
                result = await run_tool(
                    tool,
                    ticker=ticker,
                    filing_type="10-K",
                    section="risk_factors",
                    max_chars=200_000,
                    chunk_offset=offset,
                )
                section = SecFilingData.model_validate(result.data).section
                assert section is not None
                chunks.extend(section.chunks)
                pages += 1
                if section.next_chunk_offset is None:
                    return chunks, pages
                offset = section.next_chunk_offset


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


# =========================================================================== other forms
async def test_the_older_filing_is_found_through_the_archived_index_page(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FY2014 predates the ``recent`` window; it is only reachable via ``filings.files``."""
    data, _, urls = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_2014",),
        ticker="AAPL",
        filing_type="10-K",
        year=2014,
        section="risk_factors",
        max_chars=200_000,
    )
    assert data.filing.accession == "0001193125-14-383437"
    assert data.filing.period_of_report == date(2014, 9, 27)
    assert any("submissions-001" in url for url in urls), "the archived page must have been read"
    assert data.section is not None
    assert 20 <= len(data.section.chunks) <= 35, "a pre-inline-XBRL filing must still split"
    assert data.filing.is_inline_xbrl is False


async def test_a_10q_numbers_its_items_per_part(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock, fake_sleeper, ("AAPL_10q",), ticker="AAPL", filing_type="10-Q"
    )
    items = {item.key: item.item for item in data.outline}
    assert items["financial_statements"] == "I.1"
    assert items["mdna"] == "I.2"
    assert items["legal_proceedings"] == "II.1"
    assert items["risk_factors"] == "II.1A"
    assert data.filing.form == "10-Q"


async def test_a_10q_risk_factors_are_split_like_a_10ks(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_10q",),
        ticker="AAPL",
        filing_type="10-Q",
        section="risk_factors",
    )
    assert data.section is not None
    assert data.section.split_method == "risk_factor_headings"
    assert len(data.section.chunks) >= 2


async def test_an_8k_reports_its_items_and_returns_the_text_whole(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_8k",),
        ticker="AAPL",
        filing_type="8-K",
        section="full",
    )
    assert data.filing.items == "2.02,9.01"
    assert data.outline == ()
    assert data.section is not None
    assert data.section.key == "full"


async def test_a_proxy_statements_as_of_date_is_its_filing_date_not_the_future_meeting(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock, fake_sleeper, ("AAPL_def14a",), ticker="AAPL", filing_type="DEF 14A"
    )
    assert data.filing.form == "DEF 14A"
    assert result.provenance[0].doc_type is DocType.FILING_DEF14A  # type: ignore[attr-defined]
    assert result.provenance[0].as_of == data.filing.filing_date  # type: ignore[attr-defined]
    assert data.filing.period_of_report is not None
    assert data.filing.period_of_report > data.filing.filing_date, (
        "EDGAR's reportDate is the meeting"
    )


async def test_a_section_the_filing_does_not_have_is_a_partial_result_that_says_so(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Risk factors of an 8-K: not an error, not an invented section."""
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_8k",),
        ticker="AAPL",
        filing_type="8-K",
        section="risk_factors",
    )
    assert result.status is ToolStatus.PARTIAL  # type: ignore[attr-defined]
    assert data.section is None
    assert any("risk_factors" in note and "not found" in note for note in data.notes)
    assert result.provenance  # type: ignore[attr-defined]


async def test_the_default_is_an_outline_without_text(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock, fake_sleeper, ("TSLA",), ticker="TSLA", filing_type="10-K"
    )
    assert data.section is None
    assert data.outline
    assert len(result.provenance) == 1  # type: ignore[attr-defined]
    assert result.provenance[0].snippet is None  # type: ignore[attr-defined]
    assert data.parser_version


async def test_a_specific_filing_can_be_requested_by_accession(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    accession = FILINGS["AAPL"][0]
    data, _, _ = await fetch(
        fake_clock, fake_sleeper, ("AAPL",), ticker="AAPL", filing_type="10-K", accession=accession
    )
    assert data.filing.accession == accession
    assert all(other.accession != accession for other in data.other_filings)
    assert data.other_filings, "earlier 10-Ks are listed so one can be fetched by accession"


# =========================================================================== errors
async def test_an_unknown_ticker_is_entity_not_found_after_a_single_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Against SEC's real ticker file: ``ZZZZ`` is not a registrant."""
    with replay("registry") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(EntityNotFoundError, match="ZZZZ"):
                await run_tool(tool, ticker="ZZZZ", filing_type="10-K")
    assert len(played.requests) == 1, "nothing but the ticker file should have been fetched"


async def test_a_year_with_no_filing_lists_the_years_that_do_exist(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "AAPL") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(FilingNotFoundError) as caught:
                await run_tool(tool, ticker="AAPL", filing_type="10-K", year=2030)
    assert "2030" in str(caught.value)
    assert "2025" in str(caught.value), "the message must offer the years that do have a 10-K"
    assert not any(url.endswith(".htm") for url in played.urls()), "no document was downloaded"


async def test_a_filing_from_before_2001_is_found_but_cannot_be_read_and_says_why(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real data: AAPL's 1999 10-K is in the index with no primary document (plain-text era)."""
    with replay("registry", "AAPL_2014") as played:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(FilingNotFoundError) as caught:
                await run_tool(tool, ticker="AAPL", filing_type="10-K", year=1999)
    assert "0000912057-99-010244" in str(caught.value)
    assert "plain-text" in str(caught.value)
    assert not any(url.endswith(".htm") for url in played.urls())


async def test_a_filing_type_the_company_never_filed_is_filing_not_found(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Palantir has no 10-K405, but more usefully: a wrong accession for the form is refused."""
    with replay("registry", "AAPL") as _:
        async with make_tool(fake_clock, fake_sleeper) as tool:
            with pytest.raises(FilingNotFoundError):
                await run_tool(
                    tool, ticker="AAPL", filing_type="10-K", accession="0000320193-19-000001"
                )


# =========================================================================== XBRL
async def test_xbrl_returns_every_filing_that_reported_a_period(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real PLTR data: FY2024 revenue reported by three 10-Ks, FY2025 by one."""
    data, result, urls = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=[
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "AccruedLiabilitiesCurrent",
        ],
    )
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]
    assert not any(url.endswith(".htm") for url in urls), (
        "concepts alone must not download the filing"
    )
    revenue = {
        series.period_end: series
        for series in data.xbrl
        if series.concept == "RevenueFromContractWithCustomerExcludingAssessedTax"
    }
    assert set(revenue) == {date(2023, 12, 31), date(2024, 12, 31), date(2025, 12, 31)}
    assert revenue[date(2023, 12, 31)].filing_count >= 2
    assert all(series.kind == "annual" for series in revenue.values())
    assert all(series.restated is False for series in revenue.values())
    filed = [obs.filed for obs in revenue[date(2023, 12, 31)].observations]
    assert filed == sorted(filed)
    assert len(set(filed)) == len(filed), "distinct filed dates are the multi-filing signal"


async def test_a_value_that_changed_between_filings_is_flagged_as_restated(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """PLTR's accrued liabilities at 2025-12-31: 355.6M in the 10-K, 409.5M in a later 10-Q."""
    data, _, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=[
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "AccruedLiabilitiesCurrent",
        ],
    )
    (changed,) = (
        s
        for s in data.xbrl
        if s.concept == "AccruedLiabilitiesCurrent" and s.period_end == date(2025, 12, 31)
    )
    assert changed.restated is True
    assert [obs.form for obs in changed.observations] == ["10-K", "10-Q"]
    assert changed.observations[0].value != changed.observations[1].value
    assert changed.observations[0].filed < changed.observations[1].filed
    assert changed.latest == changed.observations[1].value


async def test_xbrl_provenance_names_the_filing_and_the_endpoint(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=[
            "AccruedLiabilitiesCurrent",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
        ],
    )
    (entry,) = result.provenance  # type: ignore[attr-defined]
    assert entry.doc_type is DocType.XBRL_FACTS
    assert entry.accession == data.filing.accession
    assert entry.url is not None
    assert "companyfacts/CIK" in entry.url
    assert entry.as_of == date(2025, 12, 31)


async def test_concepts_requested_one_at_a_time_use_the_single_concept_endpoint(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, _, urls = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL_concept",),
        ticker="AAPL",
        filing_type="10-K",
        concepts=["RevenueFromContractWithCustomerExcludingAssessedTax"],
    )
    assert any("companyconcept" in url for url in urls)
    assert not any("companyfacts" in url for url in urls)
    assert {series.period_end.year for series in data.xbrl} == {2023, 2024, 2025}
    # Only the periods the selected 10-K reported are returned, comparatives included.
    assert all(series.reported_in(data.filing.accession) for series in data.xbrl)


async def test_requesting_only_unknown_concepts_is_partial_and_names_them(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=["NoSuchConceptOne", "NoSuchConceptTwo"],
    )
    assert result.status is ToolStatus.PARTIAL  # type: ignore[attr-defined]
    assert set(data.xbrl_missing_concepts) == {"NoSuchConceptOne", "NoSuchConceptTwo"}
    assert data.xbrl == ()
    assert any("NoSuchConceptOne" in note for note in data.notes)


async def test_one_unknown_concept_among_known_ones_is_noted_but_not_partial(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("PLTR_facts",),
        ticker="PLTR",
        filing_type="10-K",
        concepts=["AccruedLiabilitiesCurrent", "NoSuchConcept"],
    )
    assert result.status is ToolStatus.OK  # type: ignore[attr-defined]
    assert data.xbrl_missing_concepts == ("NoSuchConcept",)
    assert data.xbrl


async def test_text_and_numbers_can_be_requested_together(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    data, result, _ = await fetch(
        fake_clock,
        fake_sleeper,
        ("AAPL", "AAPL_concept"),
        ticker="AAPL",
        filing_type="10-K",
        section="outline",
        concepts=["RevenueFromContractWithCustomerExcludingAssessedTax"],
    )
    assert data.outline
    assert data.xbrl
    doc_types = {entry.doc_type for entry in result.provenance}  # type: ignore[attr-defined]
    assert doc_types == {DocType.FILING_10K, DocType.XBRL_FACTS}


def test_the_tool_type_is_exported() -> None:
    assert SecFilingSearchTool.name == "sec_filing_search"
