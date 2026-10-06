"""The ratio, growth, return, leverage and valuation formulas (T12; PRD §42).

Each function takes a :class:`~tools.calc_support.Calc` (already bound and normalised), records its
intermediate values through ``Calc.step`` and returns an :class:`~tools.calc_support.Outcome`. The
guards live next to the arithmetic they protect, with the reason in the message, because "division
by zero" is not something a researcher can act on and "no interest expense: coverage is undefined,
not infinite" is.

Formula definitions, references and the verification record are in ``tools/formulas.yaml``; the
``formula_id`` each function returns is the key into it. Fractions (growth, margins, returns) are
returned as fractions with unit ``ratio`` (0.125 = 12.5%); each also records a percent step.
"""

from __future__ import annotations

from decimal import Decimal

from ara.errors import CalcError
from ara.models.enums import Unit
from tools.calc_support import Calc, Outcome, fmt

__all__ = [
    "basis_point_delta",
    "cagr",
    "coverage",
    "debt_to_equity",
    "ebitda",
    "ebitda_margin",
    "efficiency_ratio",
    "ev_ebitda",
    "free_cash_flow",
    "growth",
    "margin",
    "net_debt_to_ebitda",
    "pe_ratio",
    "ratio",
    "roa",
    "roe",
    "roic",
]

_ONE = Decimal(1)
_TWO = Decimal(2)
_HUNDRED = Decimal(100)
_BPS = Decimal(10_000)


def _percent(c: Calc, label: str, value: Decimal) -> None:
    c.step(f"{label} as a percentage", f"{fmt(value)} x 100", value * _HUNDRED)


def _quotient(c: Calc, label: str, numerator: str, denominator: str) -> Decimal:
    n, d = c.v(numerator), c.v(denominator)
    result = c.step(label, f"{numerator} / {denominator} = {fmt(n)} / {fmt(d)}", n / d)
    _percent(c, label, result)
    return result


def growth(c: Calc, formula_id: str) -> Outcome:
    """Period-over-period growth: ``current / prior - 1``."""
    current, prior = c.v("current"), c.v("prior")
    if prior == 0:
        raise CalcError("growth is undefined when the prior value is zero")
    if prior < 0:
        raise CalcError(
            f"prior value is negative ({fmt(prior)}); a percentage change from a negative base "
            "has no agreed sign convention - report the absolute change instead"
        )
    if current < 0:
        c.warn("the current value is negative; the growth rate is below -100%")
    c.step("absolute change", f"current - prior = {fmt(current)} - {fmt(prior)}", current - prior)
    quotient = c.step("ratio", "current / prior", current / prior)
    result = c.step("growth", f"{fmt(quotient)} - 1", quotient - _ONE)
    _percent(c, "growth", result)
    return Outcome(result, Unit.RATIO, formula_id)


def cagr(c: Calc, formula_id: str) -> Outcome:
    """Compound annual growth rate: ``(end / begin) ** (1 / years) - 1``."""
    begin, end = c.v("begin"), c.v("end")
    years = c.decimal_param("years")
    if begin <= 0:
        raise CalcError(
            f"CAGR needs a positive beginning value; got {fmt(begin)} (a negative or zero base "
            "has no real compound rate)"
        )
    if end < 0:
        raise CalcError(f"CAGR needs a non-negative ending value; got {fmt(end)}")
    if years < 1:
        c.warn("fewer than one year: annualising a short period extrapolates it")
    c.assume(f"{fmt(years)} years elapsed between the two values (periods, not data points)")
    quotient = c.step("end / begin", f"{fmt(end)} / {fmt(begin)}", end / begin)
    exponent = c.step("exponent", f"1 / {fmt(years)}", _ONE / years)
    result = c.step("CAGR", f"{fmt(quotient)} ** {fmt(exponent)} - 1", quotient**exponent - _ONE)
    _percent(c, "CAGR", result)
    return Outcome(result, Unit.RATIO, formula_id)


_MARGIN_NUMERATOR = {"gross": "gross_profit", "operating": "operating_income", "net": "net_income"}


def margin(c: Calc, formula_id: str, numerator: str | None = None) -> Outcome:
    """Profit as a fraction of revenue (gross, operating, net, EBITDA)."""
    name = numerator or _MARGIN_NUMERATOR[formula_id.removeprefix("margin_")]
    revenue = c.positive("revenue", "a margin on zero or negative revenue is meaningless")
    profit = c.v(name)
    if formula_id == "margin_gross" and profit > revenue:
        raise CalcError(
            f"gross profit ({fmt(profit)}) exceeds revenue ({fmt(revenue)}); check the inputs "
            "and their scale"
        )
    label = "EBITDA margin" if numerator else f"{formula_id.removeprefix('margin_')} margin"
    result = _quotient(c, label, name, "revenue")
    if result > _ONE:
        c.warn(f"{name} exceeds revenue (margin above 100%); check the inputs and their scale")
    return Outcome(result, Unit.RATIO, formula_id)


