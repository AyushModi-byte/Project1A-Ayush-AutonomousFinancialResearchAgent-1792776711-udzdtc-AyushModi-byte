"""Extractor for ``vector_db_search`` (T06): recalled memory as evidence with its origin (P48).

A recalled passage is not a new sighting. It keeps the document type, tier, URL, accession and
source date of the record it was stored from, so a claim drawn from it cites the 10-K or the page,
not "memory"; its confidence is the stored one decayed by age (``effective_confidence``), and its
``retrieved_at`` is when the passage was first fetched, so the report can show how old the reading
is. The passage is never written back to memory: the write guard refuses evidence whose source tool
is the memory tool (``memory/evidence_records.py``), so recalling a record cannot refresh its age.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from ara.models.enums import DocType, EvidenceKind
from ara.models.recall import RecallHit, scope_of
from synthesis.normalize.common import ExtractContext, fingerprint, tiered_source
from synthesis.normalize.models import Draft, ExtractResult

__all__ = ["extract_vector_db_search"]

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
_TEXT_MAX = 8000


def extract_vector_db_search(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn the recalled records of one search into textual evidence with their original source."""
    raw = data.get("hits")
    if not isinstance(raw, list):
        out.reject("malformed", "vector_db_search payload unreadable: no hits list")
        return
    limit = ctx.config.text.max_text_evidence_per_call
    for item in raw[:limit]:
        try:
            hit = RecallHit.model_validate(item)
        except ValidationError as exc:
            out.reject("malformed", f"vector_db_search hit unreadable: {exc.errors()[0]['msg']}")
            continue
        record = hit.record
        when = record.as_of or record.date
        source = tiered_source(
            ctx,
            out,
            doc_type=record.source_type,
            declared_tier=record.tier,
            retrieved_at=record.created_at,
            url=record.source_url,
            accession=record.accession,
            as_of=when.date(),
            snippet=record.content[: ctx.config.text.snippet_max_chars],
            raw_hash=record.content_hash,
        )
        out.drafts.append(
            Draft(
                key=fingerprint("memory", record.id),
                kind=EvidenceKind.TEXTUAL,
                entity_id=record.ticker,
                text=record.content[:_TEXT_MAX],
                period=record.period,
                scope=scope_of(record),
                as_of=when,
                filing_date=record.date if record.source_type in _FILINGS else None,
                source=source,
                extraction_confidence=hit.effective_confidence,
            )
        )
    if len(raw) > limit:
        out.reject("limit", "hits beyond the per-call limit", len(raw) - limit)
