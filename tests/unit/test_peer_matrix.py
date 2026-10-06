"""The metric matrix: planning, period choice, failures as reasons, and fiscal alignment (P13)."""

from __future__ import annotations

from datetime import date
from typing import cast

import pytest

from ara.errors import AraError, QuotaExhaustedError, ToolUnavailableError
from ara.models.enums import Unit
from tests.unit.peer_support import fin
from tools.fin_models import FinancialData, StatementType
from tools.peer_config import load_peer_policy
from tools.peer_matrix import Column, build_alignment, build_rows, extract_column, plan_metrics

POLICY = load_peer_policy()
FY26, FY25, FY24 = (
    (date(2026, 6, 30), "FY2026"),
    (date(2025, 6, 30), "FY2025"),
    (date(2024, 6, 30), "FY2024"),
)


# ======================================================================================= plan
def test_metrics_are_grouped_by_the_t04_statement_that_supplies_them() -> None:
    plan = plan_metrics(
        ["Revenue", "GrossMargin", "TotalAssets", "OperatingCashFlow", "NetIncome"],
        POLICY,
        engine=False,
    )
    assert plan.by_statement == {
        "income": ("Revenue", "NetIncome"),
        "ratios": ("GrossMargin",),
        "balance": ("TotalAssets",),
        "cashflow": ("OperatingCashFlow",),
    }
    assert plan.display == (
        "Revenue",
        "GrossMargin",
        "TotalAssets",
        "OperatingCashFlow",
        "NetIncome",
    )


def test_a_duplicate_request_is_fetched_and_shown_once() -> None:
    plan = plan_metrics(["Revenue", "Revenue"], POLICY, engine=False)
    assert plan.by_statement == {"income": ("Revenue",)}
    assert plan.display == ("Revenue",)


def test_without_an_engine_a_derived_metric_is_skipped_naming_the_dependency() -> None:
    plan = plan_metrics(["Revenue", "RevenueGrowthYoY"], POLICY, engine=False)
    [skipped] = plan.skipped
    assert skipped.metric == "RevenueGrowthYoY"
    assert skipped.depends_on == "calculation_engine"
    assert "calculation engine (P14)" in skipped.reason
    assert "not computed here" in skipped.reason
    assert plan.display == ("Revenue",)
    assert plan.derived == ()


def test_with_an_engine_a_derived_metric_is_shown_and_its_inputs_fetched_unrequested() -> None:
    plan = plan_metrics(["RevenueGrowthYoY"], POLICY, engine=True)
    assert plan.derived == ("RevenueGrowthYoY",)
    assert plan.display == ("RevenueGrowthYoY",)
    assert plan.by_statement == {"income": ("Revenue",)}
    assert plan.skipped == ()


def test_a_derived_metric_does_not_duplicate_an_input_that_was_also_requested() -> None:
    plan = plan_metrics(["Revenue", "RevenueGrowthYoY"], POLICY, engine=True)
    assert plan.by_statement == {"income": ("Revenue",)}


def test_an_unknown_metric_is_skipped_with_a_pointer_not_silently_dropped() -> None:
    plan = plan_metrics(["Revenue", "Vibes"], POLICY, engine=False)
    [skipped] = plan.skipped
    assert skipped.metric == "Vibes"
    assert "not a metric financial_data_api provides" in skipped.reason
    assert skipped.depends_on is None


def test_nothing_fetchable_leaves_an_empty_plan() -> None:
    plan = plan_metrics(["Vibes"], POLICY, engine=False)
    assert plan.by_statement == {}
    assert plan.display == ()


# ==================================================================================== a column
def income(
    ticker: str,
    revenue: list[str],
    periods: list[tuple[date, str]] | None = None,
    **extra: list[str],
) -> FinancialData:
    return fin(ticker, "income", periods or [FY26, FY25], {"Revenue": revenue, **extra})