def ebitda(c: Calc, formula_id: str) -> Outcome:
    """EBITDA built up from operating income: ``operating income + D&A``."""
    amortisation = c.non_negative(
        "depreciation_amortization", "supply D&A as a positive add-back, not a negative cash line"
    )
    income = c.v("operating_income")
    result = c.step(
        "EBITDA",
        f"operating_income + depreciation_amortization = {fmt(income)} + {fmt(amortisation)}",
        income + amortisation,
    )
    c.warn("EBITDA is a non-GAAP measure; companies define the add-backs differently")
    return Outcome(result, Unit.CURRENCY, formula_id)


def ebitda_margin(c: Calc, formula_id: str) -> Outcome:
    """EBITDA as a fraction of revenue."""
    return margin(c, formula_id, "ebitda")


def _average(c: Calc, label: str, end: str, begin: str) -> Decimal:
    closing = c.positive(end, f"{label} must be positive for a return on it to mean anything")
    if not c.has(begin):
        c.warn(f"{label}: closing balance used, not the average; not comparable with average-based")
        return closing
    opening = c.positive(begin, f"{label} must be positive for a return on it to mean anything")
    return c.step(
        f"average {label}", f"({fmt(opening)} + {fmt(closing)}) / 2", (opening + closing) / _TWO
    )


def roe(c: Calc, formula_id: str) -> Outcome:
    """Return on equity: ``net income / average shareholders' equity``."""
    base = _average(c, "equity", "equity_end", "equity_begin")
    income = c.v("net_income")
    result = c.step("ROE", f"net_income / equity = {fmt(income)} / {fmt(base)}", income / base)
    _percent(c, "ROE", result)
    return Outcome(result, Unit.RATIO, formula_id)


def roa(c: Calc, formula_id: str) -> Outcome:
    """Return on assets: ``net income / average total assets``."""
    base = _average(c, "assets", "assets_end", "assets_begin")
    income = c.v("net_income")
    result = c.step("ROA", f"net_income / assets = {fmt(income)} / {fmt(base)}", income / base)
    _percent(c, "ROA", result)
    return Outcome(result, Unit.RATIO, formula_id)


def roic(c: Calc, formula_id: str) -> Outcome:
    """Return on invested capital: ``NOPAT / average invested capital``."""
    if c.has("nopat") == c.has("operating_income"):
        raise CalcError("supply exactly one of nopat, or operating_income with tax_rate")
    if c.has("nopat"):
        nopat = c.v("nopat")
    else:
        rate = c.v("tax_rate")
        if not 0 <= rate < _ONE:
            raise CalcError(f"tax_rate must be a fraction in [0, 1); got {fmt(rate)}")
        income = c.v("operating_income")
        nopat = c.step(
            "NOPAT",
            f"operating_income x (1 - tax_rate) = {fmt(income)} x {fmt(_ONE - rate)}",
            income * (_ONE - rate),
        )
    capital = _average(c, "invested capital", "invested_capital_end", "invested_capital_begin")
    result = c.step(
        "ROIC", f"NOPAT / invested capital = {fmt(nopat)} / {fmt(capital)}", nopat / capital
    )
    _percent(c, "ROIC", result)
    c.warn("invested capital is defined differently by different sources; the caller supplied it")
    return Outcome(result, Unit.RATIO, formula_id)


def free_cash_flow(c: Calc, formula_id: str) -> Outcome:
    """Free cash flow: ``operating cash flow - capital expenditures``."""
    spend = c.non_negative(
        "capital_expenditures",
        "supply capex as a positive amount of spending; a cash-flow statement shows it negative, "
        "and subtracting a negative would add it back",
    )
    operating = c.v("operating_cash_flow")
    result = c.step(
        "free cash flow",
        f"operating_cash_flow - capital_expenditures = {fmt(operating)} - {fmt(spend)}",
        operating - spend,
    )
    if result < 0:
        c.warn("free cash flow is negative: capital expenditures exceed operating cash flow")
    return Outcome(result, Unit.CURRENCY, formula_id)


def debt_to_equity(c: Calc, formula_id: str) -> Outcome:
    """Leverage: ``total debt / total shareholders' equity``."""
    debt = c.non_negative("total_debt", "debt is a positive liability")
    equity = c.positive("total_equity", "negative or zero equity makes debt/equity meaningless")
    result = c.step("debt / equity", f"{fmt(debt)} / {fmt(equity)}", debt / equity)
    return Outcome(result, Unit.RATIO, formula_id)


def net_debt_to_ebitda(c: Calc, formula_id: str) -> Outcome:
    """Leverage: ``(total debt - cash) / EBITDA``."""
    debt = c.non_negative("total_debt", "debt is a positive liability")
    cash = c.non_negative("cash", "cash is a positive asset")
    earnings = c.positive("ebitda", "net debt / EBITDA is meaningless on zero or negative EBITDA")
    net = c.step("net debt", f"total_debt - cash = {fmt(debt)} - {fmt(cash)}", debt - cash)
    if net < 0:
        c.warn("cash exceeds debt (a net cash position); the ratio is negative")
    result = c.step("net debt / EBITDA", f"{fmt(net)} / {fmt(earnings)}", net / earnings)
    return Outcome(result, Unit.RATIO, formula_id)


