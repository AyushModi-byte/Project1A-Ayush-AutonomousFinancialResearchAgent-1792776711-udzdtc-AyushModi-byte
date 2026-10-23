"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import date

import httpx
import pytest
import respx

from ara.errors import (
    EntityNotFoundError,
    FilingNotFoundError,
)
from tests.cassettes import Cassette, CassetteMode
from tests.component.transcript_support import RECORDED_AT, replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tests.unit.test_transcript_sources_support import (
    GOOD_TITLE,
    Q2_2027,
    Q3,
    STANDALONE,
    URL,
    issuer_source,
    page_html,
    policy,
    quarter,
    record,
    sec,
    stand_up_site,
    subs,
)
from tools.search_tiers import load_publisher_tiering
from tools.sec_index import FilingRecord
from tools.transcript_fmp import TOOL_NAME
from tools.transcript_sec import (
    RELEASE_WINDOW_DAYS,
    SecCalendarProvider,
    parse_exhibit_index,
    pick_periodic,
    pick_release,
)
from tools.transcript_web import IssuerPageSource
from tools.web_fetch import PageFetcher


@respx.mock
async def test_synthetic_a_page_cut_at_the_size_cap_is_returned_with_a_disclosure() -> None:
    """The bug found live: a 20,000-character cap cut a 55,000-character call mid-way."""
    stand_up_site(title=GOOD_TITLE)
    async with issuer_source(max_chars=1_800) as source:
        raw = await source.fetch("NWND", Q2_2027)
    assert raw.note is not None
    assert "incomplete" in raw.note


async def test_a_ticker_with_no_reviewed_page_is_not_found_and_the_web_is_not_searched() -> None:
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError, match="no reviewed issuer transcript page"):
            await source.fetch("AAPL", Q2_2027)


@respx.mock
async def test_synthetic_the_second_template_is_tried_when_the_first_is_not_that_quarter() -> None:
    entry_policy = policy(
        url_templates=[
            "https://www.northwind.example/investor/events/old-fy-{fy}/q{q}-call",
            "https://www.northwind.example/investor/events/fy-{fy}/q{q}-call",
        ]
    )
    respx.get("https://www.northwind.example/robots.txt").mock(return_value=httpx.Response(404))
    respx.get("https://www.northwind.example/investor/events/old-fy-2027/q2-call").mock(
        return_value=httpx.Response(404)
    )
    respx.get(URL).mock(
        return_value=httpx.Response(
            200, text=page_html(GOOD_TITLE, STANDALONE), headers={"content-type": "text/html"}
        )
    )
    async with httpx.AsyncClient() as client:
        source = IssuerPageSource(
            PageFetcher(client, clock=FakeClock(RECORDED_AT)),
            entry_policy,
            load_publisher_tiering(),
        )
        raw = await source.fetch("NWND", Q2_2027)
    assert raw.url == URL


async def test_apples_fiscal_q3_gives_the_release_and_the_10q_for_april_to_june(
    fake_sleeper: FakeSleeper,
) -> None:
    async with sec(fake_sleeper) as (_, source):
        with replay("sec__AAPL_FY2026Q3"):
            found = await source.fetch("AAPL", quarter("AAPL", 9, 2026, 3))
    assert found.company.name.lower().startswith("apple")
    assert found.call_date == date(2026, 7, 30)
    release, mdna = found.documents
    assert (release.kind, release.form, release.accession) == (
        "earnings_release",
        "8-K",
        "0000320193-26-000018",
    )
    assert release.filing_date == date(2026, 7, 30)
    assert "a8-kex991" in release.url
    assert "Apple reports third quarter results" in release.chunks[0].text
    assert (mdna.kind, mdna.form, mdna.accession) == ("mdna", "10-Q", "0000320193-26-000020")
    assert mdna.report_date == date(2026, 6, 27)  # a 52/53-week year: the real end, not the 30th
    assert mdna.chunks[0].text.startswith("Item 2. Management")
    assert mdna.note == "Covers the quarter ended 2026-06-27."
    assert found.notes == ()


async def test_the_release_text_is_narrative_only_and_free_of_filing_wrapper_lines(
    fake_sleeper: FakeSleeper,
) -> None:
    async with sec(fake_sleeper) as (_, source):
        with replay("sec__AAPL_FY2026Q3"):
            found = await source.fetch("AAPL", quarter("AAPL", 9, 2026, 3))
    text = "\n".join(c.text for c in found.documents[0].chunks)
    assert "EX-99.1 2" not in text
    assert "Exhibit 99.1" in text
    assert " | " not in text  # table rows (cells are joined with " | ") are omitted


async def test_every_chunk_span_has_the_length_of_the_text_it_claims(
    fake_sleeper: FakeSleeper,
) -> None:
    async with sec(fake_sleeper) as (_, source):
        with replay("sec__AAPL_FY2026Q3"):
            found = await source.fetch("AAPL", quarter("AAPL", 9, 2026, 3))
    for document in found.documents:
        spans = [c.char_span for c in document.chunks]
        assert all(
            len(c.text) == end - start
            for c, (start, end) in zip(document.chunks, spans, strict=True)
        )
        assert spans == sorted(spans)


async def test_nvidias_january_year_end_maps_fiscal_q2_2026_to_may_through_july_2025(
    fake_sleeper: FakeSleeper,
) -> None:
    async with sec(fake_sleeper) as (_, source):
        with replay("sec__NVDA_FY2026Q2"):
            found = await source.fetch("NVDA", quarter("NVDA", 1, 2026, 2))
    release, mdna = found.documents
    assert release.filing_date == date(2025, 8, 27)
    assert "Second Quarter Fiscal 2026" in release.chunks[0].text
    assert mdna.report_date == date(2025, 7, 27)
    assert found.call_date == date(2025, 8, 27)


