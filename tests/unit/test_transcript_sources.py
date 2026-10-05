"""The sources behind ``earnings_transcript``: FMP, the issuer's page, and the SEC substitute (P10).

* **FMP's 402** and the **SEC documents** (the filing index, an Ex-99.1 release, a 10-Q's MD&A, the
  company's submissions) are *real recordings* of 2026-10-05.
* **No transcript is recorded** - copyrighted text (``scripts/record_transcript_cassettes.py``). The
  issuer-page source is therefore tested on **synthetic** pages (respx) built from the invented
  fixtures: they exercise the quarter verification, robots.txt and blocking paths with a
  fictional company ``NWND`` listed in a test-only allowlist.
* FMP's *success* shape is documented but unobservable on the free plan, so it is also synthetic.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import httpx
import pytest
import respx

from ara.budget import BudgetGovernor
from ara.config import load_budgets_config
from ara.errors import (
    ConfigError,
    EntityNotFoundError,
    FilingNotFoundError,
    SchemaValidationError,
    ToolAuthError,
    ToolRateLimitError,
)
from ara.fiscal import FiscalCalendar, FiscalQuarter, fiscal_quarter
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.cassettes import Cassette, CassetteMode
from tests.component.transcript_support import RECORDED_AT, replay, transcript_settings
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.search_tiers import load_publisher_tiering
from tools.sec_client import EdgarClient
from tools.sec_index import FilingRecord, Submissions
from tools.transcript_fmp import FMP_URL, TOOL_NAME, FmpTranscriptAdapter
from tools.transcript_rights import TranscriptSources
from tools.transcript_sec import (
    RELEASE_WINDOW_DAYS,
    SecCalendarProvider,
    SecSubstituteSource,
    parse_exhibit_index,
    pick_periodic,
    pick_release,
)
from tools.transcript_web import IssuerPageSource, matches_quarter
from tools.web_fetch import PageFetcher

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "earnings_transcript"


# =========================================================================== FMP
@asynccontextmanager
async def fmp_adapter(
    sleeper: FakeSleeper, **settings: object
) -> AsyncIterator[tuple[FmpTranscriptAdapter, BudgetGovernor]]:
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = load_budgets_config()
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    guard = ProviderGuard("fmp", governor=governor, limiter=limiter)
    async with httpx.AsyncClient() as client:
        try:
            http = ProviderHttp("fmp", guard, client, tool=TOOL_NAME)
            yield FmpTranscriptAdapter(http, transcript_settings(**settings)), governor
        finally:
            store.close()


async def test_fmp_answers_402_on_the_free_plan_and_the_adapter_says_paywalled(
    fake_sleeper: FakeSleeper,
) -> None:
    """The real recording: the paid endpoint refuses the free plan."""
    async with fmp_adapter(fake_sleeper) as (adapter, governor):
        with replay("fmp__MSFT_FY2026Q4") as played, pytest.raises(ToolAuthError) as raised:
            await adapter.fetch("MSFT", 2026, 4)
        assert raised.value.status_code == 402
        assert "does not include earnings-call transcripts" in str(raised.value)
        assert "test-fmp-key" not in str(raised.value)
        assert governor.store.used("fmp", "requests", "day") == 1
    (request,) = [r for r in played.requests if r.url.host == "financialmodelingprep.com"]
    assert dict(request.url.params)["symbol"] == "MSFT"
    assert dict(request.url.params)["year"] == "2026"
    assert dict(request.url.params)["quarter"] == "4"


async def test_fmp_without_a_key_is_a_config_error_and_no_request_is_sent(
    fake_sleeper: FakeSleeper,
) -> None:
    async with fmp_adapter(fake_sleeper, fmp_api_key=None) as (adapter, governor):
        with (
            replay("fmp__MSFT_FY2026Q4") as played,
            pytest.raises(ConfigError, match="FMP_API_KEY"),
        ):
            await adapter.fetch("MSFT", 2026, 4)
        assert played.requests == []
        assert governor.store.used("fmp", "requests", "day") == 0


ROW = {
    "symbol": "NWND",
    "quarter": 2,
    "year": 2027,
    "date": "2027-07-29 17:00:00",
    "content": "Operator: Good day.\nAlice Brown: Welcome.",
}


@respx.mock
async def test_synthetic_a_documented_success_row_becomes_a_raw_transcript(
    fake_sleeper: FakeSleeper,
) -> None:
    """SYNTHETIC: FMP's success shape cannot be observed without a paid key (TD-048)."""
    respx.get(FMP_URL).mock(return_value=httpx.Response(200, json=[ROW]))
    async with fmp_adapter(fake_sleeper) as (adapter, _):
        raw = await adapter.fetch("NWND", 2027, 2)
    assert raw.text == ROW["content"]
    assert raw.call_date == date(2027, 7, 29)
    assert "apikey" not in raw.url
    assert raw.url.endswith("symbol=NWND&year=2027&quarter=2")


