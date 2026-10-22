"""Models for the semantic-memory service boundary (PRD §24, §27; Blueprint §6 T06/T07, §7).

These live in ``ara`` rather than ``memory`` because both sides of the boundary need them and the
import contract keeps ``tools`` and ``memory`` independent (Blueprint §13): the tools T06/T07 speak
these models to *any* service that satisfies :class:`ara.memory_api.SemanticMemoryAPI`, and
``memory.semantic`` is the one that does.

* :class:`StoreMetadata` is what a writer supplies beside the content; the service derives the rest
  of a :class:`~ara.models.memory.MemoryRecord` (id, hash, TTL, creation time, default tier).
* :class:`MemoryFilter` is the metadata filter of a recall. It is *always* applied first (PRD §24:
  metadata filter, then vector search, then re-rank).
* :class:`RecallResult` says how the answer was found - strict vector search, relaxed filters,
  keyword fallback or nothing - so a degraded recall is never presented as a clean one.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import DocType
from ara.models.memory import MemoryRecord
from ara.models.primitives import Period

__all__ = [
    "TEXT_CHUNK",
    "MemoryFilter",
    "RecallHit",
    "RecallResult",
    "ScoreParts",
    "StoreMetadata",
    "StoreOutcome",
    "scope_of",
]

TEXT_CHUNK = "evidence_text"  # chunk type of a text record written from evidence


def scope_of(record: MemoryRecord) -> str | None:
    """The ``Evidence.scope`` a text record was stored with (``evidence_text:<scope>``), or None."""
    kind, _, scope = (record.chunk_type or "").partition(":")
    return scope if kind == TEXT_CHUNK and scope else None


def _clean_ticker(value: str | None) -> str | None:
    """Tickers are stored upper-case so a filter on ``msft`` finds ``MSFT``."""
    if not value:
        return None
    return value.strip().upper() or None


class StoreMetadata(AraModel):
    """Metadata accompanying content written to semantic memory (source A3.3 plus PRD §24).

    Args:
        ticker: Company the finding is about; ``None`` for a market-wide finding.
        date: Date of the *source information*, not of the write. A naive value is taken as UTC.
        source_type: Kind of source document.
        confidence: 0-1. Required: PRD §24 admits only verified or explicitly confidence-tagged
            findings.
        verified: True once the verification pass has checked it (Blueprint §7).
        researcher_session: Session that produced it. The tool fills it in when omitted.
        tier: Source reliability tier 1 (best) to 5. Defaults from ``source_type`` in
            ``config/memory.yaml`` when omitted.
        source_url: Location, for web sources.
        accession: SEC accession number, for filings.
        as_of: The date the data describes, when different from ``date``.
        period: Fiscal period the finding concerns.
        entity_ids: Other entities mentioned (CIKs, tickers).
        chunk_type: What kind of chunk it is (``risk_factor``, ``qa_pair`` ...).
        chunk_key: Stable identity of the passage across filings, e.g.
            ``MSFT|10-K|item_1a|cybersecurity``. A later record with the same key but a different
            accession *supersedes* the earlier one (restatement) instead of coexisting with it.
        supersedes_id: Explicitly supersede this record.
        ttl_days: Lifetime in days; defaults by source type from ``config/memory.yaml``.
        corpus: ``seed`` marks the post-Challenge-7 corpus (PRD §24).
    """

    ticker: str | None = Field(default=None, max_length=16)
    date: datetime
    source_type: DocType
    confidence: float = Field(ge=0.0, le=1.0)
    verified: bool = False
    researcher_session: str | None = Field(default=None, min_length=4, max_length=80)
    tier: int | None = Field(default=None, ge=1, le=5)
    source_url: str | None = None
    accession: str | None = None
    as_of: datetime | None = None
    period: Period | None = None
    entity_ids: tuple[str, ...] = ()
    chunk_type: str | None = Field(default=None, max_length=60)
    chunk_key: str | None = Field(default=None, max_length=200)
    supersedes_id: str | None = Field(default=None, max_length=120)
    ttl_days: int | None = Field(default=None, ge=1, le=36500)
    corpus: str | None = Field(default=None, max_length=40)

    @field_validator("date", "as_of")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        """Take a naive timestamp as UTC; convert an aware one to UTC."""
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    @field_validator("ticker")
    @classmethod
    def _upper(cls, value: str | None) -> str | None:
        """Normalise the ticker."""
        return _clean_ticker(value)


class MemoryFilter(AraModel):
    """Metadata filter for a recall. Every field narrows; none widens.

    Args:
        ticker: Only records about this company. Never relaxed by the fallback chain: relaxing it
            would let one company's finding answer a question about another.
        source_type: Only this kind of source.
        date_from: Source date on or after this day (UTC).
        date_to: Source date on or before this day (UTC).
        fiscal_label: Canonical period label, e.g. ``FY2025``.
        chunk_type: Only this kind of chunk.
        verified_only: Exclude unverified records. Never relaxed.
        include_superseded: Also return records a later filing superseded. Off by default.
    """

    ticker: str | None = Field(default=None, max_length=16)
    source_type: DocType | None = None
    date_from: date | None = None
    date_to: date | None = None
    fiscal_label: str | None = Field(default=None, max_length=10)
    chunk_type: str | None = Field(default=None, max_length=60)
    verified_only: bool = False
    include_superseded: bool = False

    @field_validator("ticker")
    @classmethod
    def _upper(cls, value: str | None) -> str | None:
        """Match the stored (upper-case) form."""
        return _clean_ticker(value)

    @model_validator(mode="after")
    def _check_range(self) -> MemoryFilter:
        """An inverted date range matches nothing and is almost certainly a mistake."""
        if self.date_from and self.date_to and self.date_to < self.date_from:
            raise ValueError(f"date_to {self.date_to} is before date_from {self.date_from}")
        return self


class ScoreParts(AraModel):
    """The terms of a re-ranking score, so a ranking can be explained (PRD §27).

    Args:
        similarity: Cosine similarity (or the cross-encoder score when one re-ranked).
        tier: Source-tier weight from ``config/source_tiers.yaml``.
        recency: Age decay, 1 for new, halving every half-life.
        weights: The ``(similarity, tier, recency)`` weights applied.
    """

    similarity: float
    tier: float
    recency: float
    weights: tuple[float, float, float]


class RecallHit(AraModel):
    """One recalled record, with the evidence of why and how fresh it is.

    Args:
        record: The stored record, all of the source's fields.
        similarity: Cosine similarity of query and record (``None`` for a metadata or keyword
            match, which has no vector score).
        rerank_score: Final 0-1 score the hits are ordered by.
        parts: Terms of that score.
        match: How it was found: ``vector``, ``keyword`` (BM25) or ``metadata`` (structured).
        age_days: Age of the source information at recall time.
        stale: Past its TTL.
        staleness_note: Plain-language staleness statement, ``None`` when fresh.
        effective_confidence: Stored confidence decayed by age (PRD §24).
        embedding: The stored vector, only when the caller asked for it.
    """

    record: MemoryRecord
    similarity: float | None = Field(default=None, ge=-1.0, le=1.0)
    rerank_score: float = Field(ge=0.0, le=1.0)
    parts: ScoreParts | None = None
    match: Literal["vector", "keyword", "metadata"]
    age_days: float = Field(ge=0.0)
    stale: bool = False
    staleness_note: str | None = None
    effective_confidence: float = Field(ge=0.0, le=1.0)
    embedding: tuple[float, ...] | None = None


class RecallResult(AraModel):
    """The outcome of a recall.

    Args:
        query: The query as received.
        hits: Ranked hits, best first.
        strategy: ``vector`` (clean), ``relaxed_filters`` (some filters dropped, listed in
            ``relaxed``), ``keyword`` (BM25 over stored text), ``metadata`` (structured records) or
            ``empty``.
        relaxed: Filters dropped to get an answer.
        embedder: Embedding model the store was built with.
        dimension: Its dimension, read from the model.
        reranker: Cross-encoder used, or ``None`` for the weighted-cosine ranking.
        candidates_considered: Vector candidates examined before re-ranking and thresholding.
        store_size: Records in the store, so an empty answer can say what it was empty *of*.
        excluded_hard_stale: Records withheld because their source type is hard-stale.
        disclosures: What the caller must be told: relaxed filters, keyword fallback, all hits
            stale, empty store.
    """

    query: str
    hits: tuple[RecallHit, ...]
    strategy: Literal["vector", "relaxed_filters", "keyword", "metadata", "empty"]
    relaxed: tuple[str, ...] = ()
    embedder: str
    dimension: int = Field(gt=0)
    reranker: str | None = None
    candidates_considered: int = Field(default=0, ge=0)
    store_size: int = Field(default=0, ge=0)
    excluded_hard_stale: int = Field(default=0, ge=0)
    disclosures: tuple[str, ...] = ()


class StoreOutcome(AraModel):
    """What a write did (Blueprint §6 T07: id plus dedupe status).

    Args:
        record_id: The record that now holds the content (the existing one for an update).
        status: ``created``; ``updated`` (an exact or near duplicate refreshed in place, or a
            record upgraded to verified); ``skipped`` (a duplicate that changes nothing); or
            ``queued`` (the store was unavailable; the write waits in the write-ahead queue).
        reason: Why, in one sentence.
        superseded_ids: Records this write superseded (a restatement).
        near_duplicate_of: The record a near-duplicate matched.
        similarity: Cosine similarity to that record.
    """

    record_id: str
    status: Literal["created", "updated", "skipped", "queued"]
    reason: str
    superseded_ids: tuple[str, ...] = ()
    near_duplicate_of: str | None = None
    similarity: float | None = Field(default=None, ge=-1.0, le=1.0)
