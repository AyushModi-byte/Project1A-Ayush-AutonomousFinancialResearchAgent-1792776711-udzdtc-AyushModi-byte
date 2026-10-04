"""Tests for the Yahoo (unofficial) and Alpha Vantage (optional) adapters.

Both are parsed from **real recordings** - Yahoo's for five companies, Alpha Vantage's for IBM via
the public demo key, plus the demo key's real refusal for any other symbol. The synthetic cases are
the failure modes that cannot be provoked on demand, labelled as such.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal
from typing import Any

import httpx
import pytest
import respx

from ara.errors import (
    ConfigError,
    DataQualityError,
    EntityNotFoundError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
    ToolRateLimitError,
)
from ara.models.enums import ErrorClass, Scale, Unit
from tests.component.fin_support import fin_settings, make_rig, replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_alphavantage import AlphaVantageAdapter
from tools.fin_metrics import metrics_for
from tools.fin_providers import FetchRequest, ProviderGuard, ProviderHttp
from tools.fin_yahoo import PERIOD1, PERIOD2, YahooAdapter

YAHOO = "https://query2.finance.yahoo.com"
AV = "https://www.alphavantage.co/query"


def req(
    statement: str = "income",
    kind: str = "annual",
    count: int = 5,
    ticker: str = "MSFT",
    *,
    ratios: bool = False,
) -> FetchRequest:
    return FetchRequest(
        ticker=ticker,
        statement_type="ratios" if ratios else statement,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        count=count,
        metrics=metrics_for("income") + metrics_for("balance")
        if ratios
        else metrics_for(statement),  # type: ignore[arg-type]
        want_ratios=ratios,
    )


@asynccontextmanager
async def yahoo(clock: FakeClock, sleeper: FakeSleeper) -> AsyncIterator[YahooAdapter]:
    async with make_rig(clock, sleeper) as rig, httpx.AsyncClient() as client:
        guard = ProviderGuard("yahoo", governor=rig.governor, limiter=rig.limiter)
        yield YahooAdapter(
            ProviderHttp("yahoo", guard, client, headers={"User-Agent": "ARA-1/test"}), clock=clock
        )


@asynccontextmanager
async def av(
    clock: FakeClock, sleeper: FakeSleeper, *, enabled: bool = True, settings: Any = None
) -> AsyncIterator[tuple[AlphaVantageAdapter, Any]]:
    async with (
        make_rig(clock, sleeper, enable_alphavantage=enabled) as rig,
        httpx.AsyncClient() as client,
    ):
        guard = ProviderGuard("alphavantage", governor=rig.governor, limiter=rig.limiter)
        yield (
            AlphaVantageAdapter(
                ProviderHttp("alphavantage", guard, client),
                settings or fin_settings(),
                clock=clock,
            ),
            rig,
        )


# =========================================================================== Yahoo, real payloads
async def test_the_real_msft_annual_income_parses_with_yahoos_four_periods(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("yahoo__MSFT__income__A"):
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            fetch = await adapter.fetch(req())
    assert fetch.provider == "yahoo"
    assert [p.end for p in fetch.periods] == [
        date(2026, 6, 30),
        date(2025, 6, 30),
        date(2024, 6, 30),
        date(2023, 6, 30),
    ]
    assert fetch.limited_by is not None
    assert "4" in fetch.limited_by
    assert fetch.requested == 5
    assert all(p.currency == "USD" for p in fetch.periods)


async def test_values_are_exact_base_units_with_the_display_scale_kept_separately(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("yahoo__MSFT__income__A"):
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            fetch = await adapter.fetch(req())
    values = {v.metric: v for v in fetch.periods[0].values}
    revenue = values["Revenue"]
    assert revenue.value == Decimal("331839000000.0")
    assert revenue.reported_scale is Scale.BILLIONS
    assert revenue.as_reported == "331.84B"
    assert revenue.source_field == "annualTotalRevenue"
    assert values["EPSDiluted"].reported_scale is None, "a per-share figure has no scale suffix"
    assert values["EPSDiluted"].unit is Unit.PER_SHARE
    assert values["SharesDiluted"].reported_scale is Scale.BILLIONS
    assert values["SharesDiluted"].unit is Unit.SHARES


async def test_the_request_is_identical_on_every_run_so_a_cassette_can_match_it(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The window is fixed, not derived from the clock; and ends in 2050, not 2100."""
    with replay("yahoo__MSFT__income__A") as played:
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            await adapter.fetch(req())
    params = played.requests[0].url.params
    assert params["period1"] == PERIOD1
    assert params["period2"] == PERIOD2
    assert PERIOD2 == "2524608000", "a year-2100 window returns the same empty 200 as a bad symbol"
    assert params["type"].startswith("annualTotalRevenue")
    assert played.requests[0].headers["user-agent"] == "ARA-1/test"