@respx.mock
@pytest.mark.parametrize(
    "row",
    [
        {**ROW, "quarter": 3},  # asked Q2
        {**ROW, "year": 2026},  # asked 2027
        {**ROW, "quarter": "Q4", "year": 2027},
    ],
)
async def test_synthetic_a_row_for_another_quarter_is_a_fiscal_quarter_mismatch_not_a_transcript(
    fake_sleeper: FakeSleeper, row: dict[str, object]
) -> None:
    respx.get(FMP_URL).mock(return_value=httpx.Response(200, json=[row]))
    async with fmp_adapter(fake_sleeper) as (adapter, _):
        with pytest.raises(FilingNotFoundError, match="fiscal-quarter mismatch"):
            await adapter.fetch("NWND", 2027, 2)


@respx.mock
@pytest.mark.parametrize("body", [[], [{"symbol": "NWND"}], [{"content": "   "}], ["junk"]])
async def test_synthetic_an_empty_or_contentless_answer_is_not_found(
    fake_sleeper: FakeSleeper, body: list[object]
) -> None:
    respx.get(FMP_URL).mock(return_value=httpx.Response(200, json=body))
    async with fmp_adapter(fake_sleeper) as (adapter, _):
        with pytest.raises(FilingNotFoundError, match="no transcript"):
            await adapter.fetch("NWND", 2027, 2)


@respx.mock
async def test_synthetic_a_body_that_is_not_a_list_is_a_schema_error(
    fake_sleeper: FakeSleeper,
) -> None:
    respx.get(FMP_URL).mock(return_value=httpx.Response(200, json={"error": "x"}))
    async with fmp_adapter(fake_sleeper) as (adapter, _):
        with pytest.raises(SchemaValidationError):
            await adapter.fetch("NWND", 2027, 2)


@respx.mock
async def test_synthetic_401_and_429_map_to_typed_errors(fake_sleeper: FakeSleeper) -> None:
    async with fmp_adapter(fake_sleeper) as (adapter, _):
        respx.get(FMP_URL).mock(return_value=httpx.Response(401, text="Invalid API KEY"))
        with pytest.raises(ToolAuthError) as auth:
            await adapter.fetch("NWND", 2027, 2)
        assert auth.value.status_code == 401
        respx.get(FMP_URL).mock(return_value=httpx.Response(429))
        with pytest.raises(ToolRateLimitError):
            await adapter.fetch("NWND", 2027, 2)


# =========================================================================== the issuer's page
CALENDAR = FiscalCalendar("NWND", 12)
Q2_2027 = fiscal_quarter(CALENDAR, 2027, 2)  # April-June 2027
STANDALONE = (FIXTURES / "standalone_layout.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("header", "year", "quarter"),
    [
        ("Microsoft Fiscal Year 2026 Fourth Quarter Earnings Conference Call", 2026, 4),
        ("Northwind FY27 Second Quarter Earnings Conference Call", 2027, 2),
        ("Q4 FY26 earnings call", 2026, 4),
        ("FY2026 Q4 earnings call", 2026, 4),
        ("Apple Q3 fiscal year 2026 earnings conference call", 2026, 3),
        ("Acme second quarter of fiscal 2027 results", 2027, 2),
        ("Acme Q2 fiscal 2027 transcript", 2027, 2),
        ("FISCAL YEAR 2026 FIRST QUARTER", 2026, 1),
    ],
)
def test_the_header_formats_real_pages_use_name_a_year_and_a_quarter(
    header: str, year: int, quarter: int
) -> None:
    assert matches_quarter(header, year, quarter)


