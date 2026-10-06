"""Builders for calculation-engine tests (P14): real models from literals.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only there.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from ara.ids import IdFactory
from ara.models.enums import CalcType, FiscalConvention, Scale, Unit
from ara.models.primitives import Period
from ara.models.synthesis import CalcRecord
from tools.calc_models import CalcInput, CalcParams, CalculationArgs, CalculationData
from tools.calculation_engine import calculate


def money(
    value: str | int | Decimal,
    *,
    scale: Scale = Scale.UNITS,
    ev: str = "E1",
    period: Period | None = None,
    currency: str = "USD",
    tier: int | None = None,
) -> CalcInput:
    return CalcInput(
        value=Decimal(value),
        unit=Unit.CURRENCY,
        scale=scale,
        currency=currency,
        evidence_id=ev,
        period=period,
        tier=tier,
    )


def per_share(value: str | int | Decimal, *, ev: str = "E1") -> CalcInput:
    return CalcInput(value=Decimal(value), unit=Unit.PER_SHARE, currency="USD", evidence_id=ev)


def frac(value: str | int | Decimal, unit: Unit = Unit.RATIO, *, ev: str = "E1") -> CalcInput:
    return CalcInput(value=Decimal(value), unit=unit, evidence_id=ev)


def span(start: date, end: date, label: str = "FY2025") -> Period:
    return Period(
        start=start, end=end, fiscal_label=label, convention=FiscalConvention.CALENDAR_JAN_DEC
    )


def prepare(calc_type: CalcType, inputs: dict[str, Any], **params: Any) -> CalculationArgs:
    built = {k: v if isinstance(v, CalcInput) else money(v) for k, v in inputs.items()}
    return CalculationArgs(
        calculation_type=calc_type, inputs=built, params=CalcParams(**params), entity_id="TEST"
    )


def run(calc_type: CalcType, inputs: dict[str, Any], **params: Any) -> CalculationData:
    """Run the engine; bare values become USD amounts with an evidence id."""
    data, _ = calculate(prepare(calc_type, inputs, **params), ids=IdFactory())
    return data


def record(calc_type: CalcType, inputs: dict[str, Any], **params: Any) -> CalcRecord:
    return run(calc_type, inputs, **params).record


def value(calc_type: CalcType, inputs: dict[str, Any], **params: Any) -> Decimal:
    return record(calc_type, inputs, **params).result.value
