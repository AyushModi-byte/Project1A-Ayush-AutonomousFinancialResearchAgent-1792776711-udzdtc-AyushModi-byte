"""Tool T12 ``calculation_engine``: deterministic finance arithmetic with an audit trail.

The model never does arithmetic (PRD §42). It asks this tool, naming a calculation and supplying
operands that each carry an evidence id, and gets back a :class:`~ara.models.synthesis.CalcRecord`:
the result, the formula text, every operand with its evidence, the intermediate steps, any warnings
and - for a DCF - the stated assumptions. The record is what a report cites as ``[C3]`` and what the
verifier re-computes.

Everything is ``decimal.Decimal`` in a trapped 34-digit context, so a bad operation raises
:class:`~ara.errors.CalcError` instead of yielding NaN or infinity. The tool is local, spends no
quota and is not cached (``config/ttl.yaml``: recomputing is cheaper than a stale result).

:class:`DecimalCalculator` is the thin adapter ``peer_comparison`` uses for derived metrics, where
operands are already-normalised numbers and the evidence trail lives on the matrix cell.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import ClassVar, Literal

from ara.clock import Clock, SystemClock
from ara.errors import CalcError
from ara.ids import IdFactory
from ara.models.enums import CalcType, DocType, Scale, ToolStatus, Unit
from ara.models.evidence import ToolResult
from ara.models.primitives import Period, Provenance, Quantity
from ara.models.synthesis import CalcRecord
from tools.base import BaseTool
from tools.calc_dcf import sensitivity_grid
from tools.calc_models import CalcInput, CalcParams, CalculationArgs, CalculationData
from tools.calc_registry import (
    ENGINE_VERSION,
    FORMULAS,
    FormulaSpec,
    load_formula_docs,
    resolve_formula,
)
from tools.calc_support import (
    SCALE_FACTOR,
    Calc,
    Outcome,
    bind,
    decimal_context,
    round_result,
)

__all__ = ["CalculationEngineTool", "DecimalCalculator", "calculate"]

TOOL_NAME = "calculation_engine"
_SCALED_UNITS = frozenset({Unit.CURRENCY})
_PER_SHARE_UNITS = frozenset({Unit.PER_SHARE})


def _result_quantity(outcome: Outcome, bound_currency: str | None, scale: Scale) -> Quantity:
    """Express the outcome in the units (and scale) the inputs used."""
    value = outcome.value
    if outcome.unit in _SCALED_UNITS:
        factor = SCALE_FACTOR[scale]
        return Quantity(
            value=round_result(value / factor),
            unit=outcome.unit,
            scale=scale,
            currency=bound_currency,
        )
    currency = bound_currency if outcome.unit in _PER_SHARE_UNITS else None
    return Quantity(value=round_result(value), unit=outcome.unit, currency=currency)


def _period_of(inputs: Mapping[str, CalcInput]) -> Period | None:
    periods = [i.period for i in inputs.values() if i.period is not None]
    return max(periods, key=lambda p: p.end) if periods else None


def calculate(args: CalculationArgs, *, ids: IdFactory) -> tuple[CalculationData, FormulaSpec]:
    """Run one calculation and return its record.

    Raises:
        ara.errors.CalcError: The inputs cannot support the calculation (unit, period, guard).
    """
    spec = resolve_formula(args.calculation_type, args.params)
    docs = load_formula_docs()
    try:
        with decimal_context():
            bound = bind(
                spec.inputs,
                args.inputs,
                match=spec.match,
                alignment=spec.alignment,
                min_dynamic=spec.min_entries,
            )
            calc = Calc(bound.values, args.params, bound.unit or Unit.RATIO)
            calc.steps.extend(bound.steps)
            calc.warnings.extend(bound.warnings)
            outcome = spec.fn(calc, spec.formula_id)
            result = _result_quantity(outcome, bound.currency, bound.result_scale)
            grid = (
                sensitivity_grid(calc, SCALE_FACTOR[bound.result_scale])
                if spec.calc_type is CalcType.DCF and args.params.sensitivity
                else None
            )
    except ArithmeticError as exc:
        raise CalcError(
            f"arithmetic failed ({type(exc).__name__}); the inputs are outside the range the "
            "engine can compute exactly",
            context={"formula": spec.formula_id},
        ) from exc
    record = CalcRecord(
        calc_id=ids.next_calc_id(),
        calc_type=args.calculation_type,
        inputs={name: item.to_quantity() for name, item in args.inputs.items()},
        input_evidence_ids=tuple(dict.fromkeys(i.evidence_id for i in args.inputs.values())),
        input_evidence={name: item.evidence_id for name, item in args.inputs.items()},
        formula=docs[spec.formula_id].formula,
        steps=tuple(calc.steps),
        result=result,
        warnings=tuple(calc.warnings),
        assumptions=tuple(calc.assumptions),
        version=ENGINE_VERSION,
        entity_id=args.entity_id,
        period=_period_of(args.inputs),
    )
    tag: Literal["CALCULATION", "INTERPRETATION"] = (
        "INTERPRETATION" if spec.calc_type is CalcType.DCF else "CALCULATION"
    )
    return CalculationData(record=record, sensitivity=grid, statement_tag=tag), spec


class CalculationEngineTool(BaseTool):
    """T12: growth, margins, returns, leverage, valuation multiples, DCF, statistics, ranking."""

    name = TOOL_NAME
    description = (
        "Deterministic finance arithmetic. NEVER compute a number yourself - call this. Give a "
        "calculation_type and named inputs, each with its value, unit, scale, currency and the "
        "evidence_id it came from. Returns result, formula, per-input evidence, steps and "
        "warnings. Types: growth_yoy/growth_qoq (current, prior), cagr (begin, end; params.years), "
        "margin (params.kind gross|operating|net; gross_profit|operating_income|net_income, "
        "revenue), ebitda, ebitda_margin, roe/roa (net_income, equity_end|assets_end, optional "
        "*_begin for an average), roic, free_cash_flow (operating_cash_flow, capital_expenditures "
        "as a positive amount), leverage (params.kind debt_to_equity|net_debt_to_ebitda), "
        "coverage (ebit, interest_expense), pe_ratio (price, eps; params.basis ttm|forward), "
        "ev_ebitda, efficiency_ratio (banks), basis_point_delta, ratio, summary_statistics "
        "(params.statistic), peer_ranking (params.target), dcf (base_fcf from evidence; "
        "params.wacc, terminal_growth, growth_rate+forecast_years are YOUR stated assumptions - "
        "a scenario to be labelled INTERPRETATION, never a valuation). Fails with an explicit "
        "error on zero/negative bases, unit or period mismatch; it never returns NaN."
    )
    input_model = CalculationArgs
    output_model = CalculationData
    provider = None
    cache_class = None
    timeout_s = 10.0
    cost_requests = 0

    def __init__(self, *, clock: Clock | None = None, ids: IdFactory | None = None) -> None:
        self._clock = clock or SystemClock()
        self._ids = ids or IdFactory()

    async def run(self, args: CalculationArgs) -> ToolResult:  # type: ignore[override]
        """Compute, and return the record with a calculation provenance entry.

        Raises:
            ara.errors.CalcError: The inputs cannot support the calculation.
        """
        data, _ = calculate(args, ids=self._ids)
        tiers = [i.tier for i in args.inputs.values() if i.tier is not None]
        period = data.record.period
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=(
                Provenance(
                    tool=TOOL_NAME,
                    doc_type=DocType.CALCULATION,
                    tier=max(tiers) if tiers else 1,
                    retrieved_at=self._clock.now(),
                    as_of=period.end if period else None,
                    snippet=data.record.formula[:500],
                ),
            ),
        )


class DecimalCalculator:
    """The ``compute(operation, inputs)`` contract ``peer_comparison`` expects (TD-069).

    Runs the *same* formulas as the tool - there is one definition of "growth" - on operands that
    are already normalised numbers; the matrix cell carries the evidence. Returns ``None`` where
    the tool would raise :class:`~ara.errors.CalcError`, so a cell can say "undefined".
    """

    _FORMULA: ClassVar[dict[str, str]] = {"growth": "growth_yoy", "ratio": "ratio"}

    async def compute(self, operation: str, inputs: Mapping[str, Decimal]) -> Decimal | None:
        """Return the result of ``operation`` over ``inputs``, or ``None`` if undefined."""
        formula_id = self._FORMULA.get(operation)
        if formula_id is None:
            raise CalcError(
                f"operation {operation!r} is not supported; use one of {sorted(self._FORMULA)}"
            )
        spec = FORMULAS[formula_id]
        try:
            with decimal_context():
                outcome = spec.fn(Calc(inputs, CalcParams()), formula_id)
        except (CalcError, ArithmeticError):
            return None
        return round_result(outcome.value)
