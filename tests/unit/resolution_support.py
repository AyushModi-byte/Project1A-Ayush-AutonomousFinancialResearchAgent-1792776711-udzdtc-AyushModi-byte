"""Builders and the shared rig for the resolution tests (P29).

Synthetic evidence lives under ``tests/`` only (CLAUDE.md section 0.2). ``rec`` builds a record from
a named *origin* (``sec``, ``fmp``, ``yahoo`` ...) so a test states which independence group each
figure belongs to without spelling URLs. ``Rig`` wires the production classes from the shipped
configuration, so the tests exercise what a run uses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import yaml

from ara.models.enums import CalcType, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Quantity
from ara.models.synthesis import CalcRecord, Conflict, Resolution
from ara.origins import OriginMap, load_origin_map
from synthesis.confidence import ConfidenceModel
from synthesis.conflict_compare import Comparator
from synthesis.conflict_config import load_conflict_config
from synthesis.conflict_resolver import ConflictResolver
from synthesis.engine import ConflictEngine
from synthesis.normalize.tiers import load_tier_table
from synthesis.resolution_config import ResolutionConfig, load_resolution_config
from synthesis.settlement import Settler
from synthesis.triangulation import Triangulator
from tests.unit.conflict_support import RETRIEVED, make_evidence

__all__ = ["NOW", "ROOT", "WORKED", "Rig", "calc", "load_worked", "rec"]

ROOT: Final[Path] = Path(__file__).resolve().parents[2]
WORKED: Final[Path] = ROOT / "tests" / "fixtures" / "conflicts" / "worked_examples.yaml"
NOW: Final[datetime] = RETRIEVED

#: origin name -> (url template, tier, document type)
_ORIGINS: Final[dict[str, tuple[str, int, str]]] = {
    "sec": ("https://www.sec.gov/Archives/{id}", 1, "10-K"),
    "fmp": ("https://financialmodelingprep.com/api/{id}", 2, "financial_statement"),
    "fmp_web": ("https://www.financialmodelingprep.com/page/{id}", 2, "financial_statement"),
    "yahoo": ("https://query1.finance.yahoo.com/{id}", 2, "financial_statement"),
    "av": ("https://www.alphavantage.co/query/{id}", 2, "financial_statement"),
    "reuters": ("https://www.reuters.com/{id}", 4, "news_article"),
    "bloomberg": ("https://www.bloomberg.com/{id}", 4, "news_article"),
    "issuer": ("https://ir.example.test/{id}", 1, "8-K"),
}


def rec(evidence_id: str, value: str | None, origin: str = "fmp", **kw: Any) -> Evidence:
    """Build a record from a named origin; ``kw`` overrides any :func:`make_evidence` field."""
    template, tier, doc_type = _ORIGINS[origin]
    kw.setdefault("url", template.format(id=evidence_id))
    kw.setdefault("tier", tier)
    kw.setdefault("doc_type", doc_type)
    return make_evidence(evidence_id, value, **kw)


@dataclass(frozen=True)
class Rig:
    """The production synthesis classes wired from the shipped configuration."""

    config: ResolutionConfig
    origins: OriginMap
    comparator: Comparator
    confidence: ConfidenceModel
    resolver: ConflictResolver
    triangulator: Triangulator
    settler: Settler
    engine: ConflictEngine

    @classmethod
    def build(cls, config: ResolutionConfig | None = None) -> Rig:
        """Wire the classes; ``config`` overrides ``config/resolution.yaml`` when given."""
        quantitative = load_conflict_config().quantitative
        cfg = config or load_resolution_config()
        origins = load_origin_map()
        comparator = Comparator(quantitative)
        confidence = ConfidenceModel(cfg.confidence, load_tier_table(), origins)
        resolver = ConflictResolver(
            quantitative=quantitative,
            config=cfg,
            comparator=comparator,
            confidence=confidence,
            origins=origins,
        )
        triangulator = Triangulator(
            quantitative=quantitative,
            triangulation=cfg.triangulation,
            confidence=cfg.confidence,
            comparator=comparator,
            origins=origins,
        )
        return cls(
            config=cfg,
            origins=origins,
            comparator=comparator,
            confidence=confidence,
            resolver=resolver,
            triangulator=triangulator,
            settler=Settler(
                resolver=resolver,
                triangulator=triangulator,
                confidence=confidence,
                comparator=comparator,
                origins=origins,
            ),
            engine=ConflictEngine(),
        )

    def conflicts(self, *evidence: Evidence) -> tuple[Conflict, ...]:
        """Detect the conflicts in ``evidence`` (numeric path)."""
        return self.engine.detect_numeric(list(evidence)).conflicts

    def resolve(self, *evidence: Evidence) -> Resolution:
        """Detect then resolve the single conflict in ``evidence``."""
        found = self.conflicts(*evidence)
        assert len(found) == 1, f"expected one conflict, found {len(found)}"
        return self.resolver.resolve(found[0], {e.evidence_id: e for e in evidence}, now=NOW)


def load_worked() -> list[dict[str, Any]]:
    """Load the worked examples (``tests/fixtures/conflicts/worked_examples.yaml``)."""
    raw = yaml.safe_load(WORKED.read_text(encoding="utf-8"))
    cases = raw["cases"]
    if not isinstance(cases, list):
        raise TypeError("worked_examples.yaml must hold a list of cases")
    return cases


def calc(calc_id: str, evidence_ids: list[str]) -> CalcRecord:
    """Build a calculation record whose inputs came from ``evidence_ids``."""
    inputs = {
        f"x{i}": Quantity(value=Decimal(1), unit=Unit.COUNT) for i, _ in enumerate(evidence_ids)
    }
    return CalcRecord(
        calc_id=calc_id,
        calc_type=CalcType.GROWTH_YOY,
        inputs=inputs,
        input_evidence_ids=tuple(evidence_ids),
        formula="a / b - 1",
        result=Quantity(value=Decimal(1), unit=Unit.RATIO),
    )
