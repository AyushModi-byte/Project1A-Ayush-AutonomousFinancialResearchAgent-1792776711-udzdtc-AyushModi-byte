"""The decision record: everything the disambiguator decided and why (P22; PRD §15).

One :class:`DecisionRecord` per request. It is what the planner reads (assumptions, policy
effects), what the report's "Scope & Assumptions" section is rendered from, and what the Challenge 6
disambiguation-logic document is generated from, so a reader can see not only the decision but the
numbers that produced it.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import Field

from agent.edge_models import PolicyNote
from ara.models.base import AraModel
from ara.models.planning import AmbiguityReport, Assumption, Clarification

__all__ = ["DecisionRecord", "Divergence"]


class Divergence(AraModel):
    """How far apart the plausible readings are in what they would need."""

    tool_distance: float = Field(ge=0.0, le=1.0)
    entity_distance: float = Field(ge=0.0, le=1.0)
    diverge: bool
    between: tuple[str, str] | None = None
    """The two readings that are furthest apart, when they diverge."""


class DecisionRecord(AraModel):
    """The outcome of the ask-or-assume decision, with its inputs."""

    query: str
    query_type: str
    analysis_ambiguity: float = Field(ge=0.0, le=1.0)
    missing_dimensions: tuple[str, ...] = ()
    pack_id: str | None = None
    report: AmbiguityReport
    divergence: Divergence
    dominant: str | None = None
    """Label of a reading probable enough to assume without asking."""
    would_have_asked: bool = False
    """True when the rule fired but interactive mode was off or a question was already asked."""
    chosen: str | None = None
    """Label of the reading the run proceeds on (None while a question is pending)."""
    rule_trace: tuple[str, ...] = ()
    assumptions: tuple[Assumption, ...] = ()
    clarification: Clarification | None = None
    options: tuple[str, ...] = ()
    policy_notes: tuple[PolicyNote, ...] = ()
    confidence_cap: float | None = Field(default=None, gt=0.0, le=1.0)
    history: tuple[str, ...] = ()
    history_unverified: str | None = None
    interactive: bool
    decided_at: datetime

    @property
    def needs_answer(self) -> bool:
        """Return True while a clarifying question is waiting for the user."""
        return (
            self.report.decision == "ask"
            and self.clarification is not None
            and not self.clarification.is_answered
        )
