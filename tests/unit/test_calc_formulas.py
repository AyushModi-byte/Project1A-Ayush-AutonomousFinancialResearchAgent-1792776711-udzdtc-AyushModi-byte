"""Known-value, guard, unit and period tests for the calculation engine (P14).

Every expected number below is worked by hand in the comment beside it, not produced by the code
under test. Property-based invariants are in ``test_calc_properties.py``.
"""

from __future__ import annotations

import pytest

from ara.errors import CalcError
from ara.models.enums import Scale, Unit
from tests.unit.calc_helpers import frac, money, per_share, record, value
from tests.unit.test_calc_formulas_support import (
    D,
    T,
)
from tools.calc_models import CalcInput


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
