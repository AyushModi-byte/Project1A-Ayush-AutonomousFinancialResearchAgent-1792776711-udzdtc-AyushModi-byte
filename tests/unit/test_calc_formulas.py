"""Known-value, guard, unit and period tests for the calculation engine (P14).

Every expected number below is worked by hand in the comment beside it, not produced by the code
under test. Property-based invariants are in ``test_calc_properties.py``.
"""

from __future__ import annotations

import statistics
from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

from ara.errors import CalcError
from ara.models.enums import CalcType, Scale, Unit
from tests.unit.calc_helpers import frac, money, per_share, record, run, span, value
from tools.calc_models import CalcInput

T = CalcType
D = Decimal


# ----------------------------------------------------------------------------------- growth
def test_yoy_growth_known_value() -> None:
    rec = record(T.GROWTH_YOY, {"current": "120", "prior": "100"})
    assert rec.result.value == D("0.2")  # 120 / 100 - 1
    assert rec.result.unit is Unit.RATIO
    assert rec.formula == "current / prior - 1"
    assert any(s.description == "growth as a percentage" and s.value == D(20) for s in rec.steps)


def test_growth_to_a_negative_current_warns() -> None:
    rec = record(T.GROWTH_QOQ, {"current": "-50", "prior": "100"})
    assert rec.result.value == D("-1.5")  # -50 / 100 - 1
    assert any("below -100%" in w for w in rec.warnings)


@pytest.mark.parametrize(("prior", "message"), [("0", "zero"), ("-10", "negative")])
def test_growth_from_a_zero_or_negative_base_is_an_error_never_inf_or_a_sign_flip(
    prior: str, message: str
) -> None:
    with pytest.raises(CalcError, match=message):
        value(T.GROWTH_YOY, {"current": "5", "prior": prior})


def test_cagr_known_value() -> None:
    # (200 / 100) ** (1 / 5) - 1 = 2 ** 0.2 - 1
    result = value(T.CAGR, {"begin": "100", "end": "200"}, years=D(5))
    assert abs(float(result) - (2**0.2 - 1)) < 1e-12


def test_cagr_records_that_years_are_periods_between_not_data_points() -> None:
    rec = record(T.CAGR, {"begin": "100", "end": "121"}, years=D(2))
    assert rec.result.value == D("0.1")  # (121 / 100) ** 0.5 - 1 = 1.1 - 1
    assert any("periods, not data points" in a for a in rec.assumptions)


@pytest.mark.parametrize(
    ("begin", "end", "message"),
    [
        ("0", "10", "positive beginning"),
        ("-5", "10", "positive beginning"),
        ("5", "-1", "non-negative"),
    ],
)
def test_cagr_negative_or_zero_bases_are_errors(begin: str, end: str, message: str) -> None:
    with pytest.raises(CalcError, match=message):
        value(T.CAGR, {"begin": begin, "end": end}, years=D(3))


def test_cagr_needs_years_and_warns_below_one_year() -> None:
    with pytest.raises(CalcError, match="years"):
        value(T.CAGR, {"begin": "1", "end": "2"})
    rec = record(T.CAGR, {"begin": "100", "end": "110"}, years=D("0.5"))
    assert any("fewer than one year" in w for w in rec.warnings)


def test_cagr_to_zero_is_minus_one_hundred_percent() -> None:
    assert value(T.CAGR, {"begin": "100", "end": "0"}, years=D(4)) == D(-1)


# ----------------------------------------------------------------------------------- margins
@pytest.mark.parametrize(
    ("kind", "name"),
    [("gross", "gross_profit"), ("operating", "operating_income"), ("net", "net_income")],
)
def test_margins_known_value(kind: str, name: str) -> None:
    rec = record(T.MARGIN, {name: "60", "revenue": "100"}, kind=kind)  # 60 / 100
    assert rec.result.value == D("0.6")
    assert rec.formula == f"{name} / revenue"


def test_margin_variant_is_required_and_validated() -> None:
    with pytest.raises(CalcError, match=r"params\.kind"):
        value(T.MARGIN, {"net_income": "1", "revenue": "2"})
    with pytest.raises(CalcError, match=r"params\.kind"):
        value(T.MARGIN, {"net_income": "1", "revenue": "2"}, kind="ebitda")


