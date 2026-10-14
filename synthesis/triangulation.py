"""Quantitative triangulation by independence group (P29; PRD §39).

For each (entity, metric, period) that measures one thing, how many *independent origins* hold the
figure, and do they agree? Independence is the originating dataset (``config/source_origins.yaml``):
FMP and its website are one origin, FMP and Yahoo are two, so mirrors cannot corroborate each
other. Outcomes:

* **HIGH** - at least ``min_independent_origins`` (2) origins agree within the tolerance;
* **RANGE** - two or more origins and no two of them agree: the lowest and highest values are
  reported with the reason, never an average;
* **SINGLE_SOURCE** - fewer than two origins: flagged, and the confidence is capped (a primary
  origin lower than an uncontested figure, a relay lower still).

A group is triangulated when it holds two or more records, or one record of a critical metric
(``config/resolution.yaml``): for a critical metric a lone figure is a finding, for any other it is
just a figure. Triangulation reads the comparable buckets from detection, so a segment figure is
never "corroborated" by a consolidated one. "Agree" is the detection rule (:class:`Comparator`),
rounding included.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from hashlib import sha256

from ara.models.evidence import Evidence
from ara.models.synthesis import Triangulation
from ara.origins import OriginMap
from synthesis.conflict_compare import Comparator
from synthesis.conflict_config import QuantitativeConfig
from synthesis.conflict_groups import comparable_buckets, group_numeric
from synthesis.conflict_models import ComparabilityFinding
from synthesis.conflict_values import canonical_value, period_of, reference_of
from synthesis.independence import agreement_clusters, by_origin
from synthesis.resolution_config import ConfidenceConfig, TriangulationConfig

__all__ = ["Triangulator"]


class Triangulator:
    """Count independent origins per figure and say whether they agree."""

    def __init__(
        self,
        *,
        quantitative: QuantitativeConfig,
        triangulation: TriangulationConfig,
        confidence: ConfidenceConfig,
        comparator: Comparator,
        origins: OriginMap,
    ) -> None:
        self._tolerance = Decimal(str(quantitative.tolerance))
        self._cfg = triangulation
        self._conf = confidence
        self._cmp = comparator
        self._origins = origins

    def triangulate(self, evidence: Sequence[Evidence]) -> tuple[Triangulation, ...]:
        """Return one :class:`Triangulation` per comparable group worth triangulating."""
        grouped = group_numeric(list(evidence))
        sink: list[ComparabilityFinding] = []
        out: list[Triangulation] = []
        critical = set(self._cfg.critical_metrics)
        for key in sorted(grouped.groups):
            for bucket in comparable_buckets(key, grouped.groups[key], sink):
                members = bucket.members
                if len(members) < 2 and (members[0].metric not in critical):
                    continue
                out.append(self._one(members))
        return tuple(sorted(out, key=lambda t: t.triangulation_id))

    def _make(
        self,
        members: list[Evidence],
        origin_count: int,
        *,
        agreeing: int,
        agreed: bool,
        note: str,
        single: bool = False,
        cap: float | None = None,
        low: Decimal | None = None,
        high: Decimal | None = None,
    ) -> Triangulation:
        first = reference_of(members)
        ids = tuple(sorted(m.evidence_id for m in members))
        digest = sha256("|".join(("tri", *ids)).encode()).hexdigest()[:10]
        return Triangulation(
            triangulation_id=f"tri_{digest}",
            entity_id=first.entity_id or "",
            metric=first.metric or "",
            period=period_of(first),
            evidence_ids=ids,
            independent_origins=origin_count,
            agreeing_count=agreeing,
            tolerance=self._tolerance,
            agreed=agreed,
            single_source=single,
            confidence_cap=cap,
            note=note,
            low=low,
            high=high,
        )

    def _one(self, members: list[Evidence]) -> Triangulation:
        groups = by_origin(members, self._origins)
        count = len(groups)
        if count < self._cfg.min_independent_origins:
            origin = next(iter(groups.values()))[0]
            cap = (
                self._conf.single_primary_cap if origin.is_primary else self._conf.single_other_cap
            )
            through = f" through {len(members)} records" if len(members) > 1 else ""
            return self._make(
                members,
                count,
                agreeing=0,
                agreed=False,
                single=True,
                cap=cap,
                note=(
                    f"only one independent origin ({origin.label}) holds this figure{through}; "
                    f"confidence is capped at {cap:.2f}"
                ),
            )
        top = agreement_clusters(members, self._origins, self._cmp)[0]
        sought = self._cfg.target_origins
        shortfall = (
            f" {count} of the {sought} independent origins sought were found."
            if (count < sought)
            else ""
        )
        if len(top) >= self._cfg.min_independent_origins:
            names = ", ".join(groups[o][0].label for o in top)
            dissent = f" {count - len(top)} differ." if count > len(top) else ""
            return self._make(
                members,
                count,
                agreeing=len(top),
                agreed=True,
                note=f"{len(top)} independent origins agree ({names}).{dissent}{shortfall}",
            )
        values = [canonical_value(m) for m in members]
        return self._make(
            members,
            count,
            agreeing=1,
            agreed=False,
            low=min(values),
            high=max(values),
            note=(
                f"{count} independent origins and no two agree; the range is reported, "
                f"not an average.{shortfall}"
            ),
        )
