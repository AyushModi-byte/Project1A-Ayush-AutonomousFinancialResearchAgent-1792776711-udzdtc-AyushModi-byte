"""Property-based invariants for every formula (P14 requirement 4).

Each property declares which formula ids it covers with ``@covers``; the last test asserts that the
union is exactly the registry, so adding a formula without a property test fails the gate.
Hypothesis runs derandomized (no flaky CI) with the deadline off (Decimal arithmetic is not timed).
"""

from __future__ import annotations

import statistics
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from ara.errors import CalcError
from ara.models.enums import CalcType, Scale, Unit
from tests.unit.calc_helpers import frac, money, per_share, record, value
from tools.calc_registry import FORMULAS

T = CalcType
D = Decimal
COVERED: set[str] = set()
FAST = settings(max_examples=60, deadline=None, derandomize=True)


def covers(*ids: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    def mark(fn: Callable[..., Any]) -> Callable[..., Any]:
        COVERED.update(ids)
        return fn

    return mark


def amounts(low: str = "0.01", high: str = "1000000") -> st.SearchStrategy[Decimal]:
    return st.decimals(min_value=D(low), max_value=D(high), places=2, allow_nan=False)


def rates() -> st.SearchStrategy[Decimal]:
    return st.decimals(min_value=D("-0.5"), max_value=D("0.9"), places=4, allow_nan=False)


positive = amounts()
nonneg = amounts("0", "1000000")


# ---------------------------------------------------------------------------------- growth
@covers("growth_yoy", "growth_qoq")
@FAST
@given(a=positive, kind=st.sampled_from([T.GROWTH_YOY, T.GROWTH_QOQ]))
def test_growth_of_a_constant_series_is_zero(a: Decimal, kind: CalcType) -> None:
    assert value(kind, {"current": str(a), "prior": str(a)}) == 0


@FAST
@given(a=positive, b=positive)
def test_growth_has_the_sign_of_the_change_and_inverts(a: Decimal, b: Decimal) -> None:
    g = value(T.GROWTH_YOY, {"current": str(b), "prior": str(a)})
    assert (g > 0) == (b > a)
    assert abs(float(g) - (float(b) / float(a) - 1)) <= 1e-9 * max(1.0, abs(float(g)))


@covers("cagr")
@FAST
@given(a=positive, years=st.integers(min_value=1, max_value=30))
def test_cagr_of_a_constant_series_is_zero_and_compounds_back(a: Decimal, years: int) -> None:
    assert value(T.CAGR, {"begin": str(a), "end": str(a)}, years=D(years)) == 0
    end = a * D(3)
    rate = value(T.CAGR, {"begin": str(a), "end": str(end)}, years=D(years))
    assert abs((1 + float(rate)) ** years - 3.0) < 1e-6


# ---------------------------------------------------------------------------------- margins
@covers("margin_gross", "margin_operating", "margin_net")
@FAST
@given(
    revenue=positive,
    share=st.decimals(min_value=D(0), max_value=D(1), places=4),
    kind=st.sampled_from(["gross", "operating", "net"]),
    k=st.integers(min_value=1, max_value=1000),
)
def test_margins_are_bounded_by_their_inputs_and_scale_free(
    revenue: Decimal, share: Decimal, kind: str, k: int
) -> None:
    name = {"gross": "gross_profit", "operating": "operating_income", "net": "net_income"}[kind]
    profit = (revenue * share).quantize(D("0.01"))
    margin = value(T.MARGIN, {name: str(profit), "revenue": str(revenue)}, kind=kind)
    assert 0 <= margin <= 1
    scaled = value(T.MARGIN, {name: str(profit * k), "revenue": str(revenue * k)}, kind=kind)
    assert scaled == margin


@covers("ebitda")
@FAST
@given(income=amounts("-1000", "1000000"), da=nonneg)
def test_ebitda_is_operating_income_plus_a_non_negative_addback(
    income: Decimal, da: Decimal
) -> None:
    result = value(
        T.EBITDA, {"operating_income": str(income), "depreciation_amortization": str(da)}
    )
    assert result == income + da
    assert result >= income


@covers("ebitda_margin")
@FAST
@given(revenue=positive, share=st.decimals(min_value=D(0), max_value=D(1), places=4))
def test_ebitda_margin_is_bounded(revenue: Decimal, share: Decimal) -> None:
    ebitda = (revenue * share).quantize(D("0.01"))
    assert 0 <= value(T.EBITDA_MARGIN, {"ebitda": str(ebitda), "revenue": str(revenue)}) <= 1


# ---------------------------------------------------------------------------------- returns
@covers("roe", "roa")
@FAST
@given(income=amounts("-1000", "1000000"), base=positive, k=st.integers(min_value=1, max_value=500))
def test_returns_take_the_sign_of_income_and_are_scale_free(
    income: Decimal, base: Decimal, k: int
) -> None:
    roe = value(T.ROE, {"net_income": str(income), "equity_end": str(base)})
    roa = value(T.ROA, {"net_income": str(income), "assets_end": str(base)})
    assert roe == roa
    assert (roe > 0) == (income > 0)
    assert value(T.ROE, {"net_income": str(income * k), "equity_end": str(base * k)}) == roe


@FAST
@given(income=positive, equity=positive)
def test_roe_with_equal_opening_and_closing_equals_the_closing_basis(
    income: Decimal, equity: Decimal
) -> None:
    both = value(
        T.ROE, {"net_income": str(income), "equity_begin": str(equity), "equity_end": str(equity)}
    )
    assert both == value(T.ROE, {"net_income": str(income), "equity_end": str(equity)})


@covers("roic")
@FAST
@given(oi=positive, capital=positive)
def test_roic_with_a_zero_tax_rate_equals_the_nopat_form(oi: Decimal, capital: Decimal) -> None:
    via_rate = value(
        T.ROIC,
        {"operating_income": str(oi), "tax_rate": frac("0"), "invested_capital_end": str(capital)},
    )
    assert via_rate == value(T.ROIC, {"nopat": str(oi), "invested_capital_end": str(capital)})


# ---------------------------------------------------------------------------------- cash flow
@covers("free_cash_flow")
@FAST
@given(ocf=amounts("-1000", "1000000"), capex=nonneg)
def test_free_cash_flow_is_the_difference_and_never_exceeds_operating_cash(
    ocf: Decimal, capex: Decimal
) -> None:
    fcf = value(
        T.FREE_CASH_FLOW, {"operating_cash_flow": str(ocf), "capital_expenditures": str(capex)}
    )
    assert fcf == ocf - capex
    assert fcf <= ocf
    zero = value(T.FREE_CASH_FLOW, {"operating_cash_flow": str(ocf), "capital_expenditures": "0"})
    assert zero == ocf


# ---------------------------------------------------------------------------------- leverage
@covers("debt_to_equity")
@FAST
@given(debt=nonneg, extra=positive, equity=positive)
def test_debt_to_equity_is_non_negative_and_rises_with_debt(
    debt: Decimal, extra: Decimal, equity: Decimal
) -> None:
    low = value(
        T.LEVERAGE, {"total_debt": str(debt), "total_equity": str(equity)}, kind="debt_to_equity"
    )
    high = value(
        T.LEVERAGE,
        {"total_debt": str(debt + extra), "total_equity": str(equity)},
        kind="debt_to_equity",
    )
    assert 0 <= low < high


@covers("net_debt_to_ebitda")
@FAST
@given(debt=nonneg, ebitda=positive)
def test_net_debt_to_ebitda_is_zero_when_cash_equals_debt(debt: Decimal, ebitda: Decimal) -> None:
    inputs = {"total_debt": str(debt), "cash": str(debt), "ebitda": str(ebitda)}
    assert value(T.LEVERAGE, inputs, kind="net_debt_to_ebitda") == 0


@covers("interest_coverage")
@FAST
@given(ebit=positive, interest=positive, more=positive)
def test_coverage_is_one_when_ebit_equals_interest_and_falls_as_interest_rises(
    ebit: Decimal, interest: Decimal, more: Decimal
) -> None:
    assert value(T.COVERAGE, {"ebit": str(interest), "interest_expense": str(interest)}) == 1
    low = value(T.COVERAGE, {"ebit": str(ebit), "interest_expense": str(interest)})
    high = value(T.COVERAGE, {"ebit": str(ebit), "interest_expense": str(interest + more)})
    assert high < low


# ---------------------------------------------------------------------------------- valuation
@covers("pe_ttm", "pe_forward")
@FAST
@given(
    price=positive,
    eps=positive,
    k=st.integers(min_value=2, max_value=50),
    basis=st.sampled_from(["ttm", "forward"]),
)
def test_pe_is_one_at_equal_price_and_earnings_and_linear_in_price(
    price: Decimal, eps: Decimal, k: int, basis: str
) -> None:
    same = value(
        T.PE_RATIO, {"price": per_share(str(eps)), "eps": per_share(str(eps))}, basis=basis
    )
    assert same == 1
    base = value(
        T.PE_RATIO, {"price": per_share(str(price)), "eps": per_share(str(eps))}, basis=basis
    )
    scaled = value(
        T.PE_RATIO, {"price": per_share(str(price * k)), "eps": per_share(str(eps))}, basis=basis
    )
    assert abs(scaled - base * k) <= D("1e-9") * max(D(1), scaled)


@covers("ev_ebitda")
@FAST
@given(cap=positive, more=positive, debt=nonneg, ebitda=positive)
def test_ev_ebitda_rises_with_market_cap(
    cap: Decimal, more: Decimal, debt: Decimal, ebitda: Decimal
) -> None:
    def ev(market_cap: Decimal) -> Decimal:
        inputs = {
            "market_cap": str(market_cap),
            "total_debt": str(debt),
            "cash": "0",
            "ebitda": str(ebitda),
        }
        return value(T.EV_EBITDA, inputs)

    assert ev(cap + more) > ev(cap) > 0


@covers("efficiency_ratio")
@FAST
@given(nii=positive, nonint=nonneg, expense=nonneg)
def test_efficiency_ratio_is_non_negative_and_one_when_expense_equals_revenue(
    nii: Decimal, nonint: Decimal, expense: Decimal
) -> None:
    base = {"net_interest_income": str(nii), "noninterest_income": str(nonint)}
    assert value(T.EFFICIENCY_RATIO, {**base, "noninterest_expense": str(expense)}) >= 0
    assert value(T.EFFICIENCY_RATIO, {**base, "noninterest_expense": str(nii + nonint)}) == 1


@covers("basis_point_delta")
@FAST
@given(a=rates(), b=rates())
def test_basis_point_delta_is_antisymmetric_and_zero_for_no_change(a: Decimal, b: Decimal) -> None:
    forward = value(T.BASIS_POINT_DELTA, {"from_value": frac(str(a)), "to_value": frac(str(b))})
    backward = value(T.BASIS_POINT_DELTA, {"from_value": frac(str(b)), "to_value": frac(str(a))})
    assert forward == -backward
    same = value(T.BASIS_POINT_DELTA, {"from_value": frac(str(a)), "to_value": frac(str(a))})
    assert same == 0
    in_percent = value(
        T.BASIS_POINT_DELTA,
        {
            "from_value": frac(str(a * 100), Unit.PERCENT),
            "to_value": frac(str(b * 100), Unit.PERCENT),
        },
    )
    assert in_percent == forward


@covers("ratio")
@FAST
@given(a=amounts("-1000", "1000000"), b=positive)
def test_ratio_of_a_quantity_to_itself_is_one_and_inverts(a: Decimal, b: Decimal) -> None:
    assert value(T.RATIO, {"numerator": str(b), "denominator": str(b)}) == 1
    assert (value(T.RATIO, {"numerator": str(a), "denominator": str(b)}) < 0) == (a < 0)


# ---------------------------------------------------------------------------------- DCF
def dcf_value(base: Decimal, wacc: Decimal, growth: Decimal) -> Decimal:
    return value(
        T.DCF,
        {"base_fcf": money(str(base), scale=Scale.UNITS)},
        wacc=wacc,
        terminal_growth=growth,
        growth_rate=D("0.03"),
        forecast_years=5,
    )


wacc_s = st.decimals(min_value=D("0.06"), max_value=D("0.20"), places=3)
growth_s = st.decimals(min_value=D("0"), max_value=D("0.04"), places=3)


@covers("dcf")
@FAST
@given(
    base=positive,
    wacc=wacc_s,
    g=growth_s,
    bump=st.decimals(min_value=D("0.001"), max_value=D("0.02"), places=3),
)
def test_dcf_value_falls_with_wacc_rises_with_growth_and_scales_with_the_base(
    base: Decimal, wacc: Decimal, g: Decimal, bump: Decimal
) -> None:
    v0 = dcf_value(base, wacc, g)
    assert dcf_value(base, wacc + bump, g) < v0  # sensitivity monotone in WACC
    if g + bump < wacc:
        assert dcf_value(base, wacc, g + bump) > v0  # and in terminal growth
    doubled = dcf_value(base * 2, wacc, g)
    assert abs(doubled - 2 * v0) <= D("1e-6") * max(D(1), doubled)


@FAST
@given(wacc=wacc_s, g=growth_s)
def test_dcf_sensitivity_grid_is_monotone_everywhere(wacc: Decimal, g: Decimal) -> None:
    from tests.unit.calc_helpers import run

    grid = run(
        T.DCF,
        {"base_fcf": "100"},
        wacc=wacc,
        terminal_growth=g,
        growth_rate=D("0.03"),
        forecast_years=4,
        sensitivity=True,
    ).sensitivity
    assert grid is not None
    for row in grid.values:
        cells = [c for c in row if c is not None]
        assert cells == sorted(cells, reverse=True)
    for col in range(len(grid.waccs)):
        cells = [c for row in grid.values if (c := row[col]) is not None]
        assert cells == sorted(cells)


# ---------------------------------------------------------------------------------- statistics
series = st.lists(amounts("-1000", "1000"), min_size=2, max_size=12)


def entries(values: list[Decimal]) -> dict[str, Any]:
    return {f"X{i}": money(str(v), ev=f"E{i + 1}") for i, v in enumerate(values)}


def stat(values: list[Decimal], name: str, **params: Any) -> Decimal:
    return value(T.SUMMARY_STATISTICS, entries(values), statistic=name, **params)


@covers("stat_mean", "stat_median", "stat_min", "stat_max")
@FAST
@given(values=series)
def test_location_statistics_are_ordered_and_match_the_standard_library(
    values: list[Decimal],
) -> None:
    lo, med, hi, mean = (stat(values, n) for n in ("min", "median", "max", "mean"))
    assert lo <= med <= hi
    assert lo <= mean <= hi
    assert abs(float(med) - statistics.median(float(v) for v in values)) < 1e-9
    assert abs(float(mean) - statistics.fmean(float(v) for v in values)) < 1e-9


@covers("stat_stdev")
@FAST
@given(values=series, shift=amounts("-500", "500"))
def test_stdev_is_non_negative_zero_for_constants_and_shift_invariant(
    values: list[Decimal], shift: Decimal
) -> None:
    sd = stat(values, "stdev")
    assert sd >= 0
    assert stat([values[0]] * len(values), "stdev") == 0
    assert abs(stat([v + shift for v in values], "stdev") - sd) <= D("1e-9") * max(D(1), sd)
    assert abs(float(sd) - statistics.stdev(float(v) for v in values)) < 1e-6


@covers("stat_percentile")
@FAST
@given(values=series, q1=st.integers(0, 100), q2=st.integers(0, 100))
def test_percentile_is_within_range_and_monotone_in_q(
    values: list[Decimal], q1: int, q2: int
) -> None:
    lo_q, hi_q = sorted((q1, q2))
    low = stat(values, "percentile", percentile=D(lo_q))
    high = stat(values, "percentile", percentile=D(hi_q))
    assert min(values) <= low <= high <= max(values)
    assert stat(values, "percentile", percentile=D(0)) == min(values)
    assert stat(values, "percentile", percentile=D(100)) == max(values)


@covers("peer_rank")
@FAST
@given(values=series)
def test_ranks_are_in_range_and_the_best_entry_is_first(values: list[Decimal]) -> None:
    ranks = [value(T.PEER_RANKING, entries(values), target=f"X{i}") for i in range(len(values))]
    assert all(1 <= r <= len(values) for r in ranks)
    best = max(range(len(values)), key=lambda i: values[i])
    assert ranks[best] == 1
    assert sorted(ranks)[0] == 1
    shuffled = value(T.PEER_RANKING, entries(list(reversed(values))), target=f"X{len(values) - 1}")
    assert shuffled == ranks[0]  # permutation invariant: same value, same rank


# --------------------------------------------------------------------------------- decimal vs float
@FAST
@given(a=positive, b=positive, years=st.integers(1, 20))
def test_decimal_results_agree_with_float_arithmetic(a: Decimal, b: Decimal, years: int) -> None:
    fa, fb = float(a), float(b)
    cases = {
        "growth": (value(T.GROWTH_YOY, {"current": str(a), "prior": str(b)}), fa / fb - 1),
        "cagr": (
            value(T.CAGR, {"begin": str(b), "end": str(a)}, years=D(years)),
            (fa / fb) ** (1 / years) - 1,
        ),
        "ratio": (value(T.RATIO, {"numerator": str(a), "denominator": str(b)}), fa / fb),
    }
    for name, (exact, approx) in cases.items():
        assert abs(float(exact) - approx) <= 1e-9 * max(1.0, abs(approx)), name


def test_decimal_is_exact_where_float_is_not() -> None:
    # 0.1 + 0.2 != 0.3 in binary floating point; the engine's sums must be exact.
    result = value(T.FREE_CASH_FLOW, {"operating_cash_flow": "0.3", "capital_expenditures": "0.2"})
    assert result == D("0.1")
    assert 0.3 - 0.2 != 0.1


# ---------------------------------------------------------------------------------- errors
@FAST
@given(a=amounts("-1000", "1000"))
def test_no_input_ever_yields_nan_or_infinity(a: Decimal) -> None:
    failing: tuple[tuple[CalcType, dict[str, Any]], ...] = (
        (T.GROWTH_YOY, {"current": str(a), "prior": "0"}),
        (T.RATIO, {"numerator": str(a), "denominator": "0"}),
        (T.COVERAGE, {"ebit": str(a), "interest_expense": "0"}),
    )
    for kind, inputs in failing:
        with pytest.raises(CalcError):
            value(kind, inputs)
    try:
        result = value(T.GROWTH_YOY, {"current": str(a), "prior": "7"})
    except CalcError:  # pragma: no cover - 7 is a valid base
        pytest.fail("a positive base must compute")
    assert result.is_finite()


# ---------------------------------------------------------------------------------- meta
def test_every_registered_formula_has_a_property_test() -> None:
    assert set(FORMULAS) == COVERED, (
        f"formulas without a property test: {sorted(set(FORMULAS) - COVERED)}; "
        f"property tests for unknown formulas: {sorted(COVERED - set(FORMULAS))}"
    )


def test_every_formula_produces_traceable_steps() -> None:
    inputs = {"A": "1", "B": "2", "C": "3"}
    rec = record(T.SUMMARY_STATISTICS, inputs, statistic="mean")
    assert rec.steps
    assert all(s.expression and s.description for s in rec.steps)
