"""Three-layer memory records (PRD §24, §25; Blueprint §7).

:class:`MemoryRecord` is the semantic layer: the nine fields the source document specifies
(MEM-004) plus the fields ARA-1 needs to keep recall honest — staleness, supersession, tier and a
content hash for deduplication.

:class:`Episode` is the episodic layer: what the agent *did*, not what it learned about a company.
The two are deliberately separate stores, because they answer different questions, decay at
different rates and are judged by different criteria — utility for episodes, truth for facts
(Blueprint §7).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import DocType, MetricID
from ara.models.primitives import Period

__all__ = ["Episode", "EpisodeOutcome", "Hint", "MemoryHit", "MemoryRecord", "QuerySignature"]


def _utc(value: datetime) -> datetime:
    """Require an aware UTC timestamp."""
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
    return value.astimezone(UTC)


class MemoryRecord(AraModel):
    """One record in the semantic (long-term) store (PRD §24).

    The first nine fields are the schema the source document specifies on page 13; the rest are the
    additions PRD §24 marks [REC] and that the retrieval rules in Blueprint §7 need.

    Note that ``embedding`` is deliberately absent: the vector lives in Chroma, keyed by ``id``, and
    its dimension is read from the embedding model at runtime rather than recorded here
    (ADR-004, ERROR_LOG.md E5).
    """

    # --- the nine source fields (MEM-004) ---
    id: str = Field(min_length=4, max_length=120)
    content: str = Field(min_length=1, max_length=20000)
    ticker: str | None = Field(default=None, max_length=16)
    source_type: DocType
    date: datetime
    """Date of the source information, not of the write."""
    confidence: float = Field(ge=0.0, le=1.0)
    researcher_session: str = Field(min_length=4, max_length=80)
    verified: bool = False
    """False on incremental write, True after the verification pass upgrades it (Blueprint §7)."""

    # --- recommended additions (PRD §24) ---
    as_of: datetime | None = None
    period: Period | None = None
    tier: int = Field(ge=1, le=5)
    source_url: str | None = None
    accession: str | None = None
    content_hash: str = Field(min_length=8, max_length=64)
    entity_ids: tuple[str, ...] = ()
    chunk_type: str | None = Field(default=None, max_length=60)
    supersedes_id: str | None = Field(default=None, max_length=120)
    ttl_expires_at: datetime | None = None
    created_at: datetime
    chunk_key: str | None = Field(default=None, max_length=200)
    """Stable identity of a passage across filings; a later record with the same key supersedes."""
    superseded_by_id: str | None = Field(default=None, max_length=120)
    """Set when a restatement replaced this record; such records are not recalled by default."""
    corpus: str | None = Field(default=None, max_length=40)
    """Set to ``seed`` for the post-Challenge-7 corpus, so generated summaries stay distinguishable
    from findings produced by a real research run (PRD §24)."""

    @field_validator("date", "as_of", "ttl_expires_at", "created_at")
    @classmethod
    def _utc_timestamps(cls, value: datetime | None) -> datetime | None:
        """Require aware UTC timestamps."""
        return None if value is None else _utc(value)

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        """A record must be locatable and must not expire before it was created."""
        if self.ttl_expires_at is not None and self.ttl_expires_at <= self.created_at:
            raise ValueError(f"record {self.id} expires at or before its creation time")
        needs_locator = self.source_type not in {DocType.CALCULATION, DocType.MEMORY_RECORD}
        if needs_locator and not (self.source_url or self.accession):
            raise ValueError(
                f"record {self.id} has source_type {self.source_type.value!r} but no url or "
                "accession, so a citation drawn from memory could not be verified"
            )
        return self

    def is_stale(self, now: datetime) -> bool:
        """Return True when the record has passed its TTL.

        A record with no TTL never goes stale on its own; the retrieval re-ranker still decays it by
        age (Blueprint §7).
        """
        return self.ttl_expires_at is not None and now >= self.ttl_expires_at


class MemoryHit(AraModel):
    """A record returned by semantic recall, with why it was returned (Blueprint §3).

    ``satisfied_step`` is what AB-4 counts: a hit that actually replaced an external call, rather
    than one that merely came back from the store.
    """

    record_id: str = Field(min_length=4, max_length=120)
    similarity: float | None = Field(default=None, ge=-1.0, le=1.0)
    """Cosine similarity; ``None`` for a keyword or metadata match, which has no vector score."""
    rerank_score: float = Field(ge=0.0, le=1.0)
    tier: int = Field(ge=1, le=5)
    age_days: float = Field(ge=0.0)
    stale: bool = False
    content_preview: str = Field(max_length=500)
    satisfied_step: str | None = Field(default=None, max_length=40)
    used_in_report: bool = False
    # Provenance, so a claim drawn from memory can cite the original source (Challenge 7, MEM-002).
    ticker: str | None = Field(default=None, max_length=16)
    source_type: DocType | None = None
    source_url: str | None = None
    accession: str | None = None
    fiscal_label: str | None = Field(default=None, max_length=10)
    researcher_session: str | None = Field(default=None, max_length=80)
    verified: bool = False
    effective_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    """Stored confidence decayed by the record's age (PRD §24)."""
    held_confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    """Stored confidence decayed by how long ago the record was *written*: the figure a
    substitute for a tool call is judged on (ADR-067), set by planning-time recall so the
    planner applies the same rule the runtime will."""