@pytest.mark.parametrize(
    ("header", "year", "quarter"),
    [
        ("Microsoft Fiscal Year 2026 Fourth Quarter Earnings Conference Call", 2026, 3),
        ("Microsoft Fiscal Year 2026 Fourth Quarter Earnings Conference Call", 2025, 4),
        ("Microsoft Fiscal Year 2026 Fourth Quarter Earnings Conference Call", 2027, 4),
        ("Fiscal Year 2026 earnings", 2026, 4),  # a year with no quarter never matches
        ("Fourth Quarter results", 2026, 4),  # a quarter with no year never matches
        ("Q4 call", 2026, 4),
        ("Fiscal Year 2026 Fourth Quarter", 2026, 2),
        ("", 2026, 4),
    ],
)
def test_a_page_that_names_a_different_quarter_or_year_or_only_one_of_them_does_not_match(
    header: str, year: int, quarter: int
) -> None:
    assert not matches_quarter(header, year, quarter)


def page_html(title: str, body: str) -> str:
    lines = "".join(f"<p>{line}</p>" for line in body.split("\n") if line.strip())
    return (
        f"<html><head><title>{title}</title></head>"
        f"<body><nav>Home</nav><div>{lines}</div></body></html>"
    )


def policy(**more: object) -> TranscriptSources:
    entry = {
        "ticker": "NWND",
        "label": "Northwind investor relations",
        "host": "www.northwind.example",
        "path_prefix": "/investor/events/",
        "basis": "issuer_published",
        "url_templates": ["https://www.northwind.example/investor/events/fy-{fy}/q{q}-call"],
        **more,
    }
    notice = {"basis": "b", "store_full_text": False, "max_quote_words": 75, "note": "n"}
    return TranscriptSources.model_validate(
        {
            "version": 1,
            "rights": dict.fromkeys(("fmp", "web", "sec_filings", "memory"), notice),
            "web": {"enabled": True, "allow": [entry], "review_needed": []},
        }
    )


URL = "https://www.northwind.example/investor/events/fy-2027/q2-call"


def stand_up_site(
    *, title: str, body: str = STANDALONE, status: int = 200, robots: str = ""
) -> None:
    respx.get("https://www.northwind.example/robots.txt").mock(
        return_value=httpx.Response(200, text=robots) if robots else httpx.Response(404)
    )
    respx.get(URL).mock(
        return_value=httpx.Response(
            status, text=page_html(title, body), headers={"content-type": "text/html"}
        )
    )


@asynccontextmanager
async def issuer_source(**fetcher_options: object) -> AsyncIterator[IssuerPageSource]:
    async with httpx.AsyncClient() as client:
        fetcher = PageFetcher(client, clock=FakeClock(RECORDED_AT), **fetcher_options)  # type: ignore[arg-type]
        yield IssuerPageSource(fetcher, policy(), load_publisher_tiering())


GOOD_TITLE = "Northwind Instruments Fiscal Year 2027 Second Quarter Earnings Conference Call"


@respx.mock
async def test_synthetic_the_issuers_page_for_the_asked_quarter_is_returned() -> None:
    stand_up_site(title=GOOD_TITLE)
    async with issuer_source() as source:
        raw = await source.fetch("NWND", Q2_2027)
    assert raw.title == GOOD_TITLE
    assert raw.call_date == date(2027, 7, 29)
    assert raw.url == URL
    assert raw.label == "Northwind investor relations page"
    assert raw.note is None
    assert "DANA WHITFIELD:" in raw.text


@respx.mock
async def test_synthetic_a_page_for_another_quarter_is_rejected_as_a_mismatch() -> None:
    """The failure this guard exists for: a confident transcript of the wrong quarter."""
    stand_up_site(
        title="Northwind Instruments Fiscal Year 2027 Third Quarter Earnings Conference Call",
        body=STANDALONE.replace(
            "Fiscal Year 2027 Second Quarter", "Fiscal Year 2027 Third Quarter"
        ).replace("FY27 Second Quarter", "FY27 Third Quarter"),
    )
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError, match="fiscal-quarter mismatch"):
            await source.fetch("NWND", Q2_2027)


