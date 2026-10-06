"""Discounted cash flow under explicit, caller-stated assumptions (T12; PRD §42).

This is a **scenario calculation, not a valuation**. The engine takes the base free cash flow from
evidence and every other number - growth, WACC, terminal growth - from the caller, records each
as an
assumption on the :class:`~ara.models.synthesis.CalcRecord`, and never estimates one. The report
writer labels the result INTERPRETATION (CLAUDE.md section 0.7); nothing here says what a company is
"worth".

Method (end-of-year discounting, Gordon-growth terminal value)::

    FCF_t   = FCF_(t-1) x (1 + g_t)                 t = 1..N, FCF_0 = base free cash flow
    PV_t    = FCF_t / (1 + WACC) ** t
    TV      = FCF_N x (1 + g_T) / (WACC - g_T)      requires g_T < WACC
    PV_TV   = TV / (1 + WACC) ** N
    EV      = sum(PV_t) + PV_TV

The sensitivity grid recomputes EV across WACC and terminal growth. A cell where terminal growth is
not below WACC has no finite value and is returned as ``None``.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from ara.errors import CalcError
from ara.models.enums import Unit
from tools.calc_models import SensitivityGrid
from tools.calc_support import Calc, Outcome, fmt, round_result

__all__ = ["dcf", "dcf_value", "sensitivity_grid"]

_ONE = Decimal(1)


def dcf_value(
    base_fcf: Decimal, growth_rates: Sequence[Decimal], wacc: Decimal, terminal_growth: Decimal
) -> tuple[Decimal, Decimal, Decimal]:
    """Return ``(enterprise value, PV of explicit cash flows, PV of terminal value)``.

    Raises:
        CalcError: If WACC is not positive or terminal growth is not below it.
    """
    if wacc <= 0:
        raise CalcError(f"WACC must be positive; got {fmt(wacc)}")
    if terminal_growth >= wacc:
        raise CalcError(
            f"terminal growth ({fmt(terminal_growth)}) must be below WACC ({fmt(wacc)}); at or "
            "above it the Gordon-growth terminal value is infinite or negative"
        )
    discount = _ONE + wacc
    cash, pv_explicit = base_fcf, Decimal(0)
    for year, rate in enumerate(growth_rates, start=1):
        cash = cash * (_ONE + rate)
        pv_explicit += cash / discount**year
    terminal = cash * (_ONE + terminal_growth) / (wacc - terminal_growth)
    pv_terminal = terminal / discount ** len(growth_rates)
    return pv_explicit + pv_terminal, pv_explicit, pv_terminal


def _growth_path(c: Calc) -> tuple[Decimal, ...]:
    explicit = c.params.growth_rates
    if explicit is not None:
        return tuple(explicit)
    rate, years = c.params.growth_rate, c.params.forecast_years
    if rate is None or years is None:
        raise CalcError(
            "a DCF needs growth_rates, or both growth_rate and forecast_years; the engine does "
            "not estimate growth"
        )
    return (rate,) * years


def dcf(c: Calc, formula_id: str) -> Outcome:
    """Enterprise value from explicit free-cash-flow growth, WACC and terminal growth."""
    base = c.positive("base_fcf", "compounding growth from a zero or negative base is not a DCF")
    wacc, terminal_growth = c.params.wacc, c.params.terminal_growth
    if wacc is None or terminal_growth is None:
        raise CalcError("a DCF needs wacc and terminal_growth; the engine does not estimate them")
    path = _growth_path(c)
    c.assume(f"WACC {fmt(wacc * 100)}% (caller-supplied; not estimated by ARA-1)")
    c.assume(f"terminal growth {fmt(terminal_growth * 100)}% (caller-supplied)")
    c.assume(
        f"explicit growth over {len(path)} years: "
        + ", ".join(f"{fmt(g * 100)}%" for g in path)
        + " (caller-supplied)"
    )
    c.assume("end-of-year discounting; Gordon-growth terminal value")
    c.assume("scenario illustration under these assumptions - not a valuation or a recommendation")
    value, pv_explicit, pv_terminal = dcf_value(base, path, wacc, terminal_growth)
    c.step(
        "PV of explicit cash flows",
        f"sum(FCF_t / (1 + {fmt(wacc)}) ** t), t=1..{len(path)}",
        pv_explicit,
    )
    c.step(
        "PV of terminal value",
        f"FCF_N x (1 + g_T) / (WACC - g_T) / (1 + WACC) ** {len(path)}",
        pv_terminal,
    )
    c.step("enterprise value", f"{fmt(pv_explicit)} + {fmt(pv_terminal)}", value)
    c.step("terminal value share of EV", f"{fmt(pv_terminal)} / {fmt(value)}", pv_terminal / value)
    if pv_terminal / value > Decimal("0.75"):
        c.warn("more than 75% of the value is the terminal value, which rests on one assumption")
    if c.has("net_debt"):
        equity = c.step(
            "equity value",
            f"EV - net_debt = {fmt(value)} - {fmt(c.v('net_debt'))}",
            value - c.v("net_debt"),
        )
        if c.has("shares"):
            shares = c.positive("shares", "a share count is positive")
            c.step("equity value per share", f"{fmt(equity)} / {fmt(shares)}", equity / shares)
    return Outcome(value, Unit.CURRENCY, formula_id)


def sensitivity_grid(c: Calc, scale_divisor: Decimal) -> SensitivityGrid:
    """Build the WACC x terminal-growth grid around the base case.

    Args:
        c: The bound calculation (supplies base FCF, growth path and the base assumptions).
        scale_divisor: Divides each value into the record result's scale.
    """
    base = c.v("base_fcf")
    wacc, terminal = c.params.wacc, c.params.terminal_growth
    if wacc is None or terminal is None:
        raise CalcError("a sensitivity grid needs wacc and terminal_growth")
    path = _growth_path(c)
    half = c.params.grid_size // 2
    waccs = tuple(wacc + c.params.wacc_step * k for k in range(-half, half + 1))
    growths = tuple(terminal + c.params.growth_step * k for k in range(-half, half + 1))
    rows: list[tuple[Decimal | None, ...]] = []
    for g in growths:
        row: list[Decimal | None] = []
        for w in waccs:
            if w <= 0 or g >= w:
                row.append(None)
            else:
                row.append(round_result(dcf_value(base, path, w, g)[0] / scale_divisor))
        rows.append(tuple(row))
    return SensitivityGrid(
        waccs=waccs,
        terminal_growths=growths,
        values=tuple(rows),
        note=(
            f"{c.params.grid_size}x{c.params.grid_size} grid, WACC step {fmt(c.params.wacc_step)}, "
            f"terminal-growth step {fmt(c.params.growth_step)} (presentation choices, not "
            "estimates); the centre cell is the base case; null = terminal growth not below WACC"
        ),
    )
