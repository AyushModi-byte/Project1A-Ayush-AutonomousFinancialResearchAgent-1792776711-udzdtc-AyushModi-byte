"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

import statistics
from decimal import Decimal

import pytest
from pydantic import ValidationError

from ara.errors import CalcError
from ara.models.enums import Scale, Unit
from tests.unit.calc_helpers import frac, money, record, run, value
from tests.unit.test_calc_formulas_support import (
    FLAT,
    Q3_25,
    Q4_24,
    Q4_25,
    SERIES,
    Y24,
    Y25,
    D,
    T,
)
from tools.calc_models import CalcInput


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