def column(
    ticker: str = "A",
    *,
    fiscal_year: int | None = None,
    plan_metrics_: list[str] | None = None,
    **results: FinancialData | AraError,
) -> Column:
    plan = plan_metrics(plan_metrics_ or ["Revenue"], POLICY, engine=False)
    by_statement = cast("dict[StatementType, FinancialData | AraError]", results)
    return extract_column(ticker, by_statement, plan, fiscal_year=fiscal_year)


def test_the_latest_period_is_chosen_and_its_cell_carries_provenance() -> None:
    col = column(income=income("A", ["331839000000", "281724000000"]))
    cell = col.cells["Revenue"]
    assert str(cell.value) == "331839000000"
    assert cell.unit is Unit.CURRENCY
    assert cell.currency == "USD"
    assert (cell.fiscal_label, cell.period_end) == ("FY2026", date(2026, 6, 30))
    assert (cell.provider, cell.source_field, cell.tier) == ("fmp", "fmp.Revenue", 2)
    assert cell.url == "https://fmp.example/data"
    assert cell.retrieved_at is not None
    assert cell.reason is None
    assert (col.fiscal_label, col.period_end) == ("FY2026", date(2026, 6, 30))


def test_periods_are_ordered_by_end_date_not_by_the_order_they_arrive() -> None:
    older_first = income("A", ["281724000000", "331839000000"], [FY25, FY26])
    assert column(income=older_first).cells["Revenue"].fiscal_label == "FY2026"


def test_the_period_before_it_is_kept_for_the_derived_metrics() -> None:
    col = column(income=income("A", ["331839000000", "281724000000"]))
    assert str(col.prior["Revenue"].value) == "281724000000"
    assert col.prior["Revenue"].fiscal_label == "FY2025"


def test_a_requested_fiscal_year_selects_that_years_label() -> None:
    col = column(fiscal_year=2025, income=income("A", ["331839000000", "281724000000"]))
    assert col.cells["Revenue"].fiscal_label == "FY2025"
    assert str(col.cells["Revenue"].value) == "281724000000"


def test_a_company_with_no_such_fiscal_year_gets_a_reason_naming_what_it_has() -> None:
    col = column(fiscal_year=2020, income=income("A", ["1", "2"]))
    cell = col.cells["Revenue"]
    assert cell.value is None
    assert cell.reason == "no period labelled FY2020 (has FY2026, FY2025)"
    assert col.period_end is None


def test_a_provider_that_lacks_the_metric_for_the_period_says_so() -> None:
    col = column(
        plan_metrics_=["Revenue", "NetIncome"],
        income=fin("A", "income", [FY26, FY25], {"Revenue": ["1", "2"]}),
    )
    assert col.cells["NetIncome"].reason == "the provider returned no NetIncome for FY2026"
    assert col.cells["Revenue"].value is not None


def test_a_missing_prior_value_is_simply_absent_not_an_error() -> None:
    col = column(income=fin("A", "income", [FY26, FY25], {"Revenue": ["5", ""]}))
    assert "Revenue" not in col.prior
    assert col.cells["Revenue"].value is not None


def test_a_failed_statement_becomes_a_reason_on_every_one_of_its_cells() -> None:
    col = column(
        plan_metrics_=["Revenue", "NetIncome", "GrossMargin"],
        income=QuotaExhaustedError("FMP spent", tool="financial_data_api"),
        ratios=fin(
            "A", "ratios", [FY26], {"GrossMargin": ["0.5"]}, units={"GrossMargin": Unit.RATIO}
        ),
    )
    for metric in ("Revenue", "NetIncome"):
        assert col.cells[metric].value is None
        assert "financial_data_api failed for A (QuotaExhaustedError: FMP spent)" in (
            col.cells[metric].reason or ""
        )
    assert col.cells["GrossMargin"].value is not None  # the other statement still served


def test_a_statement_that_was_never_requested_is_a_reason_not_a_crash() -> None:
    col = column(plan_metrics_=["Revenue"])
    assert "no income data was requested for A" in (col.cells["Revenue"].reason or "")