def test_margin_guards() -> None:
    with pytest.raises(CalcError, match="revenue must be greater than zero"):
        value(T.MARGIN, {"net_income": "1", "revenue": "0"}, kind="net")
    with pytest.raises(CalcError, match="revenue must be greater than zero"):
        value(T.MARGIN, {"net_income": "1", "revenue": "-3"}, kind="net")
    with pytest.raises(CalcError, match=r"gross profit .* exceeds revenue"):
        value(T.MARGIN, {"gross_profit": "101", "revenue": "100"}, kind="gross")
    rec = record(T.MARGIN, {"net_income": "150", "revenue": "100"}, kind="net")
    assert any("above 100%" in w for w in rec.warnings)


def test_ebitda_and_its_margin() -> None:
    rec = record(T.EBITDA, {"operating_income": "80", "depreciation_amortization": "20"})
    assert rec.result.value == D(100)
    assert rec.result.currency == "USD"
    assert any("non-GAAP" in w for w in rec.warnings)
    assert value(T.EBITDA_MARGIN, {"ebitda": "25", "revenue": "100"}) == D("0.25")
    with pytest.raises(CalcError, match="must not be negative"):
        value(T.EBITDA, {"operating_income": "80", "depreciation_amortization": "-20"})


# ----------------------------------------------------------------------------------- returns
def test_roe_uses_the_average_of_opening_and_closing_equity() -> None:
    rec = record(T.ROE, {"net_income": "10", "equity_begin": "90", "equity_end": "110"})
    assert rec.result.value == D("0.1")  # 10 / ((90 + 110) / 2)
    assert not any("closing balance" in w for w in rec.warnings)


def test_roe_without_an_opening_balance_uses_closing_and_says_so() -> None:
    rec = record(T.ROE, {"net_income": "10", "equity_end": "50"})
    assert rec.result.value == D("0.2")
    assert any("closing balance used" in w for w in rec.warnings)


def test_roa_known_value() -> None:
    inputs = {"net_income": "6", "assets_begin": "100", "assets_end": "200"}
    assert value(T.ROA, inputs) == D("0.04")  # 6 / 150


@pytest.mark.parametrize("equity", ["0", "-10"])
def test_return_on_non_positive_equity_is_an_error(equity: str) -> None:
    with pytest.raises(CalcError, match="must be greater than zero"):
        value(T.ROE, {"net_income": "10", "equity_end": equity})


def test_roic_from_operating_income_and_tax_rate() -> None:
    # NOPAT = 100 x (1 - 0.25) = 75; average capital = (400 + 600) / 2 = 500; 75 / 500
    rec = record(
        T.ROIC,
        {
            "operating_income": "100",
            "tax_rate": frac("0.25"),
            "invested_capital_begin": "400",
            "invested_capital_end": "600",
        },
    )
    assert rec.result.value == D("0.15")
    assert any(s.description == "NOPAT" and s.value == D(75) for s in rec.steps)


def test_roic_from_nopat_and_ambiguity_guards() -> None:
    assert value(T.ROIC, {"nopat": "30", "invested_capital_end": "300"}) == D("0.1")
    with pytest.raises(CalcError, match="exactly one of nopat"):
        value(T.ROIC, {"invested_capital_end": "300"})
    both = {
        "nopat": "1",
        "operating_income": "1",
        "tax_rate": frac("0.2"),
        "invested_capital_end": "3",
    }
    with pytest.raises(CalcError, match="exactly one of nopat"):
        value(T.ROIC, both)
    bad_rate = {"operating_income": "1", "tax_rate": frac("1.2"), "invested_capital_end": "3"}
    with pytest.raises(CalcError, match="tax_rate"):
        value(T.ROIC, bad_rate)


def test_percent_inputs_are_converted_to_fractions() -> None:
    rec = record(
        T.ROIC,
        {
            "operating_income": "100",
            "tax_rate": frac("25", Unit.PERCENT),
            "invested_capital_end": "500",
        },
    )
    assert rec.result.value == D("0.15")
    assert any("percent converted" in s.description for s in rec.steps)