def coverage(c: Calc, formula_id: str) -> Outcome:
    """Interest coverage: ``EBIT / interest expense``."""
    interest = c.v("interest_expense")
    if interest == 0:
        raise CalcError("no interest expense: interest coverage is undefined, not infinite")
    if interest < 0:
        raise CalcError(
            f"interest_expense must be a positive amount of expense; got {fmt(interest)}"
        )
    earnings = c.v("ebit")
    if earnings < 0:
        c.warn("EBIT is negative: earnings do not cover interest")
    result = c.step(
        "coverage",
        f"ebit / interest_expense = {fmt(earnings)} / {fmt(interest)}",
        earnings / interest,
    )
    return Outcome(result, Unit.RATIO, formula_id)


def pe_ratio(c: Calc, formula_id: str) -> Outcome:
    """Price-to-earnings: ``price / EPS`` (trailing-twelve-month or forward)."""
    price = c.positive("price", "a price is positive")
    eps = c.positive("eps", "P/E is not meaningful on zero or negative earnings")
    if formula_id == "pe_forward":
        c.warn("forward P/E uses an analyst estimate of EPS, not a reported figure")
    result = c.step("P/E", f"price / eps = {fmt(price)} / {fmt(eps)}", price / eps)
    return Outcome(result, Unit.RATIO, formula_id)


def ev_ebitda(c: Calc, formula_id: str) -> Outcome:
    """Enterprise value over EBITDA, with EV built from its parts."""
    cap = c.positive("market_cap", "market capitalisation is positive")
    debt = c.non_negative("total_debt", "debt is a positive liability")
    cash = c.non_negative("cash", "cash is a positive asset")
    earnings = c.positive("ebitda", "EV/EBITDA is meaningless on zero or negative EBITDA")
    preferred = (
        c.non_negative("preferred_equity", "preferred equity is positive")
        if c.has("preferred_equity")
        else Decimal(0)
    )
    minority = (
        c.non_negative("noncontrolling_interest", "minority interest is positive")
        if c.has("noncontrolling_interest")
        else Decimal(0)
    )
    omitted = [n for n in ("preferred_equity", "noncontrolling_interest") if not c.has(n)]
    if omitted:
        c.warn(f"enterprise value excludes {' and '.join(omitted)} (not supplied)")
    ev = c.step(
        "enterprise value",
        f"market_cap + debt + preferred + minority - cash = {fmt(cap)} + {fmt(debt)} + "
        f"{fmt(preferred)} + {fmt(minority)} - {fmt(cash)}",
        cap + debt + preferred + minority - cash,
    )
    if ev <= 0:
        raise CalcError(
            f"enterprise value is not positive ({fmt(ev)}); EV/EBITDA is not meaningful"
        )
    result = c.step("EV / EBITDA", f"{fmt(ev)} / {fmt(earnings)}", ev / earnings)
    return Outcome(result, Unit.RATIO, formula_id)


def efficiency_ratio(c: Calc, formula_id: str) -> Outcome:
    """Bank efficiency ratio: noninterest expense over net revenue (NII + noninterest income)."""
    expense = c.non_negative("noninterest_expense", "expense is a positive amount")
    revenue = c.step(
        "net revenue",
        f"net_interest_income + noninterest_income = {fmt(c.v('net_interest_income'))} + "
        f"{fmt(c.v('noninterest_income'))}",
        c.v("net_interest_income") + c.v("noninterest_income"),
    )
    if revenue <= 0:
        raise CalcError(
            f"net revenue is not positive ({fmt(revenue)}); the ratio is not meaningful"
        )
    result = c.step("efficiency ratio", f"{fmt(expense)} / {fmt(revenue)}", expense / revenue)
    _percent(c, "efficiency ratio", result)
    c.warn("lower is better; the definition is for banks and is not comparable with other sectors")
    return Outcome(result, Unit.RATIO, formula_id)


def basis_point_delta(c: Calc, formula_id: str) -> Outcome:
    """Change between two rates in basis points: ``(to - from) x 10,000``."""
    start, end = c.v("from_value"), c.v("to_value")
    result = c.step(
        "change in basis points", f"({fmt(end)} - {fmt(start)}) x 10000", (end - start) * _BPS
    )
    return Outcome(result, Unit.BASIS_POINTS, formula_id)


def ratio(c: Calc, formula_id: str) -> Outcome:
    """A quotient of two same-unit quantities (a segment margin, a share of total)."""
    denominator = c.positive("denominator", "a ratio to zero or a negative base is not meaningful")
    numerator = c.v("numerator")
    result = c.step("ratio", f"{fmt(numerator)} / {fmt(denominator)}", numerator / denominator)
    _percent(c, "ratio", result)
    return Outcome(result, Unit.RATIO, formula_id)
