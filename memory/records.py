"""Mapping between :class:`~ara.models.memory.MemoryRecord` and a store's flat metadata (PRD §31).

Chroma metadata is a flat mapping of scalars, so a record is stored as two things: the *filter
columns* (``ticker``, ``source_type``, epoch-second dates, ``verified``, ``superseded`` ...), which
the metadata filter runs on, and ``record_json``, the full record minus its content (the content is
the Chroma document). Reading a record back reads ``record_json``, so a field added to the model is
stored and returned without touching this module; the filter columns are the only part that has to
be kept in step, and ``tests/unit/test_memory_records.py`` checks that the Chroma ``where`` clause
and the Python predicate used by the keyword fallback agree on every filter field.

Dates are stored as integer epoch seconds because Chroma compares numbers, not ISO strings.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, time
from typing import Any

from ara.errors import MemoryStoreError
from ara.models.memory import MemoryRecord
from ara.models.recall import MemoryFilter

__all__ = ["FILTER_COLUMNS", "chroma_where", "hydrate", "matches", "to_metadata"]

#: Columns the metadata filter runs on, for documentation and the agreement test.
FILTER_COLUMNS: tuple[str, ...] = (
    "ticker",
    "source_type",
    "date_ts",
    "fiscal_label",
    "chunk_type",
    "verified",
    "superseded",
)

_NONE_TS = -1


def _ts(value: datetime | None) -> int:
    return _NONE_TS if value is None else int(value.timestamp())


def to_metadata(record: MemoryRecord) -> dict[str, Any]:
    """Return the flat metadata a store keeps beside the content and the vector."""
    return {
        "ticker": record.ticker or "",
        "source_type": record.source_type.value,
        "date_ts": _ts(record.date),
        "as_of_ts": _ts(record.as_of),
        "confidence": float(record.confidence),
        "researcher_session": record.researcher_session,
        "verified": bool(record.verified),
        "tier": int(record.tier),
        "fiscal_label": record.period.fiscal_label if record.period else "",
        "chunk_type": record.chunk_type or "",
        "chunk_key": record.chunk_key or "",
        "content_hash": record.content_hash,
        "superseded": record.superseded_by_id is not None,
        "ttl_ts": _ts(record.ttl_expires_at),
        "created_ts": _ts(record.created_at),
        "record_json": record.model_dump_json(exclude={"content"}),
    }


def hydrate(content: str, metadata: dict[str, Any]) -> MemoryRecord:
    """Rebuild a record from its stored content and metadata.

    Raises:
        MemoryStoreError: The stored metadata is missing or cannot be parsed as a record, which
            means the store was written by something other than this module.
    """
    raw = metadata.get("record_json")
    if not isinstance(raw, str):
        raise MemoryStoreError("a stored record has no record_json; the store is not an ARA-1 one")
    try:
        payload = json.loads(raw)
        payload["content"] = content
        return MemoryRecord.model_validate(payload)
    except (ValueError, TypeError) as exc:
        raise MemoryStoreError(f"a stored record is not valid: {exc}") from exc


def _day_start(day: Any) -> int:
    return int(datetime.combine(day, time.min, tzinfo=UTC).timestamp())


def _day_end(day: Any) -> int:
    return int(datetime.combine(day, time.max.replace(microsecond=0), tzinfo=UTC).timestamp())


def chroma_where(memory_filter: MemoryFilter | None) -> dict[str, Any] | None:
    """Translate a filter into a Chroma ``where`` clause (``None`` when it constrains nothing)."""
    f = memory_filter or MemoryFilter()
    clauses: list[dict[str, Any]] = []
    if f.ticker:
        clauses.append({"ticker": {"$eq": f.ticker}})
    if f.source_type:
        clauses.append({"source_type": {"$eq": f.source_type.value}})
    if f.date_from:
        clauses.append({"date_ts": {"$gte": _day_start(f.date_from)}})
    if f.date_to:
        clauses.append({"date_ts": {"$lte": _day_end(f.date_to)}})
    if f.fiscal_label:
        clauses.append({"fiscal_label": {"$eq": f.fiscal_label}})
    if f.chunk_type:
        clauses.append({"chunk_type": {"$eq": f.chunk_type}})
    if f.verified_only:
        clauses.append({"verified": {"$eq": True}})
    if not f.include_superseded:
        clauses.append({"superseded": {"$eq": False}})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


def matches(record: MemoryRecord, memory_filter: MemoryFilter | None) -> bool:
    """Return True when ``record`` satisfies the filter (the Python twin of ``chroma_where``)."""
    f = memory_filter or MemoryFilter()
    checks = (
        not f.ticker or record.ticker == f.ticker,
        not f.source_type or record.source_type == f.source_type,
        not f.date_from or _ts(record.date) >= _day_start(f.date_from),
        not f.date_to or _ts(record.date) <= _day_end(f.date_to),
        not f.fiscal_label
        or (record.period is not None and record.period.fiscal_label == f.fiscal_label),
        not f.chunk_type or record.chunk_type == f.chunk_type,
        not f.verified_only or record.verified,
        f.include_superseded or record.superseded_by_id is None,
    )
    return all(checks)
