"""Tests for the SEC XBRL adapter (:mod:`tools.fin_xbrl`).

The real recording is Microsoft's ``companyfacts`` (6 MB), which also carries SEC's ticker file; the
synthetic payloads isolate one selection rule each: concept priority, restatement, year-to-date
exclusion, the fiscal-Q4 gap, and non-USD filers.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from ara.errors import DataQualityError, EntityNotFoundError, SchemaValidationError
from ara.models.enums import Unit
from tests.component.fin_support import fin_settings, make_rig, replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_metrics import metrics_for
from tools.fin_providers import FetchRequest
from tools.fin_xbrl import XbrlAdapter
from tools.sec_client import EdgarClient
from tools.sec_index import CompanyRef

ACCN = "0000789019-26-000001"


def req(
    statement: str = "income", kind: str = "annual", count: int = 5, ticker: str = "MSFT"
) -> FetchRequest:
    return FetchRequest(
        ticker=ticker,
        statement_type=statement,  # type: ignore[arg-type]
        kind=kind,  # type: ignore[arg-type]
        count=count,
        metrics=metrics_for(statement),  # type: ignore[arg-type]
    )


class StubEdgar:
    """Stands in for :class:`EdgarClient`: serves one ``companyfacts`` payload."""

    def __init__(
        self,
        payload: Mapping[str, Any],
        *,
        fail: Exception | None = None,
        fiscal_year_end: str | None = "1231",
    ) -> None:
        self.payload = payload
        self.fail = fail
        self.fiscal_year_end = fiscal_year_end

    async def submissions(self, cik: str) -> Any:
        return SimpleNamespace(fiscal_year_end=self.fiscal_year_end)

    async def resolve_ticker(self, ticker: str) -> CompanyRef:
        if self.fail is not None:
            raise self.fail
        return CompanyRef(ticker=ticker, cik="0000000001", name="Example Corp")

    async def company_facts(self, cik: str) -> Mapping[str, Any]:
        return self.payload


def row(
    val: Any,
    end: str,
    *,
    start: str | None = None,
    accn: str = ACCN,
    form: str = "10-K",
    filed: str = "2026-07-29",
) -> dict[str, Any]:
    out: dict[str, Any] = {"end": end, "val": val, "accn": accn, "form": form, "filed": filed}
    if start:
        out["start"] = start
    return out


def facts(concepts: dict[str, dict[str, list[dict[str, Any]]]]) -> dict[str, Any]:
    """Wrap ``{concept: {unit: rows}}`` as a companyfacts payload."""
    return {
        "facts": {
            "us-gaap": {tag: {"label": tag, "units": units} for tag, units in concepts.items()}
        }
    }


async def fetch_from(payload: Mapping[str, Any], request: FetchRequest) -> Any:
    return await XbrlAdapter(StubEdgar(payload)).fetch(request)  # type: ignore[arg-type]


# =========================================================================== real payload
async def test_the_real_msft_companyfacts_yield_five_annual_periods_with_filing_provenance(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("sec_xbrl__MSFT"):
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as http:
            edgar = EdgarClient(fin_settings(), http=http, limiter=rig.limiter, clock=fake_clock)
            fetch = await XbrlAdapter(edgar, clock=fake_clock).fetch(req())
    assert fetch.provider == "sec_xbrl"
    assert [p.end for p in fetch.periods][:2] == [date(2026, 6, 30), date(2025, 6, 30)]
    assert len(fetch.periods) == 5
    assert fetch.cik == "0000789019"
    assert fetch.url is not None
    assert fetch.url.endswith("CIK0000789019.json")
    latest = {v.metric: v for v in fetch.periods[0].values}
    assert latest["Revenue"].value == Decimal("331839000000")
    assert latest["Revenue"].source_field == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert latest["Revenue"].accession == "0001193125-26-323660"
    assert latest["Revenue"].filed == date(2026, 7, 29)
    assert latest["EPSDiluted"].unit is Unit.PER_SHARE
    assert latest["SharesDiluted"].unit is Unit.SHARES


async def test_real_period_starts_are_exact_not_estimated(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("sec_xbrl__MSFT"):
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as http:
            edgar = EdgarClient(fin_settings(), http=http, limiter=rig.limiter, clock=fake_clock)
            fetch = await XbrlAdapter(edgar, clock=fake_clock).fetch(req())
    assert fetch.periods[0].start == date(2025, 7, 1)


async def test_real_balance_sheet_dates_are_the_fiscal_year_ends_reported_in_10ks(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("sec_xbrl__MSFT"):
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as http:
            edgar = EdgarClient(fin_settings(), http=http, limiter=rig.limiter, clock=fake_clock)
            fetch = await XbrlAdapter(edgar, clock=fake_clock).fetch(req("balance"))
    assert [p.end for p in fetch.periods][:2] == [date(2026, 6, 30), date(2025, 6, 30)]
    assert {v.metric for v in fetch.periods[0].values} >= {"TotalAssets", "ShareholdersEquity"}


# =========================================================================== synthetic rules
async def test_the_first_candidate_concept_with_data_for_a_period_wins() -> None:
    """A company that changed revenue tags: each period uses whichever concept it has."""
    payload = facts(
        {
            "RevenueFromContractWithCustomerExcludingAssessedTax": {
                "USD": [row(300, "2025-12-31", start="2025-01-01")]
            },
            "Revenues": {
                "USD": [
                    row(999, "2025-12-31", start="2025-01-01"),
                    row(200, "2024-12-31", start="2024-01-01"),
                ]
            },
        }
    )
    fetch = await fetch_from(payload, req())
    by_end = {p.end: p.values[0] for p in fetch.periods}
    assert by_end[date(2025, 12, 31)].value == Decimal(300), "the preferred concept wins"
    assert by_end[date(2025, 12, 31)].source_field.startswith("RevenueFromContract")
    assert by_end[date(2024, 12, 31)].source_field == "Revenues"
    assert by_end[date(2024, 12, 31)].value == Decimal(200)


async def test_the_most_recently_filed_value_is_used_and_a_disagreement_is_marked_restated() -> (
    None
):
    payload = facts(
        {
            "Revenues": {
                "USD": [
                    row(
                        100,
                        "2024-12-31",
                        start="2024-01-01",
                        accn="0000000001-25-000001",
                        filed="2025-02-01",
                    ),
                    row(
                        105,
                        "2024-12-31",
                        start="2024-01-01",
                        accn="0000000001-26-000001",
                        filed="2026-02-01",
                    ),
                ]
            }
        }
    )
    (period,) = (await fetch_from(payload, req())).periods
    (value,) = period.values
    assert value.value == Decimal(105), "latest filed is the current best statement"
    assert value.restated is True
    assert value.accession == "0000000001-26-000001"
    assert value.filed == date(2026, 2, 1)


async def test_a_value_repeated_unchanged_by_later_filings_is_not_restated() -> None:
    payload = facts(
        {
            "Revenues": {
                "USD": [
                    row(
                        100,
                        "2024-12-31",
                        start="2024-01-01",
                        accn="0000000001-25-000001",
                        filed="2025-02-01",
                    ),
                    row(
                        100,
                        "2024-12-31",
                        start="2024-01-01",
                        accn="0000000001-26-000001",
                        filed="2026-02-01",
                    ),
                ]
            }
        }
    )
    (period,) = (await fetch_from(payload, req())).periods
    assert period.values[0].restated is False


async def test_quarterly_requests_take_three_month_periods_and_never_year_to_date_figures() -> None:
    """A nine-month cumulative figure is neither a quarter nor a year and must not pose as one."""
    payload = facts(
        {
            "Revenues": {
                "USD": [
                    row(10, "2025-03-31", start="2025-01-01", form="10-Q"),
                    row(25, "2025-06-30", start="2025-01-01", form="10-Q"),  # six months: excluded
                    row(15, "2025-06-30", start="2025-04-01", form="10-Q"),
                    row(40, "2025-09-30", start="2025-01-01", form="10-Q"),  # nine months: excluded
                    row(100, "2025-12-31", start="2025-01-01", form="10-K"),  # a year: excluded
                ]
            }
        }
    )
    fetch = await fetch_from(payload, req(kind="quarterly", count=8))
    assert {p.end: p.values[0].value for p in fetch.periods} == {
        date(2025, 6, 30): Decimal(15),
        date(2025, 3, 31): Decimal(10),
    }


async def test_the_missing_fiscal_q4_flow_is_disclosed_not_derived() -> None:
    payload = facts({"Revenues": {"USD": [row(10, "2025-03-31", start="2025-01-01", form="10-Q")]}})
    fetch = await fetch_from(payload, req(kind="quarterly"))
    assert any("no fiscal Q4 flow figures" in note for note in fetch.notes)


async def test_annual_requests_do_not_carry_the_q4_note() -> None:
    payload = facts({"Revenues": {"USD": [row(10, "2025-12-31", start="2025-01-01")]}})
    assert (await fetch_from(payload, req())).notes == []


async def test_annual_balance_sheets_use_only_instants_a_10k_reported() -> None:
    payload = facts(
        {
            "Assets": {
                "USD": [
                    row(500, "2025-12-31", form="10-K"),
                    row(450, "2025-09-30", form="10-Q"),
                ]
            }
        }
    )
    annual = await fetch_from(payload, req("balance"))
    assert [p.end for p in annual.periods] == [date(2025, 12, 31)]
    quarterly = await fetch_from(payload, req("balance", kind="quarterly"))
    assert [p.end for p in quarterly.periods] == [date(2025, 12, 31), date(2025, 9, 30)]
    assert "no fiscal Q4" not in " ".join(quarterly.notes), "balance items do have a Q4"


async def test_a_non_usd_filer_keeps_its_own_currency() -> None:
    """A euro figure labelled dollars would be exactly the unit confusion this tool prevents."""
    payload = facts(
        {
            "Revenues": {"EUR": [row(100, "2025-12-31", start="2025-01-01")]},
            "EarningsPerShareDiluted": {
                "EUR/shares": [row("1.5", "2025-12-31", start="2025-01-01")]
            },
        }
    )
    (period,) = (await fetch_from(payload, req())).periods
    assert period.currency == "EUR"
    assert {v.metric for v in period.values} == {"Revenue", "EPSDiluted"}


async def test_a_concept_reported_in_the_wrong_unit_family_is_ignored() -> None:
    payload = facts(
        {
            "Revenues": {"shares": [row(100, "2025-12-31", start="2025-01-01")]},
            "NetIncomeLoss": {"USD": [row(7, "2025-12-31", start="2025-01-01")]},
            "WeightedAverageNumberOfDilutedSharesOutstanding": {
                "USD": [row(5, "2025-12-31", start="2025-01-01")]
            },
        }
    )
    (period,) = (await fetch_from(payload, req())).periods
    assert {v.metric for v in period.values} == {"NetIncome"}


async def test_only_the_most_recent_periods_requested_are_returned() -> None:
    rows = [row(i, f"{2018 + i}-12-31", start=f"{2018 + i}-01-01") for i in range(8)]
    fetch = await fetch_from(facts({"Revenues": {"USD": rows}}), req(count=3))
    assert [p.end.year for p in fetch.periods] == [2025, 2024, 2023]
    assert fetch.requested == 3


async def test_a_company_with_none_of_the_concepts_is_a_schema_error_naming_the_cause() -> None:
    payload = {"facts": {"ifrs-full": {"Revenue": {"units": {"EUR": [row(1, "2025-12-31")]}}}}}
    with pytest.raises(SchemaValidationError, match="IFRS or another taxonomy"):
        await fetch_from(payload, req())


async def test_a_payload_that_is_not_companyfacts_is_a_schema_error() -> None:
    with pytest.raises(SchemaValidationError):
        await fetch_from({"nope": 1}, req())


async def test_an_unknown_ticker_is_entity_not_found_from_the_sec_registry() -> None:
    stub = StubEdgar({}, fail=EntityNotFoundError("no such ticker", tool="sec_filing_search"))
    with pytest.raises(EntityNotFoundError):
        await XbrlAdapter(stub).fetch(req(ticker="ZZZZ"))  # type: ignore[arg-type]


async def test_each_metric_appears_at_most_once_per_period() -> None:
    payload = facts(
        {
            "Revenues": {"USD": [row(1, "2025-12-31", start="2025-01-01")]},
            "SalesRevenueNet": {"USD": [row(2, "2025-12-31", start="2025-01-01")]},
        }
    )
    (period,) = (await fetch_from(payload, req())).periods
    assert [v.metric for v in period.values].count("Revenue") == 1


async def test_a_balance_sheet_concept_reported_over_a_duration_is_not_an_instant() -> None:
    """Assets tagged with a start date is not a balance-sheet date and must not be read as one."""
    payload = facts({"Assets": {"USD": [row(500, "2025-12-31", start="2025-01-01")]}})
    with pytest.raises(DataQualityError, match="no annual balance periods"):
        await fetch_from(payload, req("balance"))
    mixed = facts(
        {
            "Assets": {
                "USD": [
                    row(500, "2025-12-31", start="2025-01-01"),
                    row(400, "2024-12-31"),
                ]
            }
        }
    )
    fetch = await fetch_from(mixed, req("balance"))
    assert [p.end for p in fetch.periods] == [date(2024, 12, 31)]


async def test_a_company_that_files_no_quarterly_periods_is_a_data_quality_error() -> None:
    """Concepts exist, but only as annual figures: nothing usable for a quarterly request."""
    payload = facts({"Revenues": {"USD": [row(10, "2025-12-31", start="2025-01-01")]}})
    with pytest.raises(DataQualityError) as caught:
        await fetch_from(payload, req(kind="quarterly"))
    assert caught.value.error_class.value == "quality"


async def test_quarters_are_labelled_from_the_fiscal_year_end_not_the_newest_quarter() -> None:
    """Apple's year ends in September: the June quarter is Q3, not Q4 (the newest-end guess)."""
    payload = facts(
        {
            "Revenues": {
                "USD": [
                    row(3, "2026-06-27", start="2026-03-29", form="10-Q"),
                    row(2, "2026-03-28", start="2025-12-28", form="10-Q"),
                    row(1, "2025-12-27", start="2025-09-28", form="10-Q"),
                ]
            }
        }
    )
    edgar = StubEdgar(payload, fiscal_year_end="0926")
    fetch = await XbrlAdapter(edgar).fetch(req(kind="quarterly"))  # type: ignore[arg-type]
    assert {p.end: p.label for p in fetch.periods} == {
        date(2026, 6, 27): "FY2026Q3",
        date(2026, 3, 28): "FY2026Q2",
        date(2025, 12, 27): "FY2026Q1",
    }


async def test_without_a_stated_year_end_the_aligner_guess_stands_and_is_disclosed() -> None:
    payload = facts({"Revenues": {"USD": [row(3, "2026-06-27", start="2026-03-29", form="10-Q")]}})
    edgar = StubEdgar(payload, fiscal_year_end=None)
    fetch = await XbrlAdapter(edgar).fetch(req(kind="quarterly"))  # type: ignore[arg-type]
    assert fetch.periods[0].label is None
    assert any("SEC gave no year end" in n for n in fetch.notes)
