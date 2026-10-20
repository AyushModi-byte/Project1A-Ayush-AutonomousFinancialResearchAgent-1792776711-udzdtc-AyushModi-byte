"""Recalled records as :class:`MemoryHit` and as :class:`Evidence` that cites its source."""

from __future__ import annotations

from collections.abc import Callable

from ara.models.enums import DocType, EvidenceKind
from ara.models.evidence import Evidence
from ara.models.memory import MemoryHit, MemoryRecord
from ara.models.primitives import Provenance
from ara.models.recall import RecallHit
from memory.evidence_records import MEMORY_TOOL, scope_of

__all__ = ["to_evidence", "to_memory_hit"]

_FILINGS = frozenset(
    {
        DocType.FILING_10K,
        DocType.FILING_10Q,
        DocType.FILING_8K,
        DocType.FILING_DEF14A,
        DocType.FILING_10KA,
        DocType.FILING_S1,
    }
)
_EVIDENCE_TEXT_MAX = 8000


def to_memory_hit(
    hit: RecallHit, satisfied_step: str | None = None, confidence: float | None = None
) -> MemoryHit:
    """Summarise a recall hit, with the provenance a citation drawn from memory needs."""
    record = hit.record
    return MemoryHit(
        record_id=record.id,
        similarity=hit.similarity,
        rerank_score=hit.rerank_score,
        tier=record.tier,
        age_days=hit.age_days,
        stale=hit.stale,
        content_preview=record.content[:500],
        satisfied_step=satisfied_step,
        ticker=record.ticker,
        source_type=record.source_type,
        source_url=record.source_url,
        accession=record.accession,
        fiscal_label=record.period.fiscal_label if record.period else None,
        researcher_session=record.researcher_session,
        verified=record.verified,
        effective_confidence=hit.effective_confidence if confidence is None else confidence,
    )


def _default_id(record: MemoryRecord) -> str:
    return f"mem-{record.id.removeprefix('mem_')[:12]}"


def to_evidence(
    hit: RecallHit, confidence: float, next_id: Callable[[], str] | None = None
) -> Evidence:
    """Return the recalled passage as evidence that cites the **original** source.

    The provenance keeps the record's own document type, URL and accession, so a claim drawn from
    memory cites the filing or page it came from, not "memory". ``tool`` names the memory tool and
    ``retrieved_at`` is when the passage was first fetched, so the report can show how old the
    reading is. ``extraction_confidence`` is the confidence the caller computed: the stored
    confidence decayed by the age of the reading.
    """
    record = hit.record
    source = Provenance(
        tool=MEMORY_TOOL,
        doc_type=record.source_type,
        tier=record.tier,
        url=record.source_url,
        accession=record.accession,
        retrieved_at=record.created_at,
        as_of=(record.as_of or record.date).date(),
        raw_hash=record.content_hash,
        snippet=record.content[:2000],
    )
    return Evidence(
        evidence_id=next_id() if next_id is not None else _default_id(record),
        kind=EvidenceKind.TEXTUAL,
        entity_id=record.ticker,
        text=record.content[:_EVIDENCE_TEXT_MAX],
        period=record.period,
        scope=scope_of(record),
        as_of=record.as_of or record.date,
        filing_date=record.date if record.source_type in _FILINGS else None,
        source=source,
        extraction_confidence=confidence,
    )
