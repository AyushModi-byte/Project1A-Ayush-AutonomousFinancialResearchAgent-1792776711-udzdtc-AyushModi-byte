"""Tests for the tool's own logic (:mod:`tools.financial_api`) with stub provider adapters.

What the recordings cannot easily produce is tested here: which provider failed and how the others
carried on, which typed error escapes when *all* fail (the executor classifies on it), exactly which
metrics each adapter is asked for, and the contract of the tool's schema. Each stub says what its
"provider" returned, so a test reads as a scenario.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from ara.errors import (
    AraError,
    EntityNotFoundError,
    QuotaExhaustedError,
    ToolAuthError,
    ToolUnavailableError,
)
from ara.models.enums import DocType, ToolStatus, Unit
from tests.component.fin_support import fin_settings
from tests.fixtures.tools import FakeClock
from tools.fin_models import MAX_YEARS, FinancialData, FinancialDataArgs
from tools.fin_providers import FetchRequest, ProviderFetch, RawPeriod, RawValue
from tools.financial_api import FinancialDataApiTool

END = date(2026, 6, 30)


def val(metric: str, value: str, unit: Unit = Unit.CURRENCY, **extra: Any) -> RawValue:
    return RawValue(
        metric=metric,
        value=Decimal(value),
        unit=unit,
        source_field="f",
        gaap=True,
        **extra,
    )


def good(provider: str, *periods: RawPeriod, **extra: Any) -> ProviderFetch:
    """A provider that returned everything it was asked for, unless ``requested`` says otherwise."""
    rows = list(periods) or [RawPeriod(end=END, currency="USD", values=[val("Revenue", "100")])]
    return ProviderFetch(
        provider=provider,  # type: ignore[arg-type]
        periods=rows,
        requested=extra.pop("requested", len(rows)),
        url=f"https://example.test/{provider}",
        retrieved_at=FakeClock().now(),
        **extra,
    )


class Stub:
    """A provider adapter that returns a prepared fetch, or raises a prepared error."""

    def __init__(self, outcome: ProviderFetch | Exception) -> None:
        self.outcome = outcome
        self.requests: list[FetchRequest] = []

    async def fetch(self, request: FetchRequest) -> ProviderFetch:
        self.requests.append(request)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def tool(**adapters: Stub) -> FinancialDataApiTool:
    return FinancialDataApiTool(adapters, clock=FakeClock())  # type: ignore[arg-type]


async def call(t: FinancialDataApiTool, **args: Any) -> tuple[Any, FinancialData]:
    args.setdefault("ticker", "msft")
    args.setdefault("statement_type", "income")
    args.setdefault("period", "annual")
    args.setdefault("years", 5)
    result = await t.run(FinancialDataArgs.model_validate(args))
    return result, FinancialData.model_validate(result.data)


# =========================================================================== one provider
async def test_one_provider_answers_ok_and_the_payload_revalidates() -> None:
    """The pipeline validates every result against the output model; the dump must load."""
    result, data = await call(tool(fmp=Stub(good("fmp"))))
    assert result.status is ToolStatus.OK
    assert data.company.ticker == "MSFT", "tickers are upper-cased"
    assert [p.provider for p in data.providers] == ["fmp"]
    assert data.providers[0].status == "ok"
    assert data.providers[0].tier == 2
    assert data.providers[0].official is True
    assert data.datapoints[0].quantity.value == Decimal(100)
    assert data.reconciliation == ()


async def test_a_single_providers_fault_raises_its_own_typed_error() -> None:
    """P34 skips on the *type*: a spent quota is a skip, an unknown ticker is data quality."""
    err = QuotaExhaustedError("FMP spent", tool="financial_data_api")
    with pytest.raises(QuotaExhaustedError) as caught:
        await call(tool(fmp=Stub(err)))
    assert caught.value is err


# =========================================================================== several providers
async def test_a_failed_secondary_provider_is_reported_and_the_rest_still_answer() -> None:
    boom = ToolUnavailableError("yahoo down", tool="financial_data_api", status_code=503)
    result, data = await call(
        tool(fmp=Stub(good("fmp")), yahoo=Stub(boom)), providers=["fmp", "yahoo"]
    )
    assert result.status is ToolStatus.PARTIAL
    statuses = {p.provider: p for p in data.providers}
    assert statuses["fmp"].status == "ok"
    assert statuses["yahoo"].status == "error"
    assert statuses["yahoo"].error_class == "transient"
    assert statuses["yahoo"].error == "yahoo down"
    assert statuses["yahoo"].periods_returned == 0
    assert data.datapoints, "FMP's data is still delivered"


async def test_when_every_provider_fails_the_first_ones_error_is_raised() -> None:
    first = QuotaExhaustedError("FMP spent", tool="financial_data_api")
    second = EntityNotFoundError("Yahoo has nothing", tool="financial_data_api")
    with pytest.raises(QuotaExhaustedError) as caught:
        await call(tool(fmp=Stub(first), yahoo=Stub(second)), providers=["fmp", "yahoo"])
    assert caught.value is first


async def test_the_first_error_follows_the_callers_order_not_a_fixed_one() -> None:
    first = EntityNotFoundError("nothing", tool="financial_data_api")
    second = ToolAuthError("bad key", tool="financial_data_api")
    with pytest.raises(EntityNotFoundError):
        await call(tool(fmp=Stub(second), yahoo=Stub(first)), providers=["yahoo", "fmp"])


async def test_a_defect_in_an_adapter_is_not_swallowed_as_a_provider_failure() -> None:
    """A non-``AraError`` is a bug, not a data condition: it must surface, not degrade quietly."""
    with pytest.raises(RuntimeError, match="adapter bug"):
        await call(
            tool(fmp=Stub(good("fmp")), yahoo=Stub(RuntimeError("adapter bug"))),
            providers=["fmp", "yahoo"],
        )


async def test_provider_reports_follow_the_requested_order() -> None:
    _, data = await call(
        tool(fmp=Stub(good("fmp")), sec_xbrl=Stub(good("sec_xbrl")), yahoo=Stub(good("yahoo"))),
        providers=["yahoo", "sec_xbrl", "fmp"],
    )
    assert [p.provider for p in data.providers] == ["yahoo", "sec_xbrl", "fmp"]


async def test_reconciliation_runs_only_with_two_or_more_providers_and_can_be_turned_off() -> None:
    adapters = {"fmp": Stub(good("fmp")), "yahoo": Stub(good("yahoo"))}
    _, both = await call(tool(**adapters), providers=["fmp", "yahoo"])
    assert len(both.reconciliation) == 1
    assert both.reconciliation[0].status == "match"
    _, off = await call(tool(**adapters), providers=["fmp", "yahoo"], reconcile=False)
    assert off.reconciliation == ()
    _, single = await call(tool(fmp=Stub(good("fmp"))), providers=["fmp"])
    assert single.reconciliation == ()


async def test_a_provider_that_returned_fewer_periods_than_asked_is_partial() -> None:
    fetch = good("yahoo", requested=5, limited_by="Yahoo returned 1 annual period(s)")
    result, data = await call(
        tool(fmp=Stub(good("fmp")), yahoo=Stub(fetch)), providers=["fmp", "yahoo"]
    )
    report = {p.provider: p for p in data.providers}["yahoo"]
    assert report.status == "partial"
    assert report.limited_by == "Yahoo returned 1 annual period(s)"
    assert result.status is ToolStatus.PARTIAL


async def test_salvaged_rows_make_a_provider_partial() -> None:
    result, data = await call(tool(fmp=Stub(good("fmp", salvaged=2))))
    assert data.providers[0].status == "partial"
    assert result.status is ToolStatus.PARTIAL


async def test_missing_periods_are_listed_and_make_the_result_partial() -> None:
    a = RawPeriod(end=date(2026, 6, 30), currency="USD", values=[val("Revenue", "1")])
    b = RawPeriod(end=date(2025, 6, 30), currency="USD", values=[val("Revenue", "1")])
    result, data = await call(
        tool(fmp=Stub(good("fmp", a, b)), yahoo=Stub(good("yahoo", a))),
        providers=["fmp", "yahoo"],
        years=2,
    )
    assert data.missing_periods == ("yahoo: FY2025",)
    assert result.status is ToolStatus.PARTIAL


async def test_a_result_with_no_datapoints_is_partial_not_a_quiet_success() -> None:
    result, data = await call(tool(fmp=Stub(good("fmp"))), metrics=["NetIncome"])
    assert data.datapoints == ()
    assert result.status is ToolStatus.PARTIAL


async def test_provider_notes_are_prefixed_with_their_provider() -> None:
    _, data = await call(tool(fmp=Stub(good("fmp", notes=["schema drift suspected: x"]))))
    assert "fmp: schema drift suspected: x" in data.notes


# =========================================================================== what is requested
async def test_the_request_counts_periods_per_the_period_kind() -> None:
    stub = Stub(good("fmp"))
    await call(tool(fmp=stub), period="annual", years=3)
    await call(tool(fmp=stub), period="quarterly", years=3)
    assert [r.count for r in stub.requests] == [3, 12]
    assert [r.kind for r in stub.requests] == ["annual", "quarterly"]
    assert stub.requests[0].ticker == "MSFT"


async def test_each_statement_asks_only_for_its_own_metrics() -> None:
    stub = Stub(good("fmp"))
    await call(tool(fmp=stub), statement_type="balance")
    assert {m.statement for m in stub.requests[0].metrics} == {"balance"}
    assert stub.requests[0].want_ratios is False


async def test_free_cash_flow_pulls_in_its_two_inputs_even_with_a_metric_filter() -> None:
    stub = Stub(good("fmp"))
    await call(tool(fmp=stub), statement_type="cashflow", metrics=["FreeCashFlow"])
    assert {m.name for m in stub.requests[0].metrics} == {
        "FreeCashFlow",
        "OperatingCashFlow",
        "CapitalExpenditure",
    }


async def test_ratios_ask_for_exactly_the_statement_lines_the_derivations_need() -> None:
    stub = Stub(good("fmp"))
    await call(tool(fmp=stub), statement_type="ratios")
    request = stub.requests[0]
    assert request.want_ratios is True
    assert {m.name for m in request.metrics} == {
        "GrossProfit",
        "Revenue",
        "OperatingIncome",
        "NetIncome",
        "TotalCurrentAssets",
        "TotalCurrentLiabilities",
    }


async def test_a_ratio_filter_narrows_the_inputs() -> None:
    stub = Stub(good("fmp"))
    await call(tool(fmp=stub), statement_type="ratios", metrics=["CurrentRatio"])
    assert {m.name for m in stub.requests[0].metrics} == {
        "TotalCurrentAssets",
        "TotalCurrentLiabilities",
    }


async def test_a_request_with_only_unknown_metrics_returns_the_statement_with_a_note() -> None:
    stub = Stub(good("fmp"))
    result, data = await call(tool(fmp=stub), metrics=["TotalAssets", "eps"])
    assert result is not None
    assert len(stub.requests[0].metrics) > 1
    note = next(n for n in data.notes if "not fetched as named" in n)
    assert "'TotalAssets' is a balance metric" in note, "a balance metric is not an income metric"
    assert "NetIncome" in note, "the valid names are listed"
    assert "whole statement" in note


async def test_unknown_names_beside_a_known_one_are_dropped_with_a_note() -> None:
    stub = Stub(good("fmp"))
    result, data = await call(tool(fmp=stub), metrics=["Revenue", "eps", "operatingMargin"])
    assert result is not None
    assert {m.name for m in stub.requests[0].metrics} == {"Revenue"}
    assert any("not fetched as named" in n and "operatingMargin" in n for n in data.notes)


async def test_a_ratio_name_is_valid_only_for_the_ratios_statement() -> None:
    _, income = await call(tool(fmp=Stub(good("fmp"))), metrics=["GrossMargin"])
    assert any("not fetched as named" in n and "GrossMargin" in n for n in income.notes)
    result, ratios = await call(
        tool(fmp=Stub(good("fmp"))), statement_type="ratios", metrics=["GrossMargin"]
    )
    assert result is not None
    assert not any("not fetched as named" in n for n in ratios.notes)


async def test_the_wrong_argument_model_is_a_defect() -> None:
    class Other(BaseModel):
        x: int = 1

    with pytest.raises(TypeError, match="FinancialDataArgs"):
        await tool(fmp=Stub(good("fmp"))).run(Other())


# =========================================================================== provenance
async def test_there_is_a_provenance_entry_per_provider_and_per_sec_accession() -> None:
    xbrl = good(
        "sec_xbrl",
        RawPeriod(
            end=END,
            currency="USD",
            values=[
                val("Revenue", "100", accession="0000000001-26-000001", filed=date(2026, 7, 29)),
                val("NetIncome", "10", accession="0000000001-25-000001", filed=date(2025, 7, 30)),
            ],
        ),
    )
    result, _ = await call(
        tool(fmp=Stub(good("fmp")), sec_xbrl=Stub(xbrl)), providers=["fmp", "sec_xbrl"]
    )
    kinds = [(p.doc_type, p.tier, p.accession) for p in result.provenance]
    assert kinds[0] == (DocType.XBRL_FACTS, 1, None), "providers in trust order, SEC first"
    assert kinds[1] == (DocType.FINANCIAL_STATEMENT, 2, None)
    assert {k[2] for k in kinds[2:]} == {"0000000001-26-000001", "0000000001-25-000001"}


async def test_provenance_carries_the_url_the_retrieval_time_and_the_latest_period() -> None:
    result, _ = await call(tool(fmp=Stub(good("fmp"))))
    (entry,) = result.provenance
    assert entry.url == "https://example.test/fmp"
    assert entry.retrieved_at == FakeClock().now()
    assert entry.as_of == END


# =========================================================================== the contract
def test_the_required_arguments_are_the_source_fields() -> None:
    schema = FinancialDataApiTool.argument_schema()
    assert sorted(schema["required"]) == ["period", "statement_type", "ticker", "years"]
    assert schema["properties"]["statement_type"]["enum"] == [
        "income",
        "balance",
        "cashflow",
        "ratios",
    ]
    assert schema["properties"]["period"]["enum"] == ["annual", "quarterly"]


def test_the_published_schema_is_strict_for_function_calling() -> None:
    published = FinancialDataApiTool.published_schema()
    assert published["additionalProperties"] is False
    assert set(published["required"]) == set(published["properties"])


def test_the_result_schema_can_be_generated() -> None:
    assert {"company", "providers", "datapoints", "reconciliation"} <= set(
        FinancialDataApiTool.result_schema()["properties"]
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"statement_type": "income", "period": "annual", "years": 5},
        {"ticker": "MSFT", "period": "annual", "years": 5},
        {"ticker": "MSFT", "statement_type": "income", "years": 5},
        {"ticker": "MSFT", "statement_type": "income", "period": "annual"},
        {"ticker": "MSFT", "statement_type": "income", "period": "annual", "years": 0},
        {"ticker": "MSFT", "statement_type": "income", "period": "annual", "years": MAX_YEARS + 1},
        {"ticker": "MSFT", "statement_type": "equity", "period": "annual", "years": 5},
        {"ticker": "MSFT", "statement_type": "income", "period": "monthly", "years": 5},
        {"ticker": "M S", "statement_type": "income", "period": "annual", "years": 5},
        {
            "ticker": "MSFT",
            "statement_type": "income",
            "period": "annual",
            "years": 5,
            "providers": [],
        },
        {
            "ticker": "MSFT",
            "statement_type": "income",
            "period": "annual",
            "years": 5,
            "providers": ["bloomberg"],
        },
        {
            "ticker": "MSFT",
            "statement_type": "income",
            "period": "annual",
            "years": 5,
            "providers": ["fmp", "fmp"],
        },
        {
            "ticker": "MSFT",
            "statement_type": "income",
            "period": "annual",
            "years": 5,
            "colour": "red",
        },
    ],
)
def test_malformed_arguments_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        FinancialDataArgs.model_validate(bad)


def test_the_default_provider_is_fmp_alone() -> None:
    args = FinancialDataArgs(ticker="MSFT", statement_type="income", period="annual", years=5)
    assert args.providers == ["fmp"]
    assert args.reconcile is True
    assert args.metrics is None


def test_the_tool_declares_no_executor_level_provider_because_each_adapter_meters_its_own() -> None:
    """One call may touch FMP, SEC and Yahoo; billing FMP for an XBRL-only call would be wrong."""
    assert FinancialDataApiTool.provider is None
    assert FinancialDataApiTool.cost_requests == 0
    assert FinancialDataApiTool.name == "financial_data_api"


def test_the_description_says_how_to_choose_between_this_tool_and_t01() -> None:
    text = FinancialDataApiTool.description.lower()
    assert "sec_filing_search" in text
    assert "discrepancy" in text


# =========================================================================== cache classes
def test_annual_history_is_cached_for_thirty_days_and_quarterly_for_seven() -> None:
    from ara.config import load_ttl_config

    t = tool()
    annual = FinancialDataArgs(ticker="MSFT", statement_type="income", period="annual", years=5)
    quarterly = annual.model_copy(update={"period": "quarterly"})
    ttl = load_ttl_config()
    assert t.cache_class_for(annual) == "financial_statement_annual"
    assert t.cache_class_for(quarterly) == "financial_statement_quarterly"
    assert ttl.for_class("financial_statement_annual") == 30 * 86400
    assert ttl.for_class("financial_statement_quarterly") == 7 * 86400


def test_the_cache_hook_ignores_arguments_that_are_not_its_own() -> None:
    class Other(BaseModel):
        x: int = 1

    assert tool().cache_class_for(Other()) is None


# =========================================================================== construction
async def test_create_wires_all_four_providers_and_closes_only_what_it_built() -> None:
    import httpx

    from tools.sec_client import EdgarClient

    built = FinancialDataApiTool.create(fin_settings(), clock=FakeClock())
    assert set(built._adapters) == {"fmp", "sec_xbrl", "yahoo", "alphavantage"}
    await built.aclose()

    async with httpx.AsyncClient() as http:
        edgar = EdgarClient(fin_settings(), http=http)
        borrowed = FinancialDataApiTool.create(fin_settings(), http=http, edgar=edgar)
        await borrowed.aclose()
        assert not http.is_closed, "an injected client belongs to its caller"


def test_create_refuses_without_the_sec_contact_address() -> None:
    from ara.errors import ConfigError

    with pytest.raises(ConfigError, match="SEC_CONTACT_EMAIL"):
        FinancialDataApiTool.create(fin_settings(sec_contact_email=None))


def test_every_ara_error_is_a_provider_level_failure_not_a_crash() -> None:
    """The isolation rule keys on ``AraError``, so the typed hierarchy is the contract."""
    assert issubclass(QuotaExhaustedError, AraError)
    assert issubclass(EntityNotFoundError, AraError)


async def test_metric_spelling_is_matched_ignoring_case_and_underscores() -> None:
    """A model writes ``net_income`` for ``NetIncome`` (live Challenge 1); it is the same metric."""
    stub = Stub(good("fmp"))
    await call(tool(fmp=stub), metrics=["net_income", "operating_income", "revenue"])
    assert {m.name for m in stub.requests[0].metrics} == {"NetIncome", "OperatingIncome", "Revenue"}


async def test_a_metric_of_another_statement_names_that_statement_in_the_note() -> None:
    _, data = await call(tool(fmp=Stub(good("fmp"))), metrics=["operating_cash_flow"])
    assert any("is a cashflow metric" in n for n in data.notes)
