"""Tests for the FMP adapter (:mod:`tools.fin_fmp`).

Happy paths run against FMP's **real recorded responses**; so do the two failures that can be
provoked without misbehaving (an unknown symbol, which FMP answers with HTTP 402, and an invalid
key, 401). Failure modes that cannot be provoked on demand - an exhausted daily allowance, a
vanished field, a corrupt row - use synthetic responses, labelled as such, because inventing them
inside the *adapter* would be faking recovery (CLAUDE.md section 0.2) while inventing them in a
*test* is the point of a test.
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
    EntityNotFoundError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.models.enums import ErrorClass, Unit
from tests.component.fin_support import fin_settings, make_rig, replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_fmp import FMP_MAX_LIMIT, FmpAdapter
from tools.fin_metrics import METRICS, metrics_for
from tools.fin_providers import FetchRequest, ProviderFetch, ProviderGuard, ProviderHttp

BASE = "https://financialmodelingprep.com/stable"


def request(
    statement: str = "income",
    kind: str = "annual",
    count: int = 5,
    ticker: str = "MSFT",
    *,
    ratios: bool = False,
) -> FetchRequest:
    metrics = metrics_for("income") if ratios else metrics_for(statement)  # type: ignore[arg-type]
    return FetchRequest(
        ticker=ticker,
        statement_type="ratios" if ratios else statement,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        count=count,
        metrics=metrics,
        want_ratios=ratios,
    )


@asynccontextmanager
async def adapter(
    clock: FakeClock,
    sleeper: FakeSleeper,
    *,
    settings: Any = None,
    governed: bool = False,
) -> AsyncIterator[tuple[FmpAdapter, ProviderGuard]]:
    """An FMP adapter over a real httpx client; ``governed`` wires the real quota governor."""
    async with make_rig(clock, sleeper) as rig, httpx.AsyncClient() as client:
        guard = ProviderGuard(
            "fmp", governor=rig.governor if governed else None, limiter=rig.limiter
        )
        yield (
            FmpAdapter(
                ProviderHttp("fmp", guard, client),
                settings or fin_settings(),
                clock=clock,
            ),
            guard,
        )


async def fetch_recorded(
    cassette: str, clock: FakeClock, sleeper: FakeSleeper, req: FetchRequest
) -> ProviderFetch:
    with replay(cassette):
        async with adapter(clock, sleeper) as (fmp, _):
            return await fmp.fetch(req)


# =========================================================================== real payloads
async def test_the_real_msft_income_statement_parses_to_five_periods(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch = await fetch_recorded("fmp__MSFT__income__A", fake_clock, fake_sleeper, request())
    assert fetch.provider == "fmp"
    assert [p.end for p in fetch.periods][:2] == [date(2026, 6, 30), date(2025, 6, 30)]
    assert len(fetch.periods) == 5
    assert [p.label for p in fetch.periods][:2] == ["FY2026", "FY2025"]
    assert all(p.currency == "USD" for p in fetch.periods)
    assert fetch.cik == "0000789019"
    assert fetch.retrieved_at == fake_clock.now()
    assert fetch.limited_by is None
    assert fetch.salvaged == 0


async def test_values_are_exact_decimals_in_base_units_with_the_providers_field_name(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch = await fetch_recorded("fmp__MSFT__income__A", fake_clock, fake_sleeper, request())
    values = {v.metric: v for v in fetch.periods[0].values}
    assert values["Revenue"].value == Decimal("331839000000")
    assert values["Revenue"].source_field == "revenue"
    assert values["Revenue"].unit is Unit.CURRENCY
    assert values["Revenue"].gaap is True
    assert values["EPSDiluted"].unit is Unit.PER_SHARE
    assert values["EPSDiluted"].value == Decimal("17.95")
    assert values["SharesDiluted"].unit is Unit.SHARES
    assert values["EBITDA"].gaap is False
    assert all(isinstance(v.value, Decimal) for p in fetch.periods for v in p.values)


async def test_the_api_key_is_sent_but_never_recorded_in_the_fetch_url(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A") as played:
        async with adapter(fake_clock, fake_sleeper) as (fmp, _):
            fetch = await fmp.fetch(request())
    sent = played.requests[0].url.params
    assert sent["apikey"] == "test-fmp-key"
    assert sent["symbol"] == "MSFT"
    assert sent["limit"] == "5"
    assert sent["period"] == "annual"
    assert fetch.url is not None
    assert "apikey" not in fetch.url
    assert "test-fmp-key" not in fetch.url


async def test_asking_for_more_than_five_periods_still_sends_limit_five_and_says_so(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP answers HTTP 402 above 5 (verified live), so the adapter never asks for more."""
    with replay("fmp__MSFT__income__A") as played:
        async with adapter(fake_clock, fake_sleeper) as (fmp, _):
            fetch = await fmp.fetch(request(count=8))
    assert played.requests[0].url.params["limit"] == str(FMP_MAX_LIMIT)
    assert fetch.limited_by is not None
    assert "5" in fetch.limited_by
    assert "8" in fetch.limited_by