# ----------------------------------------------------------------------------------- cash flow
def test_free_cash_flow_known_value_and_scale_is_kept() -> None:
    rec = record(
        T.FREE_CASH_FLOW,
        {
            "operating_cash_flow": money("110", scale=Scale.MILLIONS),
            "capital_expenditures": money("30", scale=Scale.MILLIONS),
        },
    )
    assert rec.result.value == D(80)  # 110 - 30, in millions
    assert rec.result.scale is Scale.MILLIONS


def test_free_cash_flow_normalises_mixed_scales_to_units() -> None:
    rec = record(
        T.FREE_CASH_FLOW,
        {
            "operating_cash_flow": money("1", scale=Scale.BILLIONS),
            "capital_expenditures": money("300", scale=Scale.MILLIONS),
        },
    )
    assert rec.result.value == D(700_000_000)  # 1,000,000,000 - 300,000,000
    assert rec.result.scale is Scale.UNITS
    assert any("normalised to units" in s.description for s in rec.steps)


def test_a_negative_capex_is_rejected_because_it_would_be_added_back() -> None:
    with pytest.raises(CalcError, match="positive amount of spending"):
        value(T.FREE_CASH_FLOW, {"operating_cash_flow": "100", "capital_expenditures": "-30"})


def test_negative_free_cash_flow_warns() -> None:
    rec = record(T.FREE_CASH_FLOW, {"operating_cash_flow": "10", "capital_expenditures": "30"})
    assert rec.result.value == D(-20)
    assert any("negative" in w for w in rec.warnings)


# ----------------------------------------------------------------------------------- leverage
def test_leverage_variants() -> None:
    de = {"total_debt": "50", "total_equity": "100"}
    assert value(T.LEVERAGE, de, kind="debt_to_equity") == D("0.5")
    nd = {"total_debt": "100", "cash": "40", "ebitda": "30"}
    assert value(T.LEVERAGE, nd, kind="net_debt_to_ebitda") == D(2)  # (100 - 40) / 30
    with pytest.raises(CalcError, match=r"params\.kind"):
        value(T.LEVERAGE, nd)


def test_leverage_guards() -> None:
    with pytest.raises(CalcError, match="negative or zero equity"):
        value(T.LEVERAGE, {"total_debt": "5", "total_equity": "-1"}, kind="debt_to_equity")
    zero = {"total_debt": "5", "cash": "1", "ebitda": "0"}
    with pytest.raises(CalcError, match="zero or negative EBITDA"):
        value(T.LEVERAGE, zero, kind="net_debt_to_ebitda")
    net_cash = {"total_debt": "10", "cash": "40", "ebitda": "30"}
    rec = record(T.LEVERAGE, net_cash, kind="net_debt_to_ebitda")
    assert rec.result.value == D(-1)  # (10 - 40) / 30
    assert any("net cash" in w for w in rec.warnings)


def test_interest_coverage() -> None:
    assert value(T.COVERAGE, {"ebit": "50", "interest_expense": "10"}) == D(5)
    with pytest.raises(CalcError, match="undefined, not infinite"):
        value(T.COVERAGE, {"ebit": "50", "interest_expense": "0"})
    with pytest.raises(CalcError, match="positive amount of expense"):
        value(T.COVERAGE, {"ebit": "50", "interest_expense": "-10"})
    loss = record(T.COVERAGE, {"ebit": "-5", "interest_expense": "10"})
    assert any("negative" in w for w in loss.warnings)


# ----------------------------------------------------------------------------------- valuation
def test_pe_ratio_ttm_and_forward() -> None:
    inputs = {"price": per_share("150"), "eps": per_share("5")}
    ttm = record(T.PE_RATIO, inputs)
    assert ttm.result.value == D(30)
    assert ttm.formula == "price / eps"
    assert not ttm.warnings
    forward = record(T.PE_RATIO, inputs, basis="forward")
    assert forward.result.value == D(30)
    assert any("analyst estimate" in w for w in forward.warnings)


