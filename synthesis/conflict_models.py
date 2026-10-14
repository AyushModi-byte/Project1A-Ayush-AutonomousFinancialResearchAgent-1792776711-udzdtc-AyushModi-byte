"""What conflict detection returns (P28; PRD §35).

A :class:`~ara.models.synthesis.Conflict` is only a disagreement that survived the comparability
checks. Everything that was set aside *before* that point - a segment figure beside a consolidated
one, a GAAP figure beside a non-GAAP one, a calendar quarter beside a fiscal quarter - is a
:class:`ComparabilityFinding`: both values are kept, each labelled with what it is, and nobody is
told the sources disagree when they do not (Blueprint §8 step 1, "if not reconcilable -> not a
conflict, keep both labelled").
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from ara.models.base import AraModel
from ara.models.synthesis import Conflict

__all__ = ["ComparabilityFinding", "DetectionResult", "FindingKind"]

FindingKind = Literal["scope", "basis", "unit", "currency", "period"]


class ComparabilityFinding(AraModel):
    """Two or more records that look alike but measure different things."""

    entity_id: str
    metric: str
    period_label: str
    kind: FindingKind
    members: tuple[str, ...] = Field(min_length=2)
    reason: str = Field(min_length=1, max_length=600)


class DetectionResult(AraModel):
    """The outcome of one detection pass over a set of evidence."""

    conflicts: tuple[Conflict, ...] = ()
    findings: tuple[ComparabilityFinding, ...] = ()
    groups_examined: int = 0
    """Groups with two or more comparable records."""
    groups_agreeing: int = 0
    """Examined groups whose values agree within tolerance (rounding included)."""
    single_record_groups: int = 0
    """Groups with one record: a missing period or a single source is not a conflict."""
    notes: tuple[str, ...] = ()
    """What was not done and why (no stance classifier wired, topic limit reached, ...)."""

    @property
    def flagged(self) -> tuple[Conflict, ...]:
        """The conflicts above the cross-source flag threshold."""
        return tuple(c for c in self.conflicts if c.flagged)
