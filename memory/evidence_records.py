"""Turn :class:`~ara.models.evidence.Evidence` into a semantic-memory write (PRD §24, §55).

The write side of the contamination guard lives here: **no record is written without an entity
tag** that is a ticker. A finding about "revenue grew 12%" with no company attached could answer a
question about any company; refusing it at the door is cheaper than filtering it at every read.
Evidence recalled from memory is not written back either - re-recording it would turn one sighting
into two and let a stale record refresh its own age.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, time
from typing import NamedTuple

from ara.models.enums import DocType, EvidenceKind
from ara.models.evidence import Evidence
from ara.models.memory import MemoryRecord
from ara.models.primitives import TICKER_RE
from ara.models.recall import StoreMetadata
from memory.recall_policy import WriteRules
from memory.semantic import STRUCTURED_TYPES

__all__ = ["MEMORY_TOOL", "PreparedWrite", "Rejected", "prepare_write"]

#: Registry id of the tool that serves memory; evidence carrying it came *from* memory.
MEMORY_TOOL = "vector_db_search"

_NON_ALNUM = re.compile(r"[^a-z0-9]+")


class Rejected(NamedTuple):
    """A refusal: a short code that is counted, and a sentence for the report."""

    code: str
    reason: str


class PreparedWrite(NamedTuple):
    """Content and metadata ready for ``SemanticMemory.store``."""

    content: str
    metadata: StoreMetadata


def _slug(text: str) -> str:
    return _NON_ALNUM.sub("-", text.lower()).strip("-")


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=UTC)


def _source_date(evidence: Evidence) -> datetime:
    """The date of the source information (not of the write): the first the evidence states."""
    if evidence.filing_date is not None:
        return evidence.filing_date
    if evidence.as_of is not None:
        return evidence.as_of
    if evidence.source.as_of is not None:
        return _midnight(evidence.source.as_of)
    if evidence.period is None:  # pragma: no cover - Evidence requires a period or an as_of
        return evidence.source.retrieved_at
    return _midnight(evidence.period.end)


def resolve_ticker(entity_id: str | None, cik_to_ticker: Mapping[str, str]) -> str | Rejected:
    """Return the ticker an evidence record is about, or the reason there is none."""
    if not entity_id or not entity_id.strip():
        return Rejected("no_entity_tag", "the evidence names no entity, so it could answer for any")
    raw = entity_id.strip().upper()
    if raw.isdigit():
        mapped = cik_to_ticker.get(raw.lstrip("0")) or cik_to_ticker.get(raw)
        if mapped is None:
            return Rejected(
                "entity_not_ticker", f"entity {entity_id!r} is a CIK with no known ticker"
            )
        raw = mapped.upper()
    if not TICKER_RE.match(raw):
        return Rejected("entity_not_ticker", f"entity {entity_id!r} is not a ticker symbol")
    return raw


_TEXT_CHUNK = "evidence_text"
_CHUNK_MAX = 60


def text_chunk_type(scope: str | None) -> str:
    """Chunk type of a text record; its scope (``executive_officer``) rides along for recall."""
    return f"{_TEXT_CHUNK}:{scope}"[:_CHUNK_MAX] if scope else _TEXT_CHUNK


def scope_of(record: MemoryRecord) -> str | None:
    """The :attr:`Evidence.scope` a text record was stored with, or None."""
    kind, _, scope = (record.chunk_type or "").partition(":")
    return scope if kind == _TEXT_CHUNK and scope else None


def _numeric_content(evidence: Evidence, ticker: str, structured: bool) -> str:
    q = evidence.quantity
    period = evidence.period.fiscal_label if evidence.period else "no-period"
    scope = evidence.scope or "consolidated"
    if q is None:  # pragma: no cover - the Evidence validator guarantees it
        raise ValueError("numeric evidence without a quantity")
    fields = {
        "ticker": ticker,
        "metric": evidence.metric,
        "period": period,
        "scope": scope,
        "value": str(q.value),
        "unit": q.unit.value,
        "scale": q.scale.value,
        "currency": q.currency,
        "gaap": evidence.gaap_basis,
        "restated": evidence.restated,
    }
    if structured:
        return json.dumps(fields, sort_keys=True, ensure_ascii=False)
    shown = q.as_reported or f"{q.value} {q.unit.value}"
    basis = {True: " (GAAP)", False: " (non-GAAP)", None: ""}[evidence.gaap_basis]
    return f"{ticker} {evidence.metric} {period} ({scope}){basis}: {shown}"


def _numeric_key(evidence: Evidence, ticker: str) -> str:
    """Identity of a figure across filings, so a restated value supersedes the old one.

    The accession is deliberately *not* in the key (a different accession under the same key is
    what marks a restatement); the origin host or tool is, so two providers' figures for the same
    period stay two records instead of overwriting one another.
    """
    period = evidence.period.fiscal_label if evidence.period else "no-period"
    host = re.sub(r"^https?://([^/]+).*$", r"\1", evidence.source.url or "").removeprefix("www.")
    origin = "sec" if evidence.source.accession else (host or evidence.source.tool)
    metric = _slug(evidence.metric or "metric")
    return f"{ticker}|{metric}|{period}|{_slug(evidence.scope or 'consolidated')}|{_slug(origin)}"


def prepare_write(
    evidence: Evidence,
    *,
    session: str,
    rules: WriteRules,
    cik_to_ticker: Mapping[str, str],
    supersedes_record_id: str | None = None,
) -> PreparedWrite | Rejected:
    """Map evidence to a store call, or say why it must not be stored.

    The record is written **unverified** with the extractor's confidence capped by the source's
    tier ceiling; verification upgrades it later (:meth:`LongTermMemory.finalize_session`).
    """
    source = evidence.source
    if source.tool == MEMORY_TOOL:
        return Rejected("from_memory", "evidence recalled from memory is not written back")
    if source.doc_type in {DocType.REPORT, DocType.MEMORY_RECORD}:
        return Rejected("not_a_source", f"a {source.doc_type.value} is not a source finding")
    ticker = resolve_ticker(evidence.entity_id, cik_to_ticker)
    if isinstance(ticker, Rejected):
        return ticker
    structured = source.doc_type in STRUCTURED_TYPES
    numeric = evidence.kind is EvidenceKind.NUMERIC
    if structured and not numeric:
        return Rejected(
            "structured_needs_figure",
            f"{source.doc_type.value} records are structured figures; this evidence is text",
        )
    content = _numeric_content(evidence, ticker, structured) if numeric else (evidence.text or "")
    if not content.strip():
        return Rejected("empty_content", "the evidence carries no content")
    if len(content) > rules.content_max_chars:
        return Rejected(
            "too_long", f"{len(content)} characters exceed the {rules.content_max_chars} limit"
        )
    ceiling = rules.tier_confidence_ceiling[source.tier]
    metadata = StoreMetadata(
        ticker=ticker,
        date=_source_date(evidence),
        source_type=source.doc_type,
        confidence=min(evidence.extraction_confidence, ceiling),
        verified=False,
        researcher_session=session,
        tier=source.tier,
        source_url=source.url,
        accession=source.accession,
        as_of=evidence.as_of,
        period=evidence.period,
        entity_ids=(ticker,),
        chunk_type="numeric_fact" if numeric else text_chunk_type(evidence.scope),
        chunk_key=_numeric_key(evidence, ticker) if numeric else None,
        supersedes_id=supersedes_record_id,
    )
    return PreparedWrite(content=content, metadata=metadata)