def test_pe_ratio_guards() -> None:
    with pytest.raises(CalcError, match="zero or negative earnings"):
        value(T.PE_RATIO, {"price": per_share("10"), "eps": per_share("-1")})
    with pytest.raises(CalcError, match="needs per_share"):
        value(T.PE_RATIO, {"price": per_share("10"), "eps": money("1")})
    eur = CalcInput(value=D(1), unit=Unit.PER_SHARE, currency="EUR", evidence_id="E2")
    with pytest.raises(CalcError, match="unit mismatch"):
        value(T.PE_RATIO, {"price": per_share("10"), "eps": eur})


def test_ev_ebitda_builds_enterprise_value_and_warns_about_omissions() -> None:
    base = {"market_cap": "1000", "total_debt": "200", "cash": "100", "ebitda": "100"}
    rec = record(T.EV_EBITDA, base)
    assert rec.result.value == D("11")  # (1000 + 200 - 100) / 100
    assert any("excludes preferred_equity and noncontrolling_interest" in w for w in rec.warnings)
    full = record(T.EV_EBITDA, {**base, "preferred_equity": "50", "noncontrolling_interest": "30"})
    assert full.result.value == D("11.8")  # 1180 / 100
    assert not full.warnings


def test_ev_ebitda_guards() -> None:
    negative = {"market_cap": "1", "total_debt": "0", "cash": "0", "ebitda": "-1"}
    with pytest.raises(CalcError, match="zero or negative EBITDA"):
        value(T.EV_EBITDA, negative)
    net_cash = {"market_cap": "10", "total_debt": "0", "cash": "50", "ebitda": "5"}
    with pytest.raises(CalcError, match="enterprise value is not positive"):
        value(T.EV_EBITDA, net_cash)


def test_efficiency_ratio_and_generic_ratio() -> None:
    rec = record(
        T.EFFICIENCY_RATIO,
        {"noninterest_expense": "60", "net_interest_income": "70", "noninterest_income": "30"},
    )
    assert rec.result.value == D("0.6")  # 60 / (70 + 30)
    assert any("bank" in w for w in rec.warnings)
    broken = {"noninterest_expense": "1", "net_interest_income": "-5", "noninterest_income": "5"}
    with pytest.raises(CalcError, match="net revenue is not positive"):
        value(T.EFFICIENCY_RATIO, broken)
    assert value(T.RATIO, {"numerator": "25", "denominator": "100"}) == D("0.25")
    with pytest.raises(CalcError, match="denominator must be greater than zero"):
        value(T.RATIO, {"numerator": "25", "denominator": "0"})


def test_basis_point_delta_in_ratio_and_percent() -> None:
    rec = record(T.BASIS_POINT_DELTA, {"from_value": frac("0.10"), "to_value": frac("0.1125")})
    assert rec.result.value == D(125)  # (0.1125 - 0.10) x 10000
    assert rec.result.unit is Unit.BASIS_POINTS
    pct = value(
        T.BASIS_POINT_DELTA,
        {"from_value": frac("10", Unit.PERCENT), "to_value": frac("11.25", Unit.PERCENT)},
    )
    assert pct == D(125)
    with pytest.raises(CalcError, match="unit mismatch"):
        value(
            T.BASIS_POINT_DELTA,
            {"from_value": frac("0.10"), "to_value": frac("11", Unit.PERCENT)},
        )


# ----------------------------------------------------------------------------------- DCF
FLAT = {"wacc": D("0.10"), "terminal_growth": D(0), "growth_rates": (D(0),)}


def test_dcf_known_value_is_a_perpetuity() -> None:
    # FCF 100 forever at 10%: PV(year 1) 90.909.. + PV(terminal value 1000) 909.09.. = 1000
    rec = record(T.DCF, {"base_fcf": "100"}, **FLAT)
    assert rec.result.value == D(1000)
    assert rec.formula.startswith("EV = sum(FCF_t")
    assert any("not a valuation" in a for a in rec.assumptions)
    assert any("WACC 10%" in a for a in rec.assumptions)


