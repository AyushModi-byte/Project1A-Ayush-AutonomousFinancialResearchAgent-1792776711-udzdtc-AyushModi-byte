"""Derived metrics through the calculation engine (T09; P14 dependency).

Growth rates and segment margins are *arithmetic on reported figures*, and PRD section 42 gives
arithmetic to one place: the deterministic calculation engine (P14), whose results carry their
formula, inputs and units. Until it exists, ``peer_comparison`` does not compute them itself - a
second implementation of "growth" in a second tool is how two reports come to disagree about one
number - and reports each as an explicit skipped metric naming the dependency (TD-069).

This module is the whole contract with the engine, so wiring P14 in is: pass an object with
:meth:`CalculationEngine.compute`. Two operations are used:

* ``growth`` - inputs ``current`` and ``prior``; returns ``current / prior - 1`` as a fraction.
* ``ratio`` - inputs ``numerator`` and ``denominator``; returns ``numerator / denominator``.

An engine that cannot compute (zero denominator, missing input) returns ``None``; the cell then says
so rather than showing 0.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Protocol

from ara.models.enums import Unit
from tools.peer_config import DerivedMetric
from tools.peer_models import MatrixCell

__all__ = ["CalculationEngine", "derive_cell"]

ENGINE_NAME = "calculation_engine"


class CalculationEngine(Protocol):
    """What ``peer_comparison`` needs from the calculation engine."""

    async def compute(self, operation: str, inputs: Mapping[str, Decimal]) -> Decimal | None:
        """Return the result, or ``None`` when it is undefined for these inputs."""
        ...


def _operands(
    spec: DerivedMetric, current: Mapping[str, MatrixCell], prior: Mapping[str, MatrixCell]
) -> dict[str, MatrixCell | None]:
    if spec.operation == "growth":
        return {"current": current.get(spec.inputs[0]), "prior": prior.get(spec.inputs[0])}
    return {
        "numerator": current.get(spec.inputs[0]),
        "denominator": current.get(spec.inputs[1]),
    }


async def derive_cell(
    engine: CalculationEngine,
    metric: str,
    spec: DerivedMetric,
    ticker: str,
    current: Mapping[str, MatrixCell],
    prior: Mapping[str, MatrixCell],
) -> MatrixCell:
    """Compute one derived cell from the company's base cells, or say why it cannot be.

    Args:
        engine: The calculation engine.
        metric: The derived metric's name, e.g. ``RevenueGrowthYoY``.
        spec: Its definition from ``config/peer_selection.yaml``.
        ticker: The company.
        current: The company's cells for the compared period, by base metric.
        prior: The company's cells for the period before it, by base metric.
    """
    operands = _operands(spec, current, prior)
    inputs = {k: c.value for k, c in operands.items() if c is not None and c.value is not None}
    anchor = next((c for c in operands.values() if c is not None and c.value is not None), None)
    missing = [k for k in operands if k not in inputs]
    if missing or anchor is None:
        return MatrixCell(
            ticker=ticker, reason=f"cannot derive {metric}: no value for {', '.join(missing)}"
        )
    result = await engine.compute(spec.operation, inputs)
    if result is None:
        return MatrixCell(
            ticker=ticker,
            reason=f"the calculation engine could not compute {metric} (undefined for these "
            "inputs)",
        )
    weakest = max(c.tier or 5 for c in operands.values() if c is not None)
    formula = (
        f"derived: growth({spec.inputs[0]}, {anchor.fiscal_label} vs the period before)"
        if spec.operation == "growth"
        else f"derived: {spec.inputs[0]} / {spec.inputs[1]}"
    )
    return MatrixCell(
        ticker=ticker,
        value=result,
        unit=Unit.RATIO,
        period_end=anchor.period_end,
        fiscal_label=anchor.fiscal_label,
        provider=ENGINE_NAME,
        source_field=formula,
        tier=weakest,
        derived=True,
        gaap=False,
        accession=anchor.accession,
        url=anchor.url,
        retrieved_at=anchor.retrieved_at,
        comparability=anchor.comparability,
        reason=anchor.reason if anchor.comparability != "company" else None,
    )
