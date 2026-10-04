"""Tests for the canonical metric registry (:mod:`tools.fin_metrics`).

The registry is a table, so its tests are about the table's *integrity* - no duplicate names, no
provider field claimed twice, every row usable by at least one provider - and about the three rules
it encodes (sign, GAAP basis, ratio units), each pinned to the real payload that taught it.
"""

from __future__ import annotations

import json
from collections import Counter
from decimal import Decimal

import pytest

from ara.models.enums import Unit
from tests.cassettes import cassette_path
from tools.fin_metrics import (
    DERIVED_RATIOS,
    METRICS,
    NON_GAAP_RATIOS,
    RATIO_METRICS,
    metrics_for,
)

TOOL = "financial_data_api"


def test_canonical_names_are_unique() -> None:
    names = [m.name for m in METRICS] + list(RATIO_METRICS)
    assert len(names) == len(set(names))


def test_every_metric_is_available_from_at_least_one_provider() -> None:
    for metric in METRICS:
        assert metric.fmp or metric.xbrl or metric.yahoo or metric.alphavantage, metric.name


def test_no_provider_field_is_claimed_by_two_metrics() -> None:
    """Two metrics reading one field would silently duplicate a figure under two names."""
    for attr in ("fmp", "yahoo", "alphavantage"):
        claimed = [getattr(m, attr) for m in METRICS if getattr(m, attr)]
        duplicates = [name for name, n in Counter(claimed).items() if n > 1]
        assert not duplicates, f"{attr}: {duplicates}"
    concepts = [c for m in METRICS for c in m.xbrl]
    assert len(concepts) == len(set(concepts))


def test_statements_partition_the_metrics() -> None:
    covered = sum(len(metrics_for(s)) for s in ("income", "balance", "cashflow"))
    assert covered == len(METRICS)
    assert metrics_for("ratios") == ()


def test_only_balance_sheet_items_are_instants() -> None:
    assert all(m.instant for m in metrics_for("balance"))
    assert not any(m.instant for m in metrics_for("income") + metrics_for("cashflow"))


def test_per_share_and_share_count_units_are_distinguished() -> None:
    by_name = {m.name: m for m in METRICS}
    assert by_name["EPSDiluted"].unit is Unit.PER_SHARE
    assert by_name["SharesDiluted"].unit is Unit.SHARES
    assert by_name["Revenue"].unit is Unit.CURRENCY


def test_share_counts_carry_no_gaap_basis() -> None:
    assert next(m for m in METRICS if m.name == "SharesBasic").gaap is None


@pytest.mark.parametrize("name", ["EBITDA", "FreeCashFlow", "TotalDebt"])
def test_provider_defined_figures_are_marked_non_gaap(name: str) -> None:
    """A difference between two providers' EBITDA is a definition, not a disagreement."""
    assert next(m for m in METRICS if m.name == name).gaap is False


def test_gaap_line_items_are_marked_gaap() -> None:
    for name in ("Revenue", "NetIncome", "TotalAssets", "OperatingCashFlow"):
        assert next(m for m in METRICS if m.name == name).gaap is True


# =========================================================================== sign convention
@pytest.mark.parametrize("name", ["CapitalExpenditure", "DividendsPaid", "StockRepurchased"])
def test_cash_outflows_flip_for_fmp_and_yahoo_only(name: str) -> None:
    metric = next(m for m in METRICS if m.name == name)
    assert metric.sign_for("fmp") == -1
    assert metric.sign_for("yahoo") == -1
    assert metric.sign_for("sec_xbrl") == 1
    assert metric.sign_for("alphavantage") == 1


def test_an_ordinary_metric_is_never_flipped() -> None:
    revenue = next(m for m in METRICS if m.name == "Revenue")
    assert all(revenue.sign_for(p) == 1 for p in ("fmp", "yahoo", "sec_xbrl", "alphavantage"))


def test_the_recorded_fmp_payload_really_reports_outflows_as_negative() -> None:
    """The fact the sign table rests on, read from the real response rather than assumed."""
    document = json.loads(cassette_path(TOOL, "fmp__MSFT__cashflow__A").read_text(encoding="utf-8"))
    row = json.loads(document["interactions"][0]["response_body"])[0]
    assert row["capitalExpenditure"] < 0
    assert row["netDividendsPaid"] < 0
    assert row["commonStockRepurchased"] < 0
    assert row["freeCashFlow"] > 0


def test_the_recorded_alpha_vantage_payload_really_reports_outflows_as_positive() -> None:
    document = json.loads(
        cassette_path(TOOL, "alphavantage__IBM__cashflow__A").read_text(encoding="utf-8")
    )
    row = json.loads(document["interactions"][0]["response_body"])["annualReports"][0]
    assert Decimal(row["capitalExpenditures"]) > 0
    assert Decimal(row["dividendPayout"]) > 0


# =========================================================================== ratios
def test_every_ratio_has_an_fmp_field_and_derived_ones_are_a_subset() -> None:
    assert set(DERIVED_RATIOS) <= set(RATIO_METRICS)
    assert set(NON_GAAP_RATIOS) <= set(RATIO_METRICS)


def test_derived_ratios_are_built_only_from_metrics_that_exist() -> None:
    names = {m.name for m in METRICS}
    for numerator, denominator in DERIVED_RATIOS.values():
        assert numerator in names
        assert denominator in names


def test_ratios_whose_definition_differs_between_providers_are_not_derived() -> None:
    """Debt-to-equity depends on what counts as debt; deriving it would invent a discrepancy."""
    for name in NON_GAAP_RATIOS:
        assert name not in DERIVED_RATIOS


def test_fmp_publishes_the_dividend_yield_both_as_a_fraction_and_as_a_percentage() -> None:
    """The real unit trap: two fields in one payload, a factor of 100 apart."""
    document = json.loads(cassette_path(TOOL, "fmp__MSFT__ratios__A").read_text(encoding="utf-8"))
    row = json.loads(document["interactions"][0]["response_body"])[0]
    fraction = Decimal(str(row["dividendYield"]))
    percent = Decimal(str(row["dividendYieldPercentage"]))
    assert RATIO_METRICS["DividendYield"] == "dividendYield", "the fraction is canonical"
    assert abs(fraction * 100 - percent) / percent < Decimal("0.01")
    assert fraction < 1
