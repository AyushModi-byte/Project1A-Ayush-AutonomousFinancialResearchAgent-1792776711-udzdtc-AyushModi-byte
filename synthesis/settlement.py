"""Settlement: resolve the conflicts, triangulate, score (P29).

``Settler.settle`` is the one call the synthesizer node makes after detection. It returns, as a
single value, everything P29 produces: a :class:`~ara.models.synthesis.Resolution` per conflict, a
:class:`~ara.models.synthesis.Triangulation` per triangulated figure, and a confidence for every
evidence record and every calculation (the calculation's being its weakest input, never an
average). Nothing here fetches anything and nothing is random: the same evidence and clock give the
same settlement.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from pydantic import Field

from ara.models.base import AraModel
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord, Conflict, Resolution, Triangulation
from ara.origins import OriginMap
from synthesis.confidence import ConfidenceModel
from synthesis.conflict_compare import Comparator
from synthesis.conflict_groups import comparable_buckets, group_numeric
from synthesis.conflict_models import ComparabilityFinding
from synthesis.conflict_resolver import ConflictResolver
from synthesis.independence import independent_support
from synthesis.triangulation import Triangulator

__all__ = ["Settlement", "Settler"]


class Settlement(AraModel):
    """The outcome of one settlement pass."""

    resolutions: tuple[Resolution, ...] = ()
    triangulations: tuple[Triangulation, ...] = ()
    confidence: dict[str, float] = Field(default_factory=dict)
    """Confidence by evidence id and by calculation id."""
    notes: tuple[str, ...] = ()
    """What could not be scored or checked, in words (an unscored calculation input, ...)."""


class Settler:
    """Resolve conflicts, triangulate figures and score evidence and calculations."""

    def __init__(
        self,
        *,
        resolver: ConflictResolver,
        triangulator: Triangulator,
        confidence: ConfidenceModel,
        comparator: Comparator,
        origins: OriginMap,
    ) -> None:
        self._resolver = resolver
        self._tri = triangulator
        self._conf = confidence
        self._cmp = comparator
        self._origins = origins

    def settle(
        self,
        evidence: Sequence[Evidence],
        conflicts: Sequence[Conflict],
        calculations: Sequence[CalcRecord] = (),
        *,
        now: datetime,
    ) -> Settlement:
        """Settle ``conflicts`` over ``evidence`` as of ``now``."""
        resolutions = self._resolver.resolve_all(conflicts, evidence, now=now)
        scores = self._score_evidence(evidence, now)
        notes: list[str] = []
        confidence = dict(scores)
        for calc in sorted(calculations, key=lambda c: c.calc_id):
            value, missing = self._conf.calculation(calc, scores)
            confidence[calc.calc_id] = value
            if missing:
                notes.append(
                    f"calculation {calc.calc_id} rests on evidence with no score "
                    f"({', '.join(missing)}); its confidence is 0.0"
                )
        return Settlement(
            resolutions=resolutions,
            triangulations=self._tri.triangulate(evidence),
            confidence=confidence,
            notes=tuple(notes),
        )

    def _score_evidence(self, evidence: Sequence[Evidence], now: datetime) -> dict[str, float]:
        """Score each record; numeric records count the independent origins that agree with them."""
        support: dict[str, int] = {}
        grouped = group_numeric(list(evidence))
        sink: list[ComparabilityFinding] = []
        for key in sorted(grouped.groups):
            for bucket in comparable_buckets(key, grouped.groups[key], sink):
                for m in bucket.members:
                    support[m.evidence_id] = independent_support(
                        m, bucket.members, self._origins, self._cmp
                    )
        return {
            e.evidence_id: self._conf.score(
                e, independent_origins=support.get(e.evidence_id, 1), now=now
            ).value
            for e in sorted(evidence, key=lambda e: e.evidence_id)
        }
