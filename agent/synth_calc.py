"""The calculation hook of synthesis, backed by tool T12 (P30; PRD §42).

``synthesis`` may not import ``tools``, so :class:`~synthesis.derived.CalculationProvider` is a
protocol and this adapter, which lives where both layers are visible, runs the real
``calculation_engine``. Nothing is computed here: each operand is an evidence record's own quantity
with its evidence id, period and tier, and the engine does the arithmetic and returns the
:class:`~ara.models.synthesis.CalcRecord` with its formula, inputs and steps. A refusal by the
engine (a zero revenue, mismatched periods) is a :class:`~ara.errors.CalcError` the caller records.
"""

from __future__ import annotations

from collections.abc import Mapping

from ara.models.enums import CalcType
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from tools.calc_models import CalcInput, CalcParams, CalculationArgs, CalculationData
from tools.calculation_engine import CalculationEngineTool

__all__ = ["ToolCalculationProvider"]


class ToolCalculationProvider:
    """Run growth and margin calculations on evidence through ``calculation_engine``."""

    def __init__(self, tool: CalculationEngineTool) -> None:
        self._tool = tool

    async def calculate(
        self,
        calc_type: CalcType,
        operands: Mapping[str, Evidence],
        *,
        kind: str | None,
        entity_id: str,
    ) -> CalcRecord:
        """Return the engine's record for ``calc_type`` over the named operands.

        Raises:
            ara.errors.CalcError: The engine refused the operands.
        """
        inputs: dict[str, CalcInput] = {}
        for name, item in operands.items():
            if item.quantity is None:
                continue
            q = item.quantity
            inputs[name] = CalcInput(
                value=q.value,
                unit=q.unit,
                scale=q.scale,
                currency=q.currency,
                as_reported=q.as_reported,
                evidence_id=item.evidence_id,
                period=item.period,
                tier=item.source.tier,
            )
        args = CalculationArgs(
            calculation_type=calc_type,
            inputs=inputs,
            params=CalcParams(kind=kind),
            entity_id=entity_id,
        )
        result = await self._tool.run(args)
        return CalculationData.model_validate(result.data).record
