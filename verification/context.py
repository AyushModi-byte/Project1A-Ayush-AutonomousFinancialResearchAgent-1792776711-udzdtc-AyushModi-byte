"""What the checks look things up in: the run's evidence, calculations and services (P31).

One :class:`VerificationContext` is built per verification pass from the graph state. It holds the
run's evidence store (the only place a citation may resolve to), the calculation records, the
synthesis stage's confidence scores, the source-origin map that decides independence, and the
injected services. Nothing in it is mutated by a check.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from ara.origins import OriginMap
from verification.config import VerificationConfig
from verification.ports import Entailer, EntityDirectory, LinkChecker, Recomputer

__all__ = ["VerificationContext"]


def _key(entity_id: str | None, metric: str | None) -> tuple[str, str]:
    return ((entity_id or "").upper(), (metric or "").lower())


@dataclass(slots=True)
class VerificationContext:
    """The run's records and the services the pipeline calls."""

    evidence: Mapping[str, Evidence]
    calcs: Mapping[str, CalcRecord]
    config: VerificationConfig
    origins: OriginMap
    directory: EntityDirectory
    now: datetime
    confidence: Mapping[str, float] = field(default_factory=dict)
    gap_sections: frozenset[str] = frozenset()
    """Sections with no content: a claim assigned to one is removed (P36)."""
    recomputer: Recomputer | None = None
    entailer: Entailer | None = None
    links: LinkChecker | None = None
    recomputed: dict[str, tuple[CalcRecord | None, str | None]] = field(default_factory=dict)
    """Calculation id to the engine's rerun (or ``None``) and why it was refused."""
    _by_metric: dict[tuple[str, str], list[Evidence]] = field(default_factory=dict, init=False)

    def __post_init__(self) -> None:
        """Index the numeric evidence by entity and metric."""
        for item in self.evidence.values():
            if item.quantity is not None:
                self._by_metric.setdefault(_key(item.entity_id, item.metric), []).append(item)

    def numeric_evidence(self, entity_id: str | None, metric: str | None) -> list[Evidence]:
        """Return the numeric evidence about ``metric`` for ``entity_id`` (any, if one is None)."""
        if entity_id is not None and metric is not None:
            return list(self._by_metric.get(_key(entity_id, metric), ()))
        wanted = None if metric is None else metric.lower()
        entity = None if entity_id is None else entity_id.upper()
        return [
            item
            for (ent, met), items in self._by_metric.items()
            for item in items
            if (entity is None or ent == entity) and (wanted is None or met == wanted)
        ]

    def evidence_for(self, ids: Iterable[str]) -> tuple[Evidence, ...]:
        """Return the stored records among ``ids``, in order; unknown ids are skipped."""
        return tuple(self.evidence[i] for i in ids if i in self.evidence)
