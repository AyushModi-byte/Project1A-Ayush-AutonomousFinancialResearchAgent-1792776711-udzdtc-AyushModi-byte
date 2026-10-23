"""Building the verification pipeline for a run (P31): the composition of the verification layer.

``verification`` imports only ``ara``, so everything it needs from ``tools`` is adapted here:

* :class:`ToolRecomputer` reruns a stored calculation through the real ``calculation_engine``,
  from the *current* evidence. The record does not keep every parameter the engine was run with, so
  only the calculations whose variant can be read back from the record are rerun (growth, margins,
  returns, leverage, coverage); the rest return ``None`` and are disclosed as not rerun (TD-174).
* :class:`RouterEntailer` is the fact checker's model-backed entailer behind the pipeline's port.
* :func:`table_registry` answers "is this ticker a registrant" from the SEC table.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from agent.entity_resolver import TickerTable
from agent.synth_calc import ToolCalculationProvider
from ara.errors import CalcError
from ara.models.enums import CalcType
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from ara.origins import load_origin_map
from tools.calc_models import CalcParams
from tools.calc_registry import load_formula_docs, resolve_formula
from tools.calculation_engine import CalculationEngineTool
from tools.fc_entail import LlmEntailer
from verification.config import load_verification_config
from verification.pipeline import VerificationPipeline
from verification.ports import Entailer, Stance

__all__ = ["RouterEntailer", "ToolRecomputer", "build_verifier", "table_registry"]

#: Calculations whose variant (``kind``) can be read back from the record's own formula text.
REPRODUCIBLE: Final[frozenset[CalcType]] = frozenset(
    {
        CalcType.GROWTH_YOY,
        CalcType.GROWTH_QOQ,
        CalcType.MARGIN,
        CalcType.ROE,
        CalcType.ROA,
        CalcType.EBITDA,
        CalcType.EBITDA_MARGIN,
        CalcType.FREE_CASH_FLOW,
        CalcType.LEVERAGE,
        CalcType.COVERAGE,
        CalcType.EFFICIENCY_RATIO,
        CalcType.BASIS_POINT_DELTA,
        CalcType.RATIO,
    }
)
_KINDS: Final[tuple[str | None, ...]] = (
    None,
    "gross",
    "operating",
    "net",
    "debt_to_equity",
    "net_debt_to_ebitda",
)


class ToolRecomputer:
    """Rerun stored calculations through the calculation engine."""

    def __init__(self, tool: CalculationEngineTool) -> None:
        self._provider = ToolCalculationProvider(tool)
        self._docs = load_formula_docs()

    def _kind_of(self, record: CalcRecord) -> tuple[bool, str | None]:
        """Return (found, kind): the variant whose formula text is the record's."""
        for kind in _KINDS:
            try:
                spec = resolve_formula(record.calc_type, CalcParams(kind=kind))
            except CalcError:
                continue
            if self._docs[spec.formula_id].formula == record.formula:
                return True, kind
        return False, None

    async def recompute(
        self, record: CalcRecord, operands: Mapping[str, Evidence]
    ) -> CalcRecord | None:
        """Return the engine's rerun of ``record`` from ``operands``, or ``None`` if not possible.

        Raises:
            ara.errors.CalcError: The engine refused the current operands.
        """
        if record.calc_type not in REPRODUCIBLE or set(operands) != set(record.input_evidence):
            return None
        found, kind = self._kind_of(record)
        if not found:
            return None
        return await self._provider.calculate(
            record.calc_type, operands, kind=kind, entity_id=record.entity_id or ""
        )


class RouterEntailer:
    """The fact checker's quote-verified entailer, behind the verification port.

    A verification pass re-checks every claim, including the ones no correction touched, so the same
    (claim, passage) question would be put to the model once per pass (Challenge 3 ran 3).
    The answer to a question already asked in this run is kept and reused (P51); a failed call is
    never kept, so an outage does not become a remembered answer.
    """

    def __init__(self, router: object, *, inner: Any = None) -> None:
        self._inner: Any = inner or LlmEntailer(router)
        self._answers: dict[tuple[str, str], Stance] = {}
        self.asked = 0
        self.reused = 0

    async def judge(self, claim: str, passage: str) -> Stance:
        """Ask the model, or return its earlier answer to the same claim and passage.

        The pipeline verifies the quote in the answer before trusting it, on every use.
        """
        key = (claim, passage)
        known = self._answers.get(key)
        if known is not None:
            self.reused += 1
            return known
        answer = await self._inner.judge(claim, passage)
        stance = Stance(stance=answer.stance, quote=answer.quote)
        self._answers[key] = stance
        self.asked += 1
        return stance


def table_registry(table: TickerTable) -> Callable[[str], bool]:
    """Return a predicate: is the ticker a registrant in the SEC company table?"""
    return lambda ticker: table.by_ticker(ticker) is not None


def build_verifier(
    config_dir: Path,
    *,
    calculator: CalculationEngineTool,
    router: object | None,
    table: TickerTable | None,
    entailer: Entailer | None = None,
) -> VerificationPipeline:
    """Assemble the verification pipeline.

    Args:
        config_dir: Holds ``verification.yaml`` and ``source_origins.yaml``.
        calculator: The calculation engine, for rerunning stored calculations.
        router: A model router for qualitative entailment; ``None`` leaves the model path off.
        table: The SEC ticker table, for entities the run never saw.
        entailer: Overrides the router-backed entailer (tests).
    """
    return VerificationPipeline(
        load_verification_config(config_dir),
        load_origin_map(config_dir / "source_origins.yaml"),
        recomputer=ToolRecomputer(calculator),
        entailer=entailer or (None if router is None else RouterEntailer(router)),
        registry=None if table is None else table_registry(table),
    )