async def test_yahoo_snaps_52_53_week_period_ends_to_the_month_end() -> None:
    """Real: Apple's fiscal year ended 27 Sep 2025, which Yahoo reports as 30 Sep."""
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    with replay("yahoo__AAPL__income__A"):
        async with yahoo(clock, sleeper) as adapter:
            fetch = await adapter.fetch(req(ticker="AAPL"))
    assert fetch.periods[0].end == date(2025, 9, 30)


async def test_quarterly_requests_use_three_month_periods(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("yahoo__MSFT__income__Q") as played:
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            fetch = await adapter.fetch(req(kind="quarterly", count=5))
    assert played.requests[0].url.params["type"].startswith("quarterlyTotalRevenue")
    assert len(fetch.periods) == 5
    assert fetch.limited_by is None


async def test_the_unofficial_status_is_disclosed_on_every_result(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("yahoo__MSFT__income__A"):
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            fetch = await adapter.fetch(req())
    assert any("unofficial" in note for note in fetch.notes)
    assert adapter.profile.official is False
    assert adapter.profile.exact_dates is False


async def test_per_share_values_that_the_display_rounds_are_not_flagged_as_inconsistent() -> None:
    """Real: NVDA's raw EPS 0.176 is displayed '0.18'; a flat 1% check called it a mismatch."""
    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    with replay("yahoo__NVDA__income__A"):
        async with yahoo(clock, sleeper) as adapter:
            fetch = await adapter.fetch(req(ticker="NVDA"))
    assert not any("disagreed" in note for note in fetch.notes)


async def test_the_recorded_balance_and_cashflow_payloads_parse_with_flipped_outflows(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("yahoo__MSFT__cashflow__A"):
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            fetch = await adapter.fetch(req("cashflow"))
    values = {v.metric: v.value for v in fetch.periods[0].values}
    assert values["CapitalExpenditure"] == Decimal("115948000000.0")
    assert values["DividendsPaid"] > 0
    with replay("yahoo__MSFT__balance__A"):
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            balance = await adapter.fetch(req("balance"))
    assert {"TotalAssets", "Cash"} <= {v.metric for v in balance.periods[0].values}


async def test_an_unknown_symbol_is_an_empty_200_reported_as_entity_not_found(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real: ZZZZ is HTTP 200 with series that carry a meta and no data."""
    with replay("yahoo__ZZZZ__income__A"):
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            with pytest.raises(EntityNotFoundError) as caught:
                await adapter.fetch(req(ticker="ZZZZ"))
    assert caught.value.error_class is ErrorClass.QUALITY


# =========================================================================== Yahoo, synthetic
def yahoo_payload(rows: list[Any], type_name: str = "annualTotalRevenue") -> dict[str, Any]:
    return {
        "timeseries": {
            "result": [{"meta": {"symbol": ["X"], "type": [type_name]}, type_name: rows}],
            "error": None,
        }
    }


def yahoo_row(raw: Any = 100.0, fmt: str = "100.00", **extra: Any) -> dict[str, Any]:
    return {
        "asOfDate": "2025-06-30",
        "periodType": "12M",
        "currencyCode": "USD",
        "reportedValue": {"raw": raw, "fmt": fmt},
        **extra,
    }


async def yahoo_with(clock: FakeClock, sleeper: FakeSleeper, response: httpx.Response) -> Any:
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=YAHOO).mock(return_value=response)
        async with yahoo(clock, sleeper) as adapter:
            return await adapter.fetch(req())


async def test_null_rows_and_trailing_period_types_are_skipped(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    rows = [None, yahoo_row(periodType="TTM"), yahoo_row(), "junk"]
    fetch = await yahoo_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=yahoo_payload(rows))
    )
    assert len(fetch.periods) == 1
    assert fetch.periods[0].values[0].value == Decimal("100.0")


async def test_a_display_string_off_by_a_magnitude_is_noted_and_the_raw_value_wins(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Synthetic: raw 72,361,000,000 beside '72.36M' - a thousand-fold unit contradiction."""
    rows = [yahoo_row(raw=72361000000.0, fmt="72.36M")]
    fetch = await yahoo_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=yahoo_payload(rows))
    )
    assert any("disagreed for Revenue" in note for note in fetch.notes)
    assert fetch.periods[0].values[0].value == Decimal("72361000000.0")


@pytest.mark.parametrize(
    "row",
    [
        {"asOfDate": "not-a-date", "periodType": "12M", "reportedValue": {"raw": 1}},
        {"asOfDate": "2025-06-30", "periodType": "12M"},
        {"asOfDate": "2025-06-30", "periodType": "12M", "reportedValue": {"raw": None}},
        {"asOfDate": "2025-06-30", "periodType": "12M", "reportedValue": {"raw": "abc"}},
    ],
)
async def test_rows_missing_a_date_or_a_numeric_value_are_skipped(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, row: dict[str, Any]
) -> None:
    good = yahoo_row()
    fetch = await yahoo_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=yahoo_payload([row, good]))
    )
    assert len(fetch.periods) == 1