def test_dcf_applies_growth_and_reports_equity_value_per_share() -> None:
    shares = CalcInput(value=D(10), unit=Unit.SHARES, evidence_id="E3")
    rec = record(
        T.DCF,
        {"base_fcf": "100", "net_debt": "200", "shares": shares},
        wacc=D("0.10"),
        terminal_growth=D("0.02"),
        growth_rate=D("0.05"),
        forecast_years=3,
    )
    # FCF 105, 110.25, 115.7625; TV = 115.7625 x 1.02 / 0.08; all discounted at 10%
    cash, pv = D(100), D(0)
    for year in (1, 2, 3):
        cash *= D("1.05")
        pv += cash / D("1.1") ** year
    tv = cash * D("1.02") / D("0.08") / D("1.1") ** 3
    assert abs(rec.result.value - (pv + tv)) < D("1e-9")
    per_share = next(s for s in rec.steps if s.description == "equity value per share")
    assert abs(per_share.value - (rec.result.value - 200) / 10) < D("1e-9")
    assert rec.input_evidence_ids == ("E1", "E3")


@pytest.mark.parametrize(
    ("params", "message"),
    [
        (
            {"wacc": D("0.05"), "terminal_growth": D("0.05"), "growth_rates": (D(0),)},
            "must be below WACC",
        ),
        (
            {"wacc": D("0.05"), "terminal_growth": D("0.06"), "growth_rates": (D(0),)},
            "must be below WACC",
        ),
        ({"terminal_growth": D("0.02"), "growth_rates": (D(0),)}, "needs wacc and terminal_growth"),
        ({"wacc": D("0.1"), "terminal_growth": D("0.02")}, "does not estimate growth"),
    ],
)
def test_dcf_refuses_unstated_or_impossible_assumptions(
    params: dict[str, object], message: str
) -> None:
    with pytest.raises(CalcError, match=message):
        value(T.DCF, {"base_fcf": "100"}, **params)


def test_dcf_needs_a_positive_base() -> None:
    with pytest.raises(CalcError, match="base_fcf must be greater than zero"):
        value(T.DCF, {"base_fcf": "-5"}, **FLAT)


def test_dcf_sensitivity_grid_centre_is_the_base_case_and_is_monotone() -> None:
    data = run(
        T.DCF,
        {"base_fcf": money("100", scale=Scale.MILLIONS)},
        wacc=D("0.09"),
        terminal_growth=D("0.025"),
        growth_rate=D("0.05"),
        forecast_years=5,
        sensitivity=True,
    )
    grid = data.sensitivity
    assert grid is not None
    assert data.statement_tag == "INTERPRETATION"
    assert grid.values[2][2] == data.record.result.value  # same units and scale as the result
    assert len(grid.waccs) == len(grid.terminal_growths) == 5
    for row in grid.values:  # higher WACC, lower value
        cells = [c for c in row if c is not None]
        assert cells == sorted(cells, reverse=True)
    for column in range(5):  # higher terminal growth, higher value
        cells = [c for row in grid.values if (c := row[column]) is not None]
        assert cells == sorted(cells)


def test_dcf_grid_shows_an_undefined_cell_as_none_not_zero_or_infinity() -> None:
    grid = run(
        T.DCF,
        {"base_fcf": "100"},
        wacc=D("0.05"),
        terminal_growth=D("0.04"),
        growth_rates=(D(0),),
        sensitivity=True,
    ).sensitivity
    assert grid is not None
    undefined = [
        (g, w)
        for g, row in zip(grid.terminal_growths, grid.values, strict=True)
        for w, cell in zip(grid.waccs, row, strict=True)
        if cell is None
    ]
    assert undefined
    assert all(g >= w for g, w in undefined)
    assert all(cell is None or cell > 0 for row in grid.values for cell in row)


# ----------------------------------------------------------------------------------- statistics
SERIES = {"A": "1", "B": "2", "C": "3", "D": "4", "E": "10"}


@pytest.mark.parametrize(
    ("statistic", "expected"),
    [("mean", D(4)), ("median", D(3)), ("min", D(1)), ("max", D(10))],
)
def test_summary_statistics_known_values(statistic: str, expected: Decimal) -> None:
    assert value(T.SUMMARY_STATISTICS, SERIES, statistic=statistic) == expected


def test_stdev_is_the_sample_deviation_and_matches_the_standard_library() -> None:
    result = value(T.SUMMARY_STATISTICS, SERIES, statistic="stdev")
    assert abs(float(result) - statistics.stdev([1, 2, 3, 4, 10])) < 1e-12


