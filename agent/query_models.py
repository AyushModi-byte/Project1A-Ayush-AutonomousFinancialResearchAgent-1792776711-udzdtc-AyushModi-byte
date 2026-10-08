"""Models of the query-analysis step (P21; PRD §14, Blueprint §3).

Two groups. :class:`QueryDraft` and :class:`ProposedEntity` are the schema the **LLM** is asked to
fill; they are a proposal, validated and partly overridden by deterministic rules, and never
reach the rest of the system directly. :class:`AnalysisResult` is what the analyzer returns: the
validated :class:`~ara.models.planning.QueryProfile` plus the audit trail of how it was reached.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field

from ara.models.base import AraModel
from ara.models.enums import EntityKind, FiscalConvention, QueryType, ReportSection
from ara.models.planning import QueryProfile
from ara.models.primitives import EntityRef

__all__ = [
    "AnalysisFlag",
    "AnalysisResult",
    "FlagCode",
    "ProposedEntity",
    "QueryDraft",
    "ResolvedEntity",
]

ListingHint = Literal["public_us", "foreign", "private", "unknown"]


class ProposedEntity(AraModel):
    """An entity the model believes the query names.

    ``ticker`` is the model's *guess*: it is only ever used to cross-check the name against the
    SEC table, never copied into a profile (PRD §14).
    """

    name: str = Field(min_length=1, max_length=200)
    kind: EntityKind
    ticker: str | None = Field(default=None, max_length=16)
    listing_hint: ListingHint = "unknown"


class QueryDraft(AraModel):
    """The structured output requested from the model (PRD §14, FR-002)."""

    query_type: QueryType
    complexity: int = Field(ge=1, le=5)
    entities: tuple[ProposedEntity, ...] = Field(default=(), max_length=12)
    timeframe_text: str | None = Field(default=None, max_length=200)
    fiscal_convention_hint: FiscalConvention | None = None
    metrics_of_interest: tuple[str, ...] = Field(default=(), max_length=12)
    ambiguity_score: float = Field(ge=0.0, le=1.0)
    missing_dimensions: tuple[str, ...] = Field(default=(), max_length=8)
    requested_sections: tuple[ReportSection, ...] = Field(default=(), max_length=16)


class FlagCode(StrEnum):
    """Why the analyzer departed from, or qualified, a straightforward reading."""

    LLM_REPAIRED = "llm_repaired"
    """The first model reply was malformed; the repair retry produced a valid one."""
    LLM_FALLBACK_HEURISTIC = "llm_fallback_heuristic"
    """No valid model reply was obtained; the deterministic classifier produced the profile."""
    TYPE_OVERRIDDEN = "type_overridden"
    """The model's query type contradicted the resolved entities and was replaced."""
    TYPE_DEFAULTED = "type_defaulted"
    """No cue named an analysis, so a default type was assigned (and ambiguity raised)."""
    COMPLEXITY_OVERRIDDEN = "complexity_overridden"
    ENTITY_UNRESOLVED = "entity_unresolved"
    """A named company is not in the SEC table: private, foreign, or unknown (never guessed)."""
    ENTITY_AMBIGUOUS = "entity_ambiguous"
    """The name matches several registrants and the text does not choose between them."""
    ENTITY_ADDED_BY_TABLE = "entity_added_by_table"
    """The SEC-table scan found a company the model did not list."""
    ENTITY_NOT_IN_QUERY = "entity_not_in_query"
    """The model listed an entity whose name the query does not contain; it was dropped."""
    TICKER_HINT_REJECTED = "ticker_hint_rejected"
    """The model's ticker guess does not belong to a company of that name."""
    TICKER_HINT_CONFLICT = "ticker_hint_conflict"
    """The model's ticker belongs to a different company than its name; the name won."""
    TEMPORAL_SENSITIVE = "temporal_sensitive"
    FISCAL_CONVENTION_UNRESOLVED = "fiscal_convention_unresolved"
    """A fiscal period was named but no fiscal calendar was available to place it in time."""
    AMBIGUITY_ADJUSTED = "ambiguity_adjusted"
    """The model's ambiguity score was replaced by the rule score (it was too far above it)."""


class AnalysisFlag(AraModel):
    """One qualification of the analysis, for the trace and for the report's limitations."""

    code: FlagCode
    detail: str = Field(min_length=1, max_length=400)


class ResolvedEntity(AraModel):
    """An entity after validation against the SEC table, with how it was resolved."""

    entity: EntityRef
    resolution: Literal["exact", "alias", "prefix", "ticker_hint", "ambiguous", "unresolved", "n/a"]
    surface: str = Field(min_length=1, max_length=200)
    """The text the entity was found as, kept so a reader can see what was matched."""
    candidates: tuple[str, ...] = ()
    listing_hint: ListingHint = "unknown"
    """The model's unverified claim about listing status; shown only to explain unresolved names."""


class AnalysisResult(AraModel):
    """What :func:`~agent.query_analyzer.analyze_query` returns."""

    profile: QueryProfile
    flags: tuple[AnalysisFlag, ...] = ()
    method: Literal["llm", "llm_repaired", "heuristic"]
    resolutions: tuple[ResolvedEntity, ...] = ()
    provider: str | None = None
    model: str | None = None
    tokens_used: int = Field(default=0, ge=0)
    prompt_version: str

    def has_flag(self, code: FlagCode) -> bool:
        """Return True when the analysis carries ``code``."""
        return any(flag.code is code for flag in self.flags)
