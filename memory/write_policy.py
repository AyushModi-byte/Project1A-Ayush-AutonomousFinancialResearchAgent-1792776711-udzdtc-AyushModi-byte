"""Pure write-policy decisions for semantic memory (PRD §24; Blueprint §7).

Nothing here touches a store: given content, metadata and an existing record, these functions say
what the record is, whether two records are a restatement of each other, and what an exact duplicate
changes. Keeping them pure is what lets the dedupe / supersede / verified rules be tested with plain
objects, and lets the service (:mod:`memory.semantic`) stay a thin sequence of store calls.

**Verified semantics.** ``verified=False`` is the incremental write (Blueprint §7): a finding ARA-1
extracted but has not yet checked. ``verified=True`` is the post-verification upgrade. A write may
only *raise* a record to verified (an exact duplicate that arrives verified upgrades the stored
one); nothing here ever lowers it, because "we once verified this" must not be erased by a later,
less-checked sighting of the same text. A *near* duplicate with different text is a different claim,
so it carries its own verified flag.

**Supersede semantics.** A record is superseded - kept, flagged ``superseded_by_id``, excluded from
recall by default - when a later record restates the same passage: an explicit ``supersedes_id``, or
the same ``chunk_key`` from a different filing (different accession, or different URL when neither
has one). The same key from the *same* filing is a re-chunk of the same text and updates in place.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError

from ara.errors import SchemaValidationError
from ara.ids import content_hash
from ara.models.memory import MemoryRecord
from ara.models.recall import StoreMetadata
from memory.policy import MemoryPolicy

__all__ = ["build_record", "is_restatement", "merge_exact_duplicate", "record_id_for"]

_ID_HEX = 20


def record_id_for(digest: str) -> str:
    """Return the id a new record with this content hash receives (``mem_`` + hash prefix)."""
    return f"mem_{digest[:_ID_HEX]}"


def build_record(
    content: str,
    meta: StoreMetadata,
    *,
    policy: MemoryPolicy,
    now: datetime,
    default_session: str | None,
    record_id: str | None = None,
    supersedes_id: str | None = None,
) -> MemoryRecord:
    """Build a validated record from content and writer-supplied metadata.

    Derives what the writer does not state: the id, the content hash, the tier (from the source
    type), the TTL (from the source type) and the creation time.

    Raises:
        SchemaValidationError: The content is empty, no session is known, or the record violates
            its schema (for example a filing with neither URL nor accession, which could not be
            cited again).
    """
    session = meta.researcher_session or default_session
    if not session:
        raise SchemaValidationError(
            "researcher_session is required: pass it in the metadata or construct the tool with a "
            "default session id",
            context={"field": "researcher_session"},
        )
    if not content.strip():
        raise SchemaValidationError("content must not be empty", context={"field": "content"})
    digest = content_hash(content)
    ttl = policy.ttl_for(meta.source_type.value, meta.ttl_days)
    try:
        return MemoryRecord(
            id=record_id or record_id_for(digest),
            content=content.strip(),
            ticker=meta.ticker,
            source_type=meta.source_type,
            date=meta.date,
            confidence=meta.confidence,
            researcher_session=session,
            verified=meta.verified,
            as_of=meta.as_of,
            period=meta.period,
            tier=policy.tier_for(meta.source_type.value, meta.tier),
            source_url=meta.source_url,
            accession=meta.accession,
            content_hash=digest,
            entity_ids=meta.entity_ids,
            chunk_type=meta.chunk_type,
            chunk_key=meta.chunk_key,
            supersedes_id=supersedes_id or meta.supersedes_id,
            ttl_expires_at=None if ttl is None else now + ttl,
            created_at=now,
            corpus=meta.corpus,
        )
    except ValidationError as exc:
        reasons = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise SchemaValidationError(
            f"the record violates the memory schema: {reasons}", context={"errors": reasons}
        ) from exc


def is_restatement(existing: MemoryRecord, incoming: MemoryRecord) -> bool:
    """Return True when ``incoming`` restates ``existing`` rather than re-chunking it.

    Both must share a ``chunk_key``. They restate each other when they come from different filings:
    different accession numbers, or - when neither has one - different source URLs.
    """
    if not existing.chunk_key or existing.chunk_key != incoming.chunk_key:
        return False
    if existing.accession or incoming.accession:
        return existing.accession != incoming.accession
    return existing.source_url != incoming.source_url


def merge_exact_duplicate(
    existing: MemoryRecord, incoming: MemoryRecord
) -> tuple[MemoryRecord, tuple[str, ...]]:
    """Return the stored record updated by a re-sighting of identical content, and what changed.

    Only monotone changes are applied: unverified -> verified (with the higher confidence), a longer
    TTL (the finding was re-observed more recently), a better (lower) tier. An empty change list
    means the write is a no-op duplicate.
    """
    changes: list[str] = []
    update: dict[str, object] = {}
    if incoming.verified and not existing.verified:
        update["verified"] = True
        update["confidence"] = max(existing.confidence, incoming.confidence)
        changes.append("upgraded to verified")
    if incoming.ttl_expires_at and (
        existing.ttl_expires_at is None or incoming.ttl_expires_at > existing.ttl_expires_at
    ):
        update["ttl_expires_at"] = incoming.ttl_expires_at
        changes.append("lifetime extended")
    if incoming.tier < existing.tier:
        update["tier"] = incoming.tier
        changes.append("source tier improved")
    if not changes:
        return existing, ()
    return existing.model_copy(update=update), tuple(changes)