async def test_an_unparseable_display_string_is_kept_as_text_with_no_scale(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch = await yahoo_with(
        fake_clock,
        fake_sleeper,
        httpx.Response(200, json=yahoo_payload([yahoo_row(fmt="n/a")])),
    )
    value = fetch.periods[0].values[0]
    assert value.as_reported == "n/a"
    assert value.reported_scale is None


@pytest.mark.parametrize(
    "payload",
    [
        {"nope": 1},
        [],
        {"timeseries": "x"},
        {"timeseries": {"result": "x", "error": None}},
        {"timeseries": {"result": [], "error": {"code": "Not Found"}}},
    ],
)
async def test_a_body_that_is_not_a_timeseries_result_is_a_schema_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, payload: object
) -> None:
    with pytest.raises(SchemaValidationError):
        await yahoo_with(fake_clock, fake_sleeper, httpx.Response(200, json=payload))


async def test_series_without_a_type_name_or_for_an_unrequested_type_are_ignored(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    payload = {
        "timeseries": {
            "result": [
                {"meta": {}},
                {"meta": {"type": []}},
                {"meta": {"type": ["annualSomethingElse"]}, "annualSomethingElse": [yahoo_row()]},
                {"meta": {"type": ["annualTotalRevenue"]}, "annualTotalRevenue": [yahoo_row()]},
                "junk",
            ],
            "error": None,
        }
    }
    fetch = await yahoo_with(fake_clock, fake_sleeper, httpx.Response(200, json=payload))
    assert len(fetch.periods) == 1


async def test_yahoo_throttling_is_a_rate_limit_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real behaviour (observed): a generic User-Agent gets HTTP 429 'Edge: Too Many Requests'."""
    with pytest.raises(ToolRateLimitError):
        await yahoo_with(
            fake_clock, fake_sleeper, httpx.Response(429, text="Edge: Too Many Requests")
        )


async def test_a_non_json_200_is_a_schema_error_not_a_crash(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(SchemaValidationError, match="non-JSON"):
        await yahoo_with(fake_clock, fake_sleeper, httpx.Response(200, text="<html>x</html>"))


async def test_yahoo_requests_are_paced_at_the_configured_one_per_second(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=YAHOO).mock(
            return_value=httpx.Response(200, json=yahoo_payload([yahoo_row()]))
        )
        async with yahoo(fake_clock, fake_sleeper) as adapter:
            for _ in range(3):
                await adapter.fetch(req())
    assert fake_sleeper.total == pytest.approx(2.0), "three requests at 1/s: two one-second waits"


# =========================================================================== Alpha Vantage, real
async def test_the_real_ibm_income_statement_parses_and_none_strings_are_skipped(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("alphavantage__IBM__income__A"):
        async with av(fake_clock, fake_sleeper) as (adapter, _):
            fetch = await adapter.fetch(req(ticker="IBM"))
    assert fetch.provider == "alphavantage"
    assert fetch.periods[0].end == date(2025, 12, 31)
    assert fetch.periods[0].currency == "USD"
    values = {v.metric: v for v in fetch.periods[0].values}
    assert values["Revenue"].value == Decimal("67536000000")
    assert values["Revenue"].source_field == "totalRevenue"
    assert "EPSDiluted" not in values, "Alpha Vantage's income statement carries no EPS"


async def test_alpha_vantage_cash_outflows_are_already_positive_and_stay_so(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("alphavantage__IBM__cashflow__A"):
        async with av(fake_clock, fake_sleeper) as (adapter, _):
            fetch = await adapter.fetch(req("cashflow", ticker="IBM"))
    values = {v.metric: v.value for v in fetch.periods[0].values}
    assert values["CapitalExpenditure"] == Decimal("1091000000")
    assert values["DividendsPaid"] == Decimal("6255000000")
    assert "StockRepurchased" not in values, "the string 'None' is missing, not zero"


async def test_balance_sheet_items_parse(fake_clock: FakeClock, fake_sleeper: FakeSleeper) -> None:
    with replay("alphavantage__IBM__balance__A"):
        async with av(fake_clock, fake_sleeper) as (adapter, _):
            fetch = await adapter.fetch(req("balance", ticker="IBM"))
    assert {"TotalAssets", "TotalLiabilities"} <= {v.metric for v in fetch.periods[0].values}


async def test_a_ratios_request_costs_two_requests_because_each_statement_is_separate(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("alphavantage__IBM__income__A", "alphavantage__IBM__balance__A") as played:
        async with av(fake_clock, fake_sleeper) as (adapter, rig):
            await adapter.fetch(req(ratios=True, ticker="IBM"))
            used = rig.governor.store.used("alphavantage", "requests", "day")
    assert len(played.requests) == 2
    assert used == 2, "the 25-per-day allowance is charged per request"


async def test_the_demo_key_on_another_symbol_is_an_auth_error_not_empty_data(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real: HTTP 200 {"Information": "The **demo** API key is for demo purposes only..."}."""
    with replay("alphavantage__MSFT__demo"):
        async with av(fake_clock, fake_sleeper) as (adapter, _):
            with pytest.raises(ToolAuthError, match="demo key serves only IBM"):
                await adapter.fetch(req(ticker="MSFT"))


# =========================================================================== Alpha Vantage, guards
async def test_alpha_vantage_is_disabled_by_default_and_refuses_before_any_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """``config/budgets.yaml`` ships it disabled (no key configured); a chain skips it."""
    with respx.mock(assert_all_called=False) as router:
        route = router.get(url__startswith=AV).mock(return_value=httpx.Response(200, json={}))
        async with av(fake_clock, fake_sleeper, enabled=False) as (adapter, _):
            with pytest.raises(ConfigError, match="disabled"):
                await adapter.fetch(req(ticker="IBM"))
    assert route.call_count == 0


async def test_a_missing_key_is_a_config_error_before_any_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with av(fake_clock, fake_sleeper, settings=fin_settings(alphavantage_api_key=None)) as (
        adapter,
        _,
    ):
        with pytest.raises(ConfigError, match="ALPHAVANTAGE_API_KEY"):
            await adapter.fetch(req(ticker="IBM"))


async def av_with(clock: FakeClock, sleeper: FakeSleeper, body: Any) -> Any:
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=AV).mock(return_value=httpx.Response(200, json=body))
        async with av(clock, sleeper) as (adapter, _rig):
            return await adapter.fetch(req(ticker="IBM"))