async def test_quarterly_requests_use_the_quarter_period_and_label_the_fiscal_quarter(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__Q") as played:
        async with adapter(fake_clock, fake_sleeper) as (fmp, _):
            fetch = await fmp.fetch(request(kind="quarterly", count=5))
    assert played.requests[0].url.params["period"] == "quarter"
    assert [p.label for p in fetch.periods][:3] == ["FY2026Q4", "FY2026Q3", "FY2026Q2"]


async def test_cash_outflows_are_flipped_to_positive_means_spent(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real: FMP says capitalExpenditure -115,948,000,000; the canonical value is positive."""
    fetch = await fetch_recorded(
        "fmp__MSFT__cashflow__A", fake_clock, fake_sleeper, request("cashflow")
    )
    values = {v.metric: v for v in fetch.periods[0].values}
    assert values["CapitalExpenditure"].value == Decimal("115948000000")
    assert values["CapitalExpenditure"].source_field == "capitalExpenditure"
    assert values["DividendsPaid"].value == Decimal("26445000000")
    assert values["StockRepurchased"].value == Decimal("22271000000")
    assert values["OperatingCashFlow"].value == Decimal("182935000000")
    assert values["FreeCashFlow"].value == Decimal("66987000000")
    assert values["FreeCashFlow"].gaap is False


async def test_balance_sheet_items_parse(fake_clock: FakeClock, fake_sleeper: FakeSleeper) -> None:
    fetch = await fetch_recorded(
        "fmp__MSFT__balance__A", fake_clock, fake_sleeper, request("balance")
    )
    names = {v.metric for v in fetch.periods[0].values}
    assert {"TotalAssets", "TotalLiabilities", "ShareholdersEquity", "Cash"} <= names
    total = {v.metric: v.value for v in fetch.periods[0].values}
    assert total["TotalAssets"] > total["TotalLiabilities"] > 0


async def test_ratios_are_fractions_with_the_ratio_unit_and_definition_flags(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch = await fetch_recorded(
        "fmp__MSFT__ratios__A", fake_clock, fake_sleeper, request(ratios=True)
    )
    values = {v.metric: v for v in fetch.periods[0].values}
    assert all(v.unit is Unit.RATIO for v in values.values())
    assert 0 < values["GrossMargin"].value < 1, "a margin is a fraction (0.69), never a percent"
    assert values["GrossMargin"].gaap is None
    assert values["GrossMargin"].source_field == "grossProfitMargin"
    assert values["QuickRatio"].gaap is False, "FMP-defined, so differences are definitions"
    assert values["DividendYield"].value < 1
    assert not any("unit drift" in note for note in fetch.notes), "real yields are consistent"


async def test_the_request_asks_the_ratios_endpoint_for_ratios(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__ratios__A") as played:
        async with adapter(fake_clock, fake_sleeper) as (fmp, _):
            await fmp.fetch(request(ratios=True))
    assert played.requests[0].url.path.endswith("/ratios")


# =========================================================================== real failures
async def test_an_unknown_symbol_is_entity_not_found_because_fmp_says_402_not_404(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real: ZZZZ answers HTTP 402 with \"'symbol' is not available under your subscription\"."""
    with replay("fmp__ZZZZ__income__A"):
        async with adapter(fake_clock, fake_sleeper) as (fmp, _):
            with pytest.raises(EntityNotFoundError) as caught:
                await fmp.fetch(request(ticker="ZZZZ"))
    assert caught.value.error_class is ErrorClass.QUALITY
    assert caught.value.status_code == 402
    message = str(caught.value)
    assert "ZZZZ" in message
    assert "unknown, non-US, or premium-only" in message, "hedged: 402 cannot tell which"
    assert "test-fmp-key" not in message


async def test_an_invalid_key_is_an_auth_error_that_never_repeats_the_key(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Real: FMP answers HTTP 401 \"Invalid API KEY\"."""
    with replay("fmp__badkey__MSFT__income__A"):
        async with adapter(fake_clock, fake_sleeper) as (fmp, _):
            with pytest.raises(ToolAuthError) as caught:
                await fmp.fetch(request())
    assert caught.value.status_code == 401
    assert caught.value.error_class is ErrorClass.PERMANENT
    assert "test-fmp-key" not in str(caught.value)


# =========================================================================== synthetic failures
def rows(*overrides: dict[str, Any]) -> list[dict[str, Any]]:
    """Minimal FMP income rows; each override replaces or adds fields."""
    base = {
        "date": "2025-06-30",
        "symbol": "MSFT",
        "reportedCurrency": "USD",
        "cik": "0000789019",
        "fiscalYear": "2025",
        "period": "FY",
        "revenue": 281724000000,
        "netIncome": 101832000000,
    }
    return [{**base, **override} for override in overrides] or [base]


async def run_with(
    clock: FakeClock,
    sleeper: FakeSleeper,
    response: httpx.Response | Exception,
    *,
    req: FetchRequest | None = None,
    governed: bool = False,
) -> tuple[ProviderFetch, ProviderGuard]:
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=BASE).mock(
            side_effect=response if isinstance(response, Exception) else None,
            return_value=None if isinstance(response, Exception) else response,
        )
        async with adapter(clock, sleeper, governed=governed) as (fmp, guard):
            return await fmp.fetch(req or request()), guard


async def test_a_limit_parameter_the_plan_forbids_is_an_auth_error_not_a_missing_symbol(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Synthetic (wording from the live 402 for limit=10): the other flavour of 402."""
    body = (
        "Premium Query Parameter: 'Special Parameters : "
        "The values for 'limit' must be between 0 and 5"
    )
    with pytest.raises(ToolAuthError, match="does not include"):
        await run_with(fake_clock, fake_sleeper, httpx.Response(402, text=body))


async def test_a_429_is_a_quota_error_and_marks_the_provider_exhausted(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Synthetic: the daily allowance cannot be spent on demand. The next call must be skipped."""
    with respx.mock(assert_all_called=False) as router:
        route = router.get(url__startswith=BASE).mock(return_value=httpx.Response(429, text="slow"))
        async with adapter(fake_clock, fake_sleeper, governed=True) as (fmp, _guard):
            with pytest.raises(QuotaExhaustedError) as caught:
                await fmp.fetch(request())
            assert caught.value.error_class is ErrorClass.QUOTA
            with pytest.raises(QuotaExhaustedError, match="exhausted"):
                await fmp.fetch(request())
    assert route.call_count == 1, "the second call was refused locally, spending no request"


async def test_a_limit_reach_message_is_a_quota_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Synthetic: FMP has answered 200 with an Error Message about limits on older plans."""
    body = {"Error Message": "Limit Reach . Please upgrade your plan"}
    with pytest.raises(QuotaExhaustedError):
        await run_with(fake_clock, fake_sleeper, httpx.Response(200, json=body))


async def test_an_error_object_about_the_key_is_an_auth_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(ToolAuthError):
        await run_with(
            fake_clock, fake_sleeper, httpx.Response(200, json={"Error Message": "Invalid API KEY"})
        )


@pytest.mark.parametrize("payload", [{"unexpected": 1}, "a string", 42, None])
async def test_a_body_that_is_not_a_list_of_periods_is_a_schema_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, payload: object
) -> None:
    with pytest.raises(SchemaValidationError):
        await run_with(fake_clock, fake_sleeper, httpx.Response(200, json=payload))


async def test_an_empty_list_is_entity_not_found(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(EntityNotFoundError, match="no income periods"):
        await run_with(fake_clock, fake_sleeper, httpx.Response(200, json=[]))


async def test_unusable_rows_are_salvaged_around_not_fatal(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Schema drift: one good row among a bad date, a missing date and a non-object."""
    payload = [*rows({}), {"date": "garbage", "revenue": 1}, {"revenue": 2}, "junk"]
    fetch, _ = await run_with(fake_clock, fake_sleeper, httpx.Response(200, json=payload))
    assert len(fetch.periods) == 1
    assert fetch.salvaged == 2
    assert any("2 FMP row(s) were unusable" in note for note in fetch.notes)


async def test_a_payload_with_no_usable_row_is_a_schema_error_naming_its_fields(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with pytest.raises(SchemaValidationError) as caught:
        await run_with(
            fake_clock, fake_sleeper, httpx.Response(200, json=[{"when": "2025", "revenue": 1}])
        )
    assert caught.value.context["fields"] == ["revenue", "when"]


async def test_a_field_that_vanishes_from_every_row_is_named_as_suspected_drift(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    payload = [
        {k: v for k, v in row.items() if k != "revenue"} for row in rows({}, {"date": "2024-06-30"})
    ]
    fetch, _ = await run_with(fake_clock, fake_sleeper, httpx.Response(200, json=payload))
    drift = [n for n in fetch.notes if "schema drift suspected" in n]
    assert drift
    assert "revenue" in drift[0]
    assert len(fetch.periods) == 2, "the rest of the data is still returned"


async def test_one_non_numeric_value_costs_one_datapoint_not_the_period(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch, _ = await run_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=rows({"revenue": "abc"}))
    )
    names = {v.metric for v in fetch.periods[0].values}
    assert "Revenue" not in names
    assert "NetIncome" in names
    assert any("non-numeric value for revenue" in n for n in fetch.notes)


async def test_a_row_without_a_fiscal_year_still_parses_and_leaves_the_label_to_the_resolver(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch, _ = await run_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=rows({"fiscalYear": None}))
    )
    assert fetch.periods[0].label is None


@pytest.mark.parametrize("currency", [None, "usd", "US", "", 5])
async def test_an_unsound_currency_is_dropped_not_guessed(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, currency: object
) -> None:
    fetch, _ = await run_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=rows({"reportedCurrency": currency}))
    )
    assert fetch.periods[0].currency is None


async def test_a_disagreeing_dividend_yield_pair_is_noted_as_possible_unit_drift(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Synthetic: if the fraction and the percentage ever disagreed, a 100x error would follow."""
    row = {"date": "2025-06-30", "dividendYield": 0.5, "dividendYieldPercentage": 0.71}
    fetch, _ = await run_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=[row]), req=request(ratios=True)
    )
    assert any("unit drift" in note for note in fetch.notes)


async def test_ratio_rows_without_ratio_fields_are_reported_as_drift(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    fetch, _ = await run_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=rows({})), req=request(ratios=True)
    )
    assert any(
        "schema drift suspected" in note and "grossProfitMargin" in note for note in fetch.notes
    )


async def test_a_missing_api_key_is_a_config_error_before_any_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.get(url__startswith=BASE).mock(return_value=httpx.Response(200, json=[]))
        async with adapter(fake_clock, fake_sleeper, settings=fin_settings(fmp_api_key=None)) as (
            fmp,
            _,
        ):
            with pytest.raises(ConfigError, match="FMP_API_KEY"):
                await fmp.fetch(request())
    assert route.call_count == 0


async def test_a_spent_allowance_refuses_the_request_before_it_is_made(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.get(url__startswith=BASE).mock(return_value=httpx.Response(200, json=rows()))
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as client:
            rig.governor.consume("fmp", requests=250)
            fmp = FmpAdapter(
                ProviderHttp("fmp", ProviderGuard("fmp", governor=rig.governor), client),
                fin_settings(),
                clock=fake_clock,
            )
            with pytest.raises(QuotaExhaustedError, match="allowance"):
                await fmp.fetch(request())
    assert route.call_count == 0


async def test_every_request_is_counted_against_the_daily_allowance(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=BASE).mock(return_value=httpx.Response(200, json=rows()))
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as client:
            fmp = FmpAdapter(
                ProviderHttp("fmp", ProviderGuard("fmp", governor=rig.governor), client),
                fin_settings(),
                clock=fake_clock,
            )
            before = rig.governor.store.used("fmp", "requests", "day")
            await fmp.fetch(request())
            await fmp.fetch(request())
            assert rig.governor.store.used("fmp", "requests", "day") == before + 2


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.ReadTimeout("slow"), ToolTimeoutError),
        (httpx.ConnectError("refused"), ToolUnavailableError),
    ],
)
async def test_transport_failures_are_typed_and_still_counted(
    fake_clock: FakeClock,
    fake_sleeper: FakeSleeper,
    failure: Exception,
    error: type[Exception],
) -> None:
    """A request that timed out may still have reached FMP, so it is billed."""
    with respx.mock(assert_all_called=False) as router:
        router.get(url__startswith=BASE).mock(side_effect=failure)
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as client:
            fmp = FmpAdapter(
                ProviderHttp("fmp", ProviderGuard("fmp", governor=rig.governor), client),
                fin_settings(),
                clock=fake_clock,
            )
            with pytest.raises(error):
                await fmp.fetch(request())
            assert rig.governor.store.used("fmp", "requests", "day") == 1


@pytest.mark.parametrize(
    ("status", "error"),
    [(500, ToolUnavailableError), (503, ToolUnavailableError), (403, ToolAuthError)],
)
async def test_other_statuses_use_the_shared_mapping(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, status: int, error: type[Exception]
) -> None:
    with pytest.raises(error):
        await run_with(fake_clock, fake_sleeper, httpx.Response(status, text="x"))


async def test_a_429_is_quota_not_a_plain_rate_limit_for_fmp(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """FMP has no per-minute limit documented, so a 429 means the allowance (and is not retried)."""
    with pytest.raises(QuotaExhaustedError):
        await run_with(fake_clock, fake_sleeper, httpx.Response(429))
    assert not issubclass(QuotaExhaustedError, ToolRateLimitError)


def test_the_metric_table_has_an_fmp_name_for_most_metrics() -> None:
    """A guard on the table: FMP is the primary, so it should cover nearly everything."""
    covered = [m for m in METRICS if m.fmp]
    assert len(covered) >= len(METRICS) - 1


async def test_an_error_object_that_mentions_a_limit_without_the_phrase_limit_reach_is_quota(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The dict path is separate from the status path: other wordings of 'limit' still count."""
    body = {"Error Message": "Your daily limit has been exceeded"}
    with pytest.raises(QuotaExhaustedError, match="reported a limit"):
        await run_with(fake_clock, fake_sleeper, httpx.Response(200, json=body))


async def test_a_null_ratio_field_is_skipped_rather_than_stored_as_zero(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    row = {"date": "2025-06-30", "grossProfitMargin": 0.69, "currentRatio": None}
    fetch, _ = await run_with(
        fake_clock, fake_sleeper, httpx.Response(200, json=[row]), req=request(ratios=True)
    )
    assert {v.metric for v in fetch.periods[0].values} == {"GrossMargin"}
