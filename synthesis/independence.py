"""Independence of sources and agreement among them (P29; PRD §39).

Corroboration is counted in *origins*, not records: FMP and Yahoo both reporting a figure is two
origins, FMP API and FMP website reporting it is one. :func:`by_origin` groups records by origin
and :func:`agreement_clusters` finds which origins hold the same value within the tolerance. Both
are pure and deterministic: ties break on the evidence id, never on arrival order.
"""

from __future__ import annotations

from collections.abc import Sequence

from ara.models.evidence import Evidence
from ara.origins import OriginMap, ResolvedOrigin
from synthesis.conflict_compare import Comparator
from synthesis.conflict_values import rank_key, reference_of

__all__ = ["agreement_clusters", "by_origin", "independent_support"]


def by_origin(
    items: Sequence[Evidence], origins: OriginMap
) -> dict[str, tuple[ResolvedOrigin, list[Evidence]]]:
    """Group ``items`` by originating dataset, in a stable order (origin id)."""
    groups: dict[str, tuple[ResolvedOrigin, list[Evidence]]] = {}
    for item in sorted(items, key=lambda e: e.evidence_id):
        origin = origins.for_provenance(item.source)
        groups.setdefault(origin.id, (origin, []))[1].append(item)
    return dict(sorted(groups.items()))


def agreement_clusters(
    items: Sequence[Evidence], origins: OriginMap, comparator: Comparator
) -> list[list[str]]:
    """Return clusters of origin ids whose figures agree, largest first.

    Each origin is represented by its :func:`~synthesis.conflict_values.reference_of` record (best
    tier, newest filing). An origin joins the first cluster whose seed it agrees with, scanning
    origins best-ranked first (the audited figure seeds the first cluster), so the result does not
    depend on input order. Agreement is not transitive in general (A~B and B~C need not give A~C),
    so membership is judged against the cluster seed.
    """
    groups = by_origin(items, origins)
    rep = {oid: reference_of(members) for oid, (_, members) in groups.items()}
    clusters: list[list[str]] = []
    for oid in sorted(groups, key=lambda o: rank_key(rep[o])):
        for cluster in clusters:
            if comparator.agree(rep[cluster[0]], rep[oid]):
                cluster.append(oid)
                break
        else:
            clusters.append([oid])
    return sorted(clusters, key=lambda c: (-len(c), c[0]))


def independent_support(
    anchor: Evidence, items: Sequence[Evidence], origins: OriginMap, comparator: Comparator
) -> int:
    """Return how many independent origins hold a value that agrees with ``anchor``.

    The anchor own origin counts, so the result is at least 1.
    """
    own = origins.for_provenance(anchor.source).id
    count = 0
    for oid, (_, members) in by_origin(items, origins).items():
        if oid == own or any(comparator.agree(anchor, m) for m in members):
            count += 1
    return max(count, 1)
