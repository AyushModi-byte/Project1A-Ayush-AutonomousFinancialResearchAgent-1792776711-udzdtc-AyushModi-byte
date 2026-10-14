"""Confidence in a figure, and how it carries through a calculation (P29; Blueprint §8 step 5).

``confidence = tier x extraction x corroboration - penalties``, clamped to ``[0, max]``:

* **tier** - the weight of the source tier in ``config/source_tiers.yaml`` (corrected order, E2);
* **extraction** - the extractor's own confidence in having read the figure correctly;
* **corroboration** - ``1 + bonus x (independent origins - 1)``: a second *independent* origin that
  agrees raises it, a mirror of the same origin does not (``config/source_origins.yaml``);
* **penalties** - a fallback source served the figure, the record was fetched long before the run,
  or only one origin supports it. A figure held by one origin is also capped (PRD §39).

The coefficients are policy defaults in ``config/resolution.yaml`` (TD-165), not measurements. What
*is* guaranteed, and tested as properties, is the direction: a better tier, higher extraction
confidence or more independent corroboration never lowers the score, and a penalty never raises it.

For a calculation the result is no more certain than its weakest input (:func:`combine`): the
combination is the minimum, because an average would let a strong input hide a weak one. An input
with no score makes the result 0.0 - a calculation on unscored evidence cannot be trusted.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from pydantic import Field

from ara.models.base import AraModel
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from ara.origins import OriginMap
from synthesis.normalize.tiers import TierTable
from synthesis.resolution_config import ConfidenceConfig

__all__ = ["ConfidenceBreakdown", "ConfidenceModel", "combine"]


class ConfidenceBreakdown(AraModel):
    """A confidence and every factor that produced it, for the audit trail."""

    value: float = Field(ge=0.0, le=1.0)
    tier_weight: float
    extraction: float
    corroboration: float
    """The multiplier from independent corroboration (1.0 when there is none)."""
    penalties: dict[str, float] = Field(default_factory=dict)
    cap: float | None = None
    """The ceiling that applied, if the uncapped score exceeded it."""

    def describe(self) -> str:
        """Return the calculation in words, e.g. for a resolution rationale."""
        parts = [
            f"tier weight {self.tier_weight:.2f} x extraction {self.extraction:.2f} "
            f"x corroboration {self.corroboration:.2f}"
        ]
        if self.penalties:
            parts.append("minus " + ", ".join(f"{k} {v:.2f}" for k, v in self.penalties.items()))
        if self.cap is not None:
            parts.append(f"capped at {self.cap:.2f}")
        return " ".join(parts) + f" = {self.value:.2f}"


def combine(confidences: Sequence[float]) -> float:
    """Return the confidence of a result built from inputs of these confidences: the weakest one.

    Raises:
        ValueError: ``confidences`` is empty (a result with no inputs has nothing to rest on).
    """
    if not confidences:
        raise ValueError("a calculation needs at least one scored input")
    return min(confidences)


class ConfidenceModel:
    """Score evidence and calculations.

    Args:
        config: The ``confidence`` section of ``config/resolution.yaml``.
        tiers: The tier table (weights).
        origins: Independence groups, to tell a primary origin from a relay.
    """

    def __init__(self, config: ConfidenceConfig, tiers: TierTable, origins: OriginMap) -> None:
        self._cfg = config
        self._tiers = tiers
        self._origins = origins

    def score(
        self, item: Evidence, *, independent_origins: int, now: datetime
    ) -> ConfidenceBreakdown:
        """Return the confidence in ``item`` given how many independent origins support its value.

        Args:
            item: The record.
            independent_origins: Origins (including the record's own) that hold this value, >= 1.
            now: The run time; injected so the score is reproducible.
        """
        cfg = self._cfg
        origins = max(independent_origins, 1)
        tier_weight = self._tiers.weight(item.source.tier)
        corroboration = 1.0 + cfg.corroboration_bonus * (origins - 1)
        penalties: dict[str, float] = {}
        if item.source.confidence_penalty > 0:
            penalties["fallback"] = max(item.source.confidence_penalty, cfg.penalties.fallback)
        if (now - item.source.retrieved_at).days > cfg.stale_after_days:
            penalties["stale"] = cfg.penalties.stale
        cap = cfg.max_confidence
        if origins < 2:
            penalties["single_source"] = cfg.penalties.single_source
            primary = self._origins.for_provenance(item.source).is_primary
            cap = min(cap, cfg.single_primary_cap if primary else cfg.single_other_cap)
        raw = tier_weight * item.extraction_confidence * corroboration - sum(penalties.values())
        value = min(max(raw, 0.0), cap)
        return ConfidenceBreakdown(
            value=value,
            tier_weight=tier_weight,
            extraction=item.extraction_confidence,
            corroboration=corroboration,
            penalties=penalties,
            cap=cap if raw > cap else None,
        )

    def calculation(
        self, calc: CalcRecord, scores: Mapping[str, float]
    ) -> tuple[float, tuple[str, ...]]:
        """Return a calculation confidence and the input evidence ids that had no score.

        The result is the minimum over its inputs scores (:func:`combine`); an input without a
        score makes it 0.0, because a result resting on unscored evidence cannot be trusted.
        """
        missing = tuple(i for i in calc.input_evidence_ids if i not in scores)
        if missing:
            return 0.0, missing
        return combine([scores[i] for i in calc.input_evidence_ids]), ()