async def test_a_quarter_whose_filings_are_not_yet_on_file_is_not_found_with_both_reasons(
    fake_sleeper: FakeSleeper,
) -> None:
    """A real absence: Apple's FY2026 Q4 ended 26 Sep 2026; the release comes in late October."""
    async with sec(fake_sleeper) as (_, source):
        with (
            replay("sec__AAPL_FY2026Q4_unreleased"),
            pytest.raises(FilingNotFoundError) as raised,
        ):
            await source.fetch("AAPL", quarter("AAPL", 9, 2026, 4))
    message = str(raised.value)
    assert "no Item 2.02 earnings 8-K" in message
    assert "no 10-K for the period ending 2026-09-30 is on file yet" in message


async def test_the_calendar_comes_from_secs_fiscal_year_end(fake_sleeper: FakeSleeper) -> None:
    async with sec(fake_sleeper) as (edgar, _):
        with replay("sec__AAPL_FY2026Q3"):
            calendar = await SecCalendarProvider(edgar).calendar_for("aapl")
    assert (calendar.ticker, calendar.fye_month, calendar.source) == ("AAPL", 9, "sec_submissions")
    assert calendar.convention == "fiscal_oct_sep"


async def test_an_unknown_ticker_is_an_entity_error_not_a_guessed_calendar(
    fake_sleeper: FakeSleeper,
) -> None:
    async with sec(fake_sleeper) as (edgar, _):
        with replay("sec__AAPL_FY2026Q3"), pytest.raises(EntityNotFoundError):
            await SecCalendarProvider(edgar).calendar_for("ZZZZ")


async def test_the_exhibit_index_of_a_real_filing_lists_its_ex_99_documents() -> None:
    cassette = Cassette(TOOL_NAME, "sec__AAPL_FY2026Q3", mode=CassetteMode.REPLAY)
    request = httpx.Request(
        "GET",
        "https://www.sec.gov/Archives/edgar/data/320193/000032019326000018/0000320193-26-000018-index.htm",
    )
    rows = parse_exhibit_index(cassette.match(request).text)
    assert rows == [
        (
            "EX-99.1",
            "a8-kex991q3202606272026.htm",
            "/Archives/edgar/data/320193/000032019326000018/a8-kex991q3202606272026.htm",
        )
    ]


def test_an_index_with_no_exhibit_99_lists_nothing() -> None:
    assert parse_exhibit_index("<table><tr><td>8-K</td></tr></table>") == []


def test_the_release_is_the_earliest_item_2_02_8k_after_the_quarter_ended() -> None:
    chosen = pick_release(
        subs(
            record("8-K", "2026-07-30", items="2.02,9.01"),
            record("8-K", "2026-08-12", items="2.02"),
            record("8-K", "2026-07-15", items="5.02"),  # not an earnings release
            record("8-K", "2026-05-01", items="2.02"),  # the previous quarter's
        ),
        Q3,
    )
    assert chosen is not None
    assert chosen.filing_date == date(2026, 7, 30)


@pytest.mark.parametrize(
    "filings",
    [
        [record("8-K", "2026-07-30", items="5.02")],  # not an earnings item
        [record("8-K", "2026-07-30", items=None)],
        [record("8-K", "2026-05-01", items="2.02")],  # the previous quarter's release
        [record("10-Q", "2026-07-30")],  # the wrong form
        [record("8-K", "2026-10-20", items="2.02")],  # 112 days after the quarter ended
    ],
)
def test_filings_that_are_not_this_quarters_release_are_not_picked(
    filings: list[FilingRecord],
) -> None:
    assert pick_release(subs(*filings), Q3) is None


def test_the_release_window_is_bounded() -> None:
    assert RELEASE_WINDOW_DAYS == 100
    inside = record("8-K", "2026-10-07", items="2.02")  # 99 days after 2026-06-30
    outside = record("8-K", "2026-10-09", items="2.02")  # 101 days
    assert pick_release(subs(inside), Q3) is inside
    assert pick_release(subs(outside), Q3) is None


def test_a_q1_to_q3_period_uses_the_10q_whose_period_of_report_is_the_quarter_end() -> None:
    chosen = pick_periodic(
        subs(
            record("10-Q", "2026-07-31", report="2026-06-27"),
            record("10-Q", "2026-05-01", report="2026-03-28"),  # the previous quarter
            record("10-K", "2025-10-31", report="2025-09-27"),
        ),
        Q3,
    )
    assert chosen is not None
    assert chosen.report_date == date(2026, 6, 27)


def test_a_fourth_quarter_uses_the_10k_never_a_10q() -> None:
    q4 = quarter("AAPL", 9, 2026, 4)
    chosen = pick_periodic(
        subs(
            record("10-K", "2026-10-30", report="2026-09-26"),
            record("10-Q", "2026-07-31", report="2026-06-27"),
        ),
        q4,
    )
    assert chosen is not None
    assert chosen.form == "10-K"


def test_a_filing_with_no_period_of_report_or_a_distant_one_is_not_this_quarters() -> None:
    assert pick_periodic(subs(record("10-Q", "2026-07-31")), Q3) is None
    assert pick_periodic(subs(record("10-Q", "2026-07-31", report="2026-06-01")), Q3) is None