@respx.mock
async def test_synthetic_a_page_for_another_fiscal_year_is_rejected() -> None:
    stand_up_site(
        title="Northwind Instruments Fiscal Year 2026 Second Quarter Earnings Conference Call",
        body=STANDALONE.replace("Fiscal Year 2027", "Fiscal Year 2026").replace("FY27", "FY26"),
    )
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError, match="fiscal-quarter mismatch"):
            await source.fetch("NWND", Q2_2027)


@respx.mock
@pytest.mark.parametrize("stated", ["January 5, 2027", "December 1, 2027", "July 29, 2026"])
async def test_synthetic_a_page_dated_outside_the_window_for_the_quarter_is_rejected(
    stated: str,
) -> None:
    stand_up_site(title=GOOD_TITLE, body=STANDALONE.replace("July 29, 2027", stated))
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError, match="dated"):
            await source.fetch("NWND", Q2_2027)


@respx.mock
async def test_synthetic_a_page_with_no_stated_date_is_accepted_on_its_title_alone() -> None:
    stand_up_site(
        title=GOOD_TITLE, body=STANDALONE.replace("Thursday, July 29, 2027", "Transcript")
    )
    async with issuer_source() as source:
        raw = await source.fetch("NWND", Q2_2027)
    assert raw.call_date is None


@respx.mock
async def test_synthetic_robots_txt_disallowing_the_path_means_the_page_is_not_requested() -> None:
    stand_up_site(title=GOOD_TITLE, robots="User-agent: *\nDisallow: /investor/\n")
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError, match="robots_disallowed"):
            await source.fetch("NWND", Q2_2027)
    assert respx.routes[1].call_count == 0  # the page route was never called


@respx.mock
@pytest.mark.parametrize("status", [403, 404, 500])
async def test_synthetic_a_blocked_or_absent_page_is_not_found_with_the_reason(status: int) -> None:
    stand_up_site(title=GOOD_TITLE, status=status)
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError) as raised:
            await source.fetch("NWND", Q2_2027)
    assert URL in str(raised.value)


@respx.mock
async def test_synthetic_a_redirect_off_the_reviewed_path_is_rejected() -> None:
    respx.get("https://www.northwind.example/robots.txt").mock(return_value=httpx.Response(404))
    respx.get(URL).mock(
        return_value=httpx.Response(
            302, headers={"location": "https://www.northwind.example/news/x"}
        )
    )
    respx.get("https://www.northwind.example/news/x").mock(
        return_value=httpx.Response(
            200, text=page_html(GOOD_TITLE, STANDALONE), headers={"content-type": "text/html"}
        )
    )
    async with issuer_source() as source:
        with pytest.raises(FilingNotFoundError, match="redirected outside the reviewed path"):
            await source.fetch("NWND", Q2_2027)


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


# =========================================================================== SEC substitute
@asynccontextmanager
async def sec(sleeper: FakeSleeper) -> AsyncIterator[tuple[EdgarClient, SecSubstituteSource]]:
    clock = sleeper.clock
    clock._now = RECORDED_AT
    limiter = ProviderRateLimiter(load_budgets_config(), clock=clock, sleeper=sleeper)
    async with httpx.AsyncClient() as http:
        edgar = EdgarClient(transcript_settings(), http=http, limiter=limiter, clock=clock)
        yield edgar, SecSubstituteSource(edgar, clock=clock)


def quarter(ticker: str, month: int, year: int, number: int) -> FiscalQuarter:
    return fiscal_quarter(FiscalCalendar(ticker, month), year, number)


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


# =========================================================================== selection rules
def record(
    form: str, filed: str, *, report: str | None = None, items: str | None = None
) -> FilingRecord:
    return FilingRecord(
        accession=f"0000000001-26-{abs(hash((form, filed, report))) % 900000 + 100000:06d}",
        form=form,
        filing_date=date.fromisoformat(filed),
        report_date=date.fromisoformat(report) if report else None,
        primary_document="x.htm",
        items=items,
    )


def subs(*filings: FilingRecord) -> Submissions:
    return Submissions(cik="0000000001", name="Test Co", filings=filings)


Q3 = quarter("AAPL", 9, 2026, 3)  # ends 2026-06-30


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