RATE_LIMIT_MESSAGES = [
    {"Information": "Thank you! Our standard API rate limit is 25 requests per day."},
    {"Note": "Thank you for using Alpha Vantage! Our standard API call frequency is 5 per minute."},
]


@pytest.mark.parametrize("message", RATE_LIMIT_MESSAGES)
async def test_a_rate_limit_message_in_a_200_is_a_quota_error_and_exhausts_the_provider(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, message: dict[str, str]
) -> None:
    """Synthetic (real wording needs the key exhausted): never read as data, never retried."""
    with respx.mock(assert_all_called=False) as router:
        route = router.get(url__startswith=AV).mock(return_value=httpx.Response(200, json=message))
        async with av(fake_clock, fake_sleeper) as (adapter, rig):
            with pytest.raises(QuotaExhaustedError):
                await adapter.fetch(req(ticker="IBM"))
            with pytest.raises(QuotaExhaustedError, match="exhausted"):
                await adapter.fetch(req(ticker="IBM"))
            with pytest.raises(QuotaExhaustedError):
                rig.governor.check("alphavantage")
    assert route.call_count == 1, "the second call was refused locally"


async def test_an_error_message_body_is_entity_not_found(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(EntityNotFoundError):
        await av_with(fake_clock, fake_sleeper, {"Error Message": "Invalid API call."})


async def test_an_empty_object_is_entity_not_found(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(EntityNotFoundError):
        await av_with(fake_clock, fake_sleeper, {})


async def test_an_invalid_key_message_is_an_auth_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(ToolAuthError, match="rejected"):
        await av_with(fake_clock, fake_sleeper, {"Information": "Invalid API key."})


async def test_an_unrecognised_message_is_a_schema_error_not_a_silent_success(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(SchemaValidationError, match="unrecognised message"):
        await av_with(fake_clock, fake_sleeper, {"Weird": "something new"})


@pytest.mark.parametrize("body", [[1, 2], "text", 5])
async def test_a_non_object_body_is_a_schema_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, body: object
) -> None:
    with pytest.raises(SchemaValidationError):
        await av_with(fake_clock, fake_sleeper, body)


async def test_a_payload_with_reports_of_the_wrong_kind_is_a_schema_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(SchemaValidationError, match="no report list"):
        await av_with(fake_clock, fake_sleeper, {"annualReports": "x", "symbol": "IBM"})


async def test_report_rows_without_a_date_or_with_bad_numbers_are_skipped(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    body = {
        "annualReports": [
            {"totalRevenue": "5"},
            {"fiscalDateEnding": "bad", "totalRevenue": "5"},
            {"fiscalDateEnding": "2025-12-31", "reportedCurrency": "usd", "totalRevenue": "abc"},
            {"fiscalDateEnding": "2024-12-31", "reportedCurrency": "USD", "totalRevenue": "7"},
            "junk",
        ]
    }
    fetch = await av_with(fake_clock, fake_sleeper, body)
    by_end = {p.end: p for p in fetch.periods}
    assert by_end[date(2024, 12, 31)].values[0].value == Decimal(7)
    assert by_end[date(2025, 12, 31)].values == []
    assert by_end[date(2025, 12, 31)].currency is None


async def test_a_value_with_no_display_string_has_no_reported_scale(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    row = yahoo_row()
    row["reportedValue"] = {"raw": 100.0}
    fetch = await yahoo_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=yahoo_payload([row]))
    )
    value = fetch.periods[0].values[0]
    assert (value.reported_scale, value.as_reported) == (None, None)


async def test_statements_that_hold_no_report_rows_are_a_data_quality_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """A real symbol with empty report lists is not a success with nothing in it."""
    with pytest.raises(DataQualityError, match="no usable annual income periods"):
        await av_with(fake_clock, fake_sleeper, {"symbol": "IBM", "annualReports": []})