def test_percentile_interpolates_linearly() -> None:
    pct = {"statistic": "percentile"}
    assert value(T.SUMMARY_STATISTICS, SERIES, percentile=D(25), **pct) == D(2)
    # position 0.9 x 4 = 3.6 -> 4 + 0.6 x (10 - 4)
    assert value(T.SUMMARY_STATISTICS, SERIES, percentile=D(90), **pct) == D("7.6")
    assert value(T.SUMMARY_STATISTICS, SERIES, percentile=D(100), **pct) == D(10)
    with pytest.raises(CalcError, match="percentile"):
        value(T.SUMMARY_STATISTICS, SERIES, **pct)


def test_median_of_an_even_count_is_the_mean_of_the_middle_two() -> None:
    even = {"A": "1", "B": "2", "C": "3", "D": "10"}
    assert value(T.SUMMARY_STATISTICS, even, statistic="median") == D("2.5")


def test_statistics_guards() -> None:
    with pytest.raises(CalcError, match="at least 2 values"):
        value(T.SUMMARY_STATISTICS, {"A": "1"}, statistic="stdev")
    with pytest.raises(CalcError, match=r"params\.statistic"):
        value(T.SUMMARY_STATISTICS, SERIES)
    with pytest.raises(CalcError, match="unit mismatch"):
        value(T.SUMMARY_STATISTICS, {"A": money("1"), "B": frac("2")}, statistic="mean")


def test_statistics_keep_the_input_unit_and_scale() -> None:
    rec = record(
        T.SUMMARY_STATISTICS,
        {"A": money("10", scale=Scale.MILLIONS), "B": money("20", scale=Scale.MILLIONS)},
        statistic="mean",
    )
    assert (rec.result.value, rec.result.unit, rec.result.scale) == (
        D(15),
        Unit.CURRENCY,
        Scale.MILLIONS,
    )
    ratios = record(T.SUMMARY_STATISTICS, {"A": frac("0.1"), "B": frac("0.3")}, statistic="mean")
    assert ratios.result.unit is Unit.RATIO


def test_peer_ranking_with_a_tie() -> None:
    entries = {"A": "10", "B": "20", "C": "20", "D": "5"}
    best = record(T.PEER_RANKING, entries, target="B")
    assert best.result.value == D(1)
    assert best.result.unit is Unit.COUNT
    assert any("tie" in w for w in best.warnings)
    assert value(T.PEER_RANKING, entries, target="A") == D(3)  # competition ranking: 1, 1, 3, 4
    assert value(T.PEER_RANKING, entries, target="D") == D(4)
    assert value(T.PEER_RANKING, entries, target="D", order="ascending") == D(1)


def test_peer_ranking_guards() -> None:
    with pytest.raises(CalcError, match="not one of the ranked entries"):
        value(T.PEER_RANKING, {"A": "1", "B": "2"}, target="Z")
    with pytest.raises(CalcError, match="at least 2 inputs"):
        value(T.PEER_RANKING, {"A": "1"}, target="A")


# ----------------------------------------------------------------------------------- validation
def test_unknown_and_missing_inputs_are_errors_that_name_the_fix() -> None:
    with pytest.raises(CalcError, match=r"unknown input.*curent"):
        value(T.GROWTH_YOY, {"curent": "1", "prior": "1"})
    with pytest.raises(CalcError, match=r"missing required input.*prior"):
        value(T.GROWTH_YOY, {"current": "1"})


def test_a_ratio_input_where_money_is_needed_is_a_unit_error() -> None:
    with pytest.raises(CalcError, match="needs currency"):
        value(T.FREE_CASH_FLOW, {"operating_cash_flow": frac("1"), "capital_expenditures": "1"})


def test_currency_mismatch_is_an_error() -> None:
    with pytest.raises(CalcError, match="unit mismatch"):
        value(T.GROWTH_YOY, {"current": money("1", currency="EUR"), "prior": money("1")})


def test_every_input_must_name_its_evidence() -> None:
    with pytest.raises(ValidationError):
        CalcInput.model_validate({"value": "1", "unit": "currency", "currency": "USD"})