class Hint(AraModel):
    """Strategy advice recalled from episodic memory (Blueprint §3 ``strategy_hints``).

    ``support_count`` is how many past episodes back the hint. A hint derived from one run is a
    coincidence; the planner weights by support (Blueprint §7 "compact lessons … with support
    count").
    """

    hint_id: str = Field(min_length=2, max_length=40)
    text: str = Field(min_length=1, max_length=500)
    derived: bool = False
    """True when generalised from several episodes rather than taken from one."""
    support_count: int = Field(default=1, ge=1)
    source_episode_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check_support(self) -> Self:
        """A derived hint must name the episodes it generalises."""
        if self.derived and not self.source_episode_ids:
            raise ValueError(f"hint {self.hint_id} is marked derived but names no source episodes")
        return self


class QuerySignature(AraModel):
    """The key episodic memory is retrieved by (PRD §25).

    Deliberately coarse: the point is to match *shapes* of request, so that what worked for one
    three-company comparison informs the next, without needing the same companies.
    """

    query_type: str = Field(min_length=2, max_length=60)
    entity_kinds: tuple[str, ...] = ()
    entity_count: int = Field(ge=0)
    complexity: int = Field(ge=1, le=5)
    has_time_window: bool = False


class EpisodeOutcome(AraModel):
    """How one tool fared during an episode (PRD §25)."""

    tool: str = Field(min_length=1, max_length=64)
    calls: int = Field(ge=0)
    successes: int = Field(ge=0)
    failures: int = Field(ge=0)
    fallbacks_used: int = Field(ge=0)

    @model_validator(mode="after")
    def _check_totals(self) -> Self:
        """Successes and failures cannot exceed the calls they describe."""
        if self.successes + self.failures > self.calls:
            raise ValueError(
                f"{self.tool}: successes+failures ({self.successes + self.failures}) exceeds "
                f"calls ({self.calls})"
            )
        return self


class Episode(AraModel):
    """A completed run, recorded for its procedural lessons (PRD §25, MEM-003).

    Args:
        episode_id: Identity.
        session_id: Run it describes.
        query_signature: Retrieval key.
        plan_summary: What was planned, in one paragraph.
        tool_sequence: Tools in the order they were called.
        outcomes: Per-tool results.
        errors_and_recovery: What went wrong and what fixed it.
        metrics: Selected metric values from the run.
        quality_score: Overall score, when evaluation produced one.
        lessons: Evidence-backed takeaways. Only lessons the run actually supports belong here
            (PRD §25), which is why each one is a :class:`Hint` carrying its support.
        recorded_at: When the episode was written.
    """

    episode_id: str = Field(min_length=4, max_length=80)
    session_id: str = Field(min_length=4, max_length=80)
    query_signature: QuerySignature
    plan_summary: str = Field(min_length=1, max_length=4000)
    tool_sequence: tuple[str, ...] = ()
    outcomes: tuple[EpisodeOutcome, ...] = ()
    errors_and_recovery: tuple[str, ...] = ()
    metrics: dict[MetricID, float] = Field(default_factory=dict)
    quality_score: float | None = Field(default=None, ge=0.0, le=100.0)
    lessons: tuple[Hint, ...] = ()
    recorded_at: datetime

    @field_validator("recorded_at")
    @classmethod
    def _utc_recorded_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _utc(value)