def test_the_provider_that_served_a_cell_is_named_when_it_was_the_fallback() -> None:
    col = column(
        income=fin("A", "income", [FY26, FY25], {"Revenue": ["7", "6"]}, provider="sec_xbrl")
    )
    cell = col.cells["Revenue"]
    assert (cell.provider, cell.tier) == ("sec_xbrl", 1)


def test_when_two_providers_have_a_value_the_first_listed_one_wins() -> None:
    data = fin("A", "income", [FY26, FY25], {"Revenue": ["7", "6"]}, provider="sec_xbrl")
    other = fin("A", "income", [FY26, FY25], {"Revenue": ["9", "8"]}, provider="fmp")
    merged = data.model_copy(
        update={
            "providers": (*other.providers, *data.providers),
            "datapoints": (*data.datapoints, *other.datapoints),
        }
    )
    assert column(income=merged).cells["Revenue"].provider == "fmp"


# ====================================================================================== rows
def test_a_row_has_one_cell_per_company_with_ranks_and_a_published_direction() -> None:
    a = column("A", income=income("A", ["300", "1"]))
    b = column("B", income=income("B", ["500", "1"]))
    [row] = build_rows([a, b], ["Revenue"], POLICY, "A")
    assert [c.ticker for c in row.cells] == ["A", "B"]
    assert row.rank_basis == "descending"
    assert {r.ticker: r.rank for r in row.ranks} == {
        "A": 2,
        "B": 1,
    }
    assert row.unit is Unit.CURRENCY
    assert row.stats.n_ranked == 2


def test_debt_to_equity_is_ranked_ascending_and_says_so() -> None:
    a = column(
        "A",
        plan_metrics_=["DebtToEquity"],
        ratios=fin(
            "A", "ratios", [FY26], {"DebtToEquity": ["0.2"]}, units={"DebtToEquity": Unit.RATIO}
        ),
    )
    b = column(
        "B",
        plan_metrics_=["DebtToEquity"],
        ratios=fin(
            "B", "ratios", [FY26], {"DebtToEquity": ["0.9"]}, units={"DebtToEquity": Unit.RATIO}
        ),
    )
    [row] = build_rows([a, b], ["DebtToEquity"], POLICY, "A")
    assert row.rank_basis == "ascending"
    assert {r.ticker: r.rank for r in row.ranks} == {
        "A": 1,
        "B": 2,
    }


def test_a_company_with_no_cell_for_a_metric_gets_an_explicit_empty_cell() -> None:
    a = column("A", income=income("A", ["1", "1"]))
    [row] = build_rows([a, Column("B")], ["Revenue"], POLICY, "A")
    assert row.cells[1].value is None
    assert row.cells[1].reason == "not requested for this company"
    assert row.ranks[1].rank is None


def test_a_row_with_derived_values_says_where_the_formula_is() -> None:
    a = column("A", income=income("A", ["300", "1"]))
    a.cells["Revenue"] = a.cells["Revenue"].model_copy(update={"derived": True})
    [row] = build_rows([a], ["Revenue"], POLICY, "A")
    assert any("derived" in n and "source_field" in n for n in row.notes)


# ================================================================================== alignment
def col(ticker: str, end: date | None, label: str = "FY2026") -> Column:
    return Column(ticker, period_end=end, fiscal_label=label if end else None)


def test_companies_within_the_tolerance_are_aligned() -> None:
    a = build_alignment(
        [col("A", date(2026, 6, 30)), col("B", date(2026, 5, 31))],
        {"A": "0630", "B": "0531"},
        "A",
        45,
    )
    assert a.status == "aligned"
    assert [c.gap_days_vs_subject for c in a.companies] == [0, 30]
    assert [c.aligned for c in a.companies] == [True, True]
    assert a.note == "All period ends are within 45 days of A's."