@pytest.mark.parametrize("bad", ["NaN", "Infinity"])
def test_non_finite_numbers_never_reach_the_arithmetic(bad: str) -> None:
    with pytest.raises((ValidationError, CalcError)):
        value(T.GROWTH_YOY, {"current": money(bad), "prior": "1"})


def test_implausibly_large_inputs_are_rejected_rather_than_overflowing() -> None:
    with pytest.raises(CalcError, match="implausibly large"):
        value(T.GROWTH_YOY, {"current": "1", "prior": money("1e30")})


Y25 = span(date(2025, 1, 1), date(2025, 12, 31), "FY2025")
Y24 = span(date(2024, 1, 1), date(2024, 12, 31), "FY2024")
Q4_25 = span(date(2025, 10, 1), date(2025, 12, 31), "FY2025Q4")
Q3_25 = span(date(2025, 7, 1), date(2025, 9, 30), "FY2025Q3")
Q4_24 = span(date(2024, 10, 1), date(2024, 12, 31), "FY2024Q4")


def test_yoy_checks_that_the_periods_are_a_year_apart() -> None:
    ok = record(
        T.GROWTH_YOY, {"current": money("110", period=Y25), "prior": money("100", period=Y24)}
    )
    assert ok.period == Y25
    with pytest.raises(CalcError, match="350-380 days apart"):
        value(T.GROWTH_YOY, {"current": money("1", period=Y25), "prior": money("1", period=Q3_25)})


def test_a_quarter_is_not_compared_with_a_year() -> None:
    inputs = {"current": money("1", period=Y25), "prior": money("1", period=Q4_24)}
    with pytest.raises(CalcError, match="a quarter cannot be compared with a year"):
        value(T.GROWTH_YOY, inputs)


def test_qoq_checks_consecutive_quarters() -> None:
    ok = {"current": money("110", period=Q4_25), "prior": money("100", period=Q3_25)}
    assert value(T.GROWTH_QOQ, ok) == D("0.1")
    far = {"current": money("1", period=Q4_25), "prior": money("1", period=Q4_24)}
    with pytest.raises(CalcError, match="75-107 days apart"):
        value(T.GROWTH_QOQ, far)


def test_margin_inputs_must_describe_the_same_period() -> None:
    mismatched = {"net_income": money("1", period=Q4_25), "revenue": money("1", period=Y25)}
    with pytest.raises(CalcError, match="same period"):
        value(T.MARGIN, mismatched, kind="net")


def test_undated_inputs_are_computed_with_a_visible_warning() -> None:
    rec = record(T.MARGIN, {"net_income": money("1", period=Y25), "revenue": "10"}, kind="net")
    assert any("period not stated for revenue" in w for w in rec.warnings)


def test_return_balances_must_sit_at_the_flows_boundaries() -> None:
    flow = money("10", period=Y25)
    closing = money("100", period=Y25)  # a balance at 2025-12-31
    rec = record(
        T.ROE, {"net_income": flow, "equity_end": closing, "equity_begin": money("90", period=Y24)}
    )
    assert rec.result.value > 0
    with pytest.raises(CalcError, match="equity_end is at"):
        value(T.ROE, {"net_income": flow, "equity_end": money("100", period=Y24)})
    stale_open = {
        "net_income": flow,
        "equity_end": closing,
        "equity_begin": money("90", period=Q3_25),
    }
    with pytest.raises(CalcError, match="opening balance"):
        value(T.ROE, stale_open)


# ----------------------------------------------------------------------------------- traceability
def test_the_record_carries_per_input_evidence_a_version_and_numbered_ids() -> None:
    rec = record(
        T.MARGIN,
        {"net_income": money("5", ev="E7"), "revenue": money("50", ev="E9")},
        kind="net",
    )
    assert rec.input_evidence == {"net_income": "E7", "revenue": "E9"}
    assert rec.input_evidence_ids == ("E7", "E9")
    assert rec.version == "1.0.0"
    assert rec.calc_id == "C1"
    assert rec.entity_id == "TEST"
    assert [s.description for s in rec.steps][-2:] == ["net margin", "net margin as a percentage"]
