"""Argument and result models for the calculation engine (T12; PRD §42).

The engine's contract is ``calculation_type, inputs{}`` in and a
:class:`~ara.models.synthesis.CalcRecord` out. Two design points:

* **Every input names its evidence.** :class:`CalcInput` is a
  :class:`~ara.models.primitives.Quantity` plus the evidence id it came from, an optional period
  and an optional source tier. An input with no evidence id is rejected: a calculation on an
  unsourced number is a hallucination with extra steps
  (FA-5), and the record's ``input_evidence`` is what lets the verifier walk from a computed figure
  back to the filing.
* **Assumptions are not inputs.** Discount rates, growth rates and the like are
  :class:`CalcParams` - stated by the caller, recorded verbatim in the record's ``assumptions`` and
  never described as facts. The engine does not estimate them.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ara.models.base import AraModel
from ara.models.enums import CalcType
from ara.models.primitives import Period, Quantity
from ara.models.synthesis import CalcRecord

__all__ = [
    "CalcInput",
    "CalcParams",
    "CalculationArgs",
    "CalculationData",
    "SensitivityGrid",
]

MAX_INPUTS = 200


class CalcInput(Quantity):
    """One operand: a quantity, where it came from and the period it describes.

    Args:
        evidence_id: Evidence the figure was read from, e.g. ``E12``.
        period: The period the figure describes. Optional, but when two operands both carry one the
            engine checks that they line up (a quarter is not divided by a year).
        tier: Source reliability tier of the evidence, 1 (best) to 5. Optional; the result's
            provenance carries the weakest one supplied.
    """

    evidence_id: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z][A-Za-z0-9_.:-]*$")
    period: Period | None = None
    tier: int | None = Field(default=None, ge=1, le=5)

    def to_quantity(self) -> Quantity:
        """Return the bare quantity, as stored on the :class:`CalcRecord`."""
        return Quantity(
            value=self.value,
            unit=self.unit,
            scale=self.scale,
            currency=self.currency,
            as_reported=self.as_reported,
        )


class CalcParams(BaseModel):
    """Selectors and stated assumptions for a calculation. Every field is optional.

    Which ones a calculation needs is documented per formula in ``tools/formulas.yaml``; an
    unneeded one is ignored, a needed one that is missing is a :class:`~ara.errors.CalcError`.

    Args:
        kind: Variant for ``margin`` (``gross`` / ``operating`` / ``net``) and ``leverage``
            (``debt_to_equity`` / ``net_debt_to_ebitda``).
        basis: ``ttm`` or ``forward`` for ``pe_ratio``. Forward uses an estimate and says so.
        years: Elapsed years for ``cagr`` (periods between the two values, not data points).
        wacc: Discount rate as a fraction (0.09 = 9%). A DCF assumption.
        terminal_growth: Perpetual growth after the explicit period, as a fraction.
        growth_rate: One growth rate applied to every explicit year.
        growth_rates: Per-year growth rates; overrides ``growth_rate``.
        forecast_years: Number of explicit years when ``growth_rate`` is used (1-30).
        sensitivity: Also return a WACC x terminal-growth grid for a DCF.
        wacc_step: Grid spacing for WACC (a presentation choice, not an estimate).
        growth_step: Grid spacing for terminal growth.
        grid_size: Grid width and height; odd, so the base case is the centre cell.
        statistic: ``mean`` / ``median`` / ``stdev`` / ``percentile`` / ``min`` / ``max``.
        percentile: 0-100, for ``statistic='percentile'``.
        target: Label of the entry to rank, for ``peer_ranking``.
        order: ``descending`` ranks the largest first (the default); ``ascending`` the smallest.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: str | None = Field(default=None, max_length=32)
    basis: Literal["ttm", "forward"] | None = None
    years: Decimal | None = Field(default=None, gt=0, le=200)
    wacc: Decimal | None = Field(default=None, gt=0, le=1)
    terminal_growth: Decimal | None = Field(default=None, ge=-1, le=1)
    growth_rate: Decimal | None = Field(default=None, ge=-1, le=10)
    growth_rates: tuple[Decimal, ...] | None = Field(default=None, min_length=1, max_length=30)
    forecast_years: int | None = Field(default=None, ge=1, le=30)
    sensitivity: bool = False
    wacc_step: Decimal = Field(default=Decimal("0.01"), gt=0, le=Decimal("0.2"))
    growth_step: Decimal = Field(default=Decimal("0.005"), gt=0, le=Decimal("0.2"))
    grid_size: int = Field(default=5, ge=3, le=9)
    statistic: str | None = Field(default=None, max_length=16)
    percentile: Decimal | None = Field(default=None, ge=0, le=100)
    target: str | None = Field(default=None, max_length=64)
    order: Literal["descending", "ascending"] = "descending"

    @model_validator(mode="after")
    def _odd_grid(self) -> CalcParams:
        """The base case must be the centre cell of a sensitivity grid."""
        if self.grid_size % 2 == 0:
            raise ValueError("grid_size must be odd so the base case is the centre cell")
        return self


class CalculationArgs(BaseModel):
    """Arguments of the ``calculation_engine`` tool.

    Args:
        calculation_type: Which calculation to run.
        inputs: Named operands, each with its evidence id. Names are the formula's own (see
            ``tools/formulas.yaml``); for statistics and rankings they are the entries' labels.
        params: Selectors and stated assumptions.
        entity_id: Ticker or CIK the calculation is about, carried onto the record.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    calculation_type: CalcType
    inputs: dict[str, CalcInput] = Field(min_length=1, max_length=MAX_INPUTS)
    params: CalcParams = Field(default_factory=CalcParams)
    entity_id: str | None = Field(default=None, max_length=32)


class SensitivityGrid(AraModel):
    """DCF value across a WACC x terminal-growth grid (the base case is the centre cell).

    Args:
        waccs: WACC for each column, as fractions.
        terminal_growths: Terminal growth for each row, as fractions.
        values: ``values[row][column]`` in the record result's unit and scale. ``None`` where
            terminal growth is not below WACC, which has no finite value - shown as undefined, never
            as zero or infinity.
        note: How the grid is built.
    """

    waccs: tuple[Decimal, ...]
    terminal_growths: tuple[Decimal, ...]
    values: tuple[tuple[Decimal | None, ...], ...]
    note: str


class CalculationData(AraModel):
    """The tool's result payload.

    Args:
        record: The calculation and its audit trail.
        sensitivity: Present for a DCF that asked for it.
        statement_tag: Always ``CALCULATION`` (``INTERPRETATION`` for a DCF, which is a scenario
            under stated assumptions) - the tag the report writer must attach (CLAUDE.md §0.8).
    """

    record: CalcRecord
    sensitivity: SensitivityGrid | None = None
    statement_tag: Literal["CALCULATION", "INTERPRETATION"] = "CALCULATION"