@pytest.mark.parametrize(("gap", "status"), [(45, "aligned"), (46, "misaligned")])
def test_the_tolerance_boundary_is_inclusive_at_forty_five_days(gap: int, status: str) -> None:
    from datetime import timedelta

    base = date(2026, 6, 30)
    a = build_alignment([col("A", base), col("B", base - timedelta(days=gap))], {}, "A", 45)
    assert a.status == status


def test_misaligned_periods_are_named_with_their_gap_and_the_no_adjustment_caveat() -> None:
    a = build_alignment(
        [
            col("MSFT", date(2026, 6, 30), "FY2026"),
            col("GOOGL", date(2025, 12, 31), "FY2025"),
            col("AAPL", date(2025, 9, 27), "FY2025"),
        ],
        {"MSFT": "0630", "GOOGL": "1231", "AAPL": "0926"},
        "MSFT",
        45,
    )
    assert a.status == "misaligned"
    by = {c.ticker: c for c in a.companies}
    assert by["GOOGL"].gap_days_vs_subject == 181
    assert by["AAPL"].gap_days_vs_subject == 276
    assert (by["GOOGL"].fiscal_year_end, by["AAPL"].aligned) == ("1231", False)
    assert "GOOGL FY2025 ends 2025-12-31 (181 days from MSFT)" in a.note
    assert "AAPL FY2025 ends 2025-09-27 (276 days from MSFT)" in a.note
    assert "No calendarisation is applied" in a.note
    assert "different twelve-month spans" in a.note


def test_an_unknown_subject_period_makes_alignment_unknown_not_aligned() -> None:
    a = build_alignment([col("A", None), col("B", date(2026, 6, 30))], {}, "A", 45)
    assert a.status == "unknown"
    assert a.companies[1].aligned is None
    assert "cannot be judged" in a.note


def test_a_lone_company_has_nothing_to_be_aligned_with() -> None:
    assert build_alignment([col("A", date(2026, 6, 30))], {}, "A", 45).status == "unknown"


def test_a_peer_with_an_unknown_period_does_not_hide_the_others_misalignment() -> None:
    a = build_alignment(
        [col("A", date(2026, 6, 30)), col("B", None), col("C", date(2025, 6, 30))], {}, "A", 45
    )
    assert a.status == "misaligned"
    assert a.companies[1].aligned is None
    assert a.companies[2].aligned is False


def test_a_fiscal_year_end_of_none_is_carried_not_invented() -> None:
    a = build_alignment(
        [col("A", date(2026, 6, 30)), col("B", date(2026, 6, 30))], {"A": "0630"}, "A", 45
    )
    assert a.companies[1].fiscal_year_end is None


def test_unavailable_reasons_survive_into_the_row_unchanged() -> None:
    err = ToolUnavailableError("503", tool="financial_data_api")
    a = column("A", income=err)
    [row] = build_rows([a], ["Revenue"], POLICY, "A")
    assert "ToolUnavailableError" in (row.cells[0].reason or "")
    assert row.ranks[0].reason == row.cells[0].reason


def test_for_quarterly_data_a_fiscal_year_selects_the_latest_of_its_quarters() -> None:
    q = [
        (date(2026, 3, 31), "FY2026Q3"),
        (date(2025, 12, 31), "FY2026Q2"),
        (date(2025, 9, 30), "FY2026Q1"),
        (date(2025, 6, 30), "FY2025Q4"),
        (date(2025, 3, 31), "FY2025Q3"),
    ]
    data = fin("A", "income", q, {"Revenue": ["30", "20", "10", "9", "8"]})
    col = column(fiscal_year=2025, income=data)
    assert col.cells["Revenue"].fiscal_label == "FY2025Q4"
    assert str(col.cells["Revenue"].value) == "9"
    col = column(fiscal_year=2026, income=data)
    assert col.cells["Revenue"].fiscal_label == "FY2026Q3"
    assert "FY2026Q3" in (column(fiscal_year=2019, income=data).cells["Revenue"].reason or "")
