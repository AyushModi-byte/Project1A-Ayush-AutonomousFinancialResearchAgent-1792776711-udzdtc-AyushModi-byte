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

from datetime import date

import httpx
import pytest
import respx

from ara.errors import (
    ConfigError,
    FilingNotFoundError,
    SchemaValidationError,
    ToolAuthError,
    ToolRateLimitError,
)
from tests.component.transcript_support import replay
from tests.fixtures.tools import FakeSleeper
from tests.unit.test_transcript_sources_support import (
    GOOD_TITLE,
    Q2_2027,
    ROW,
    STANDALONE,
    URL,
    fmp_adapter,
    issuer_source,
    page_html,
    stand_up_site,
)
from tools.transcript_fmp import FMP_URL
from tools.transcript_web import matches_quarter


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
