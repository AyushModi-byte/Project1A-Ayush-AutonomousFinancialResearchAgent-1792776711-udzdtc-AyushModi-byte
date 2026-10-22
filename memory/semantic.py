"""Semantic (long-term) memory: the write path and the service T06/T07 call (PRD §24, Blueprint §7).

:class:`SemanticMemory` composes the vector store, the structured store, the embedder, the
write-ahead queue and :class:`~memory.recall.Recaller`, and implements
:class:`~ara.memory_api.SemanticMemoryAPI`.

**Write policy** (PRD §24), in the order it is applied to one write:

1. *Exact duplicate* - the same content hash. Nothing is written twice; the stored record is only
   *upgraded* if the new sighting is better (unverified -> verified, longer lifetime, better tier),
   else the write is ``skipped``.
2. *Supersede* - an explicit ``supersedes_id``, or the same ``chunk_key`` from a different
   filing: the new record is created, the old one is kept but flagged ``superseded_by_id`` and
   drops out of recall (a restatement). The same key from the *same* filing updates in place.
3. *Near duplicate* - cosine at least 0.95 to a live record of the same ticker, source type and
   chunk type: the stored record is **updated** (newer text replaces older; an older
   near-duplicate is skipped) rather than a second record created.
4. Otherwise a new record is ``created``.

Statements (``financial_statement``, ``xbrl_companyfacts``) are not embedded: they go to the
structured store and the same dedupe/supersede rules apply by hash and key.

A store failure is retried once, then the write is appended to the **write-ahead JSONL queue** and
reported ``queued``; :meth:`SemanticMemory.replay_queue` (also tried at the start of each write)
re-submits it, and dedupe by content hash makes a replay of a write that did land harmless.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from typing import NamedTuple

from ara.clock import Clock, SystemClock
from ara.errors import MemoryStoreError, SchemaValidationError
from ara.ids import content_hash
from ara.models.enums import DocType
from ara.models.memory import MemoryRecord
from ara.models.recall import MemoryFilter, RecallResult, StoreMetadata, StoreOutcome
from memory.chunking import ChunkSpec
from memory.embeddings import (
    Embedder,
    EmbeddingError,
    SentenceTransformerEmbedder,
    SentenceTransformerLike,
)
from memory.policy import MemoryPolicy
from memory.recall import Recaller
from memory.rerank import Reranker
from memory.structured_store import StructuredStore
from memory.vector_store import VectorStore
from memory.write_policy import (
    build_record,
    is_restatement,
    merge_exact_duplicate,
    record_id_for,
)
from memory.write_queue import WriteQueue

__all__ = ["STRUCTURED_TYPES", "SemanticMemory", "VerifyOutcome", "build_embedder"]

#: Source types stored as structured JSON and retrieved by metadata, never embedded (PRD §28).
STRUCTURED_TYPES = frozenset({DocType.FINANCIAL_STATEMENT, DocType.XBRL_FACTS})


def build_embedder(
    model_name: str,
    policy: MemoryPolicy,
    *,
    loader: Callable[[str], SentenceTransformerLike] | None = None,
) -> SentenceTransformerEmbedder:
    """Build the local embedder for ``model_name`` with the prefixes the policy lists for it."""
    query_prefix, doc_prefix = policy.prefixes_for(model_name)
    return SentenceTransformerEmbedder(
        model_name, loader=loader, query_prefix=query_prefix, doc_prefix=doc_prefix
    )


class VerifyOutcome(NamedTuple):
    """Which record ids a verification pass upgraded, found already verified, or did not find."""

    changed: tuple[str, ...]
    already_verified: tuple[str, ...]
    missing: tuple[str, ...]


class SemanticMemory:
    """Persistent semantic memory over a vector store and a structured store.

    Args:
        store: The vector store (prose chunks).
        embedder: Embedder; must be the one the store was built with (the store enforces it).
        policy: Write and retrieval policy.
        structured: Structured store for statements; ``None`` disables the statement route.
        reranker: Optional cross-encoder for recall.
        queue: Write-ahead queue; ``None`` disables queueing, so a failed write raises.
        clock: Injected time source.
        session_id: Default ``researcher_session`` for writes that do not state one.
    """

    def __init__(
        self,
        store: VectorStore,
        embedder: Embedder,
        policy: MemoryPolicy,
        *,
        structured: StructuredStore | None = None,
        reranker: Reranker | None = None,
        queue: WriteQueue | None = None,
        clock: Clock | None = None,
        session_id: str | None = None,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._policy = policy
        self._structured = structured
        self._queue = queue
        self._clock = clock or SystemClock()
        self._session = session_id
        self._recaller = Recaller(
            store, structured, embedder, policy, self._clock, reranker=reranker
        )
        self._replaying = False
        self._write_lock = asyncio.Lock()

    @property
    def policy(self) -> MemoryPolicy:
        """The write and retrieval policy this memory runs under."""
        return self._policy

    # ------------------------------------------------------------------ recall
    async def search(
        self,
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        """Recall ranked records (see :class:`~memory.recall.Recaller`)."""
        return await self._recaller.search(
            query, top_k=top_k, memory_filter=memory_filter, include_embedding=include_embedding
        )

    async def list_records(
        self, memory_filter: MemoryFilter | None = None, limit: int = 5000
    ) -> list[MemoryRecord]:
        """Return the stored records that satisfy ``memory_filter`` (for scoping, not ranking)."""
        return await self._store.list_records(memory_filter, limit)

    # ------------------------------------------------------------------ write
    async def store(self, content: str, metadata: StoreMetadata) -> StoreOutcome:
        """Persist one finding under the write policy; queue it if the store is unavailable."""
        await self._opportunistic_replay()
        return await self._guarded_write(content, metadata, vector=None)

    async def ingest(self, chunks: Sequence[ChunkSpec], base: StoreMetadata) -> list[StoreOutcome]:
        """Write a document's chunks, embedding the prose ones in a single batch.

        Args:
            chunks: Output of a chunker (:mod:`memory.chunking`).
            base: Metadata shared by every chunk; each chunk adds its own ``chunk_type`` and
                ``chunk_key``.
        """
        await self._opportunistic_replay()
        prose = [c for c in chunks if not c.structured]
        vectors: dict[int, list[float]] = {}
        if prose:
            try:
                embedded = await self._embedder.embed_documents([c.text for c in prose])
                vectors = {id(c): v for c, v in zip(prose, embedded, strict=True)}
            except EmbeddingError:
                vectors = {}  # each write falls back to its own embed, retry and queue path
        out: list[StoreOutcome] = []
        for chunk in chunks:
            meta = base.model_copy(
                update={"chunk_type": chunk.chunk_type, "chunk_key": chunk.chunk_key}
            )
            out.append(await self._guarded_write(chunk.text, meta, vector=vectors.get(id(chunk))))
        return out

    async def mark_verified(
        self, record_ids: Sequence[str], confidence: float | None = None
    ) -> int:
        """Upgrade records to ``verified=True`` after the verification pass (Blueprint §7).

        Returns how many records changed; an id that does not exist is ignored.
        """
        outcome = await self.verify_records(dict.fromkeys(record_ids, confidence))
        return len(outcome.changed)

    async def verify_records(self, updates: Mapping[str, float | None]) -> VerifyOutcome:
        """Upgrade records to ``verified=True``, each with its own confidence (``None``: keep it).

        Looks in the vector store and, for statement records, the structured store. Records already
        verified are left alone, so a later, weaker verdict cannot lower a stored confidence.
        """
        found: dict[str, tuple[MemoryRecord, bool]] = {
            r.id: (r, False) for r in await self._store.get(list(updates))
        }
        if self._structured is not None:
            for record_id in updates:
                if record_id not in found:
                    kept = await self._structured.get(record_id)
                    if kept is not None:
                        found[record_id] = (kept, True)
        changed: list[str] = []
        already: list[str] = []
        missing: list[str] = []
        for record_id, confidence in updates.items():
            entry = found.get(record_id)
            if entry is None:
                missing.append(record_id)
                continue
            record, in_structured = entry
            if record.verified:
                already.append(record_id)
                continue
            update: dict[str, object] = {"verified": True}
            if confidence is not None:
                update["confidence"] = confidence
            upgraded = record.model_copy(update=update)
            if in_structured and self._structured is not None:
                await self._structured.put(upgraded)
            else:
                await self._store.update_record(upgraded)
            changed.append(record_id)
        return VerifyOutcome(tuple(changed), tuple(already), tuple(missing))

    async def replay_queue(self) -> int:
        """Re-submit queued writes; return how many were written or recognised as duplicates."""
        if self._queue is None or self._replaying:
            return 0
        pending = self._queue.drain()
        if not pending:
            return 0
        self._replaying = True
        remaining: list[dict[str, object]] = []
        done = 0
        try:
            for entry in pending:
                try:
                    meta = StoreMetadata.model_validate(entry["metadata"])
                    outcome = await self._write(str(entry["content"]), meta, vector=None)
                except (MemoryStoreError, EmbeddingError):
                    remaining.append(entry)
                except (SchemaValidationError, ValueError, KeyError):
                    continue  # a malformed entry can never succeed; dropping it unblocks the rest
                else:
                    done += 1 if outcome.status != "queued" else 0
        finally:
            self._replaying = False
            self._queue.replace(remaining)
        return done

    # ------------------------------------------------------------------ internals
    async def _opportunistic_replay(self) -> None:
        if self._queue is not None and self._queue.path.exists():
            try:
                await self.replay_queue()
            except (MemoryStoreError, EmbeddingError):
                return  # the store is still unavailable; this write will queue too

    async def _guarded_write(
        self, content: str, metadata: StoreMetadata, *, vector: list[float] | None
    ) -> StoreOutcome:
        attempts = 1 + self._policy.write.retries
        failure: Exception | None = None
        for _ in range(attempts):
            try:
                return await self._write(content, metadata, vector=vector)
            except (MemoryStoreError, EmbeddingError) as exc:
                failure = exc
                vector = None
        if failure is None:  # pragma: no cover - attempts >= 1 guarantees one failure here
            raise MemoryStoreError("a write failed without an error")
        if self._queue is None:
            raise failure
        self._queue.append(
            {
                "content": content,
                "metadata": metadata.model_dump(mode="json"),
                "queued_at": self._clock.now().isoformat(),
                "error": f"{type(failure).__name__}: {failure}"[:300],
            }
        )
        return StoreOutcome(
            record_id=record_id_for(content_hash(content)),
            status="queued",
            reason=f"the store was unavailable ({type(failure).__name__}); the write is in the "
            "write-ahead queue and will be replayed",
        )

    def _record(
        self, content: str, metadata: StoreMetadata, now: datetime, **kw: str | None
    ) -> MemoryRecord:
        return build_record(
            content, metadata, policy=self._policy, now=now, default_session=self._session, **kw
        )

    async def _write(
        self, content: str, metadata: StoreMetadata, *, vector: list[float] | None
    ) -> StoreOutcome:
        """Write one finding, one writer at a time.

        The duplicate check and the insert straddle awaits (store reads, embedding), so writers of
        the same passage that overlapped each found nothing and each reported ``created`` (P50).
        """
        async with self._write_lock:
            return await self._write_locked(content, metadata, vector=vector)

    async def _write_locked(
        self, content: str, metadata: StoreMetadata, *, vector: list[float] | None
    ) -> StoreOutcome:
        now = self._clock.now()
        if metadata.source_type in STRUCTURED_TYPES:
            return await self._write_structured(content, metadata, now)
        record = self._record(content, metadata, now)
        existing = await self._store.find_by_hash(record.content_hash)
        if existing is not None:
            return await self._merge_exact(existing, record)
        vec = (
            vector
            if vector is not None
            else (await self._embedder.embed_documents([record.content]))[0]
        )
        if metadata.supersedes_id:
            olds = await self._store.get([metadata.supersedes_id])
            if not olds:
                raise SchemaValidationError(
                    f"supersedes_id {metadata.supersedes_id!r} names no stored record",
                    context={"field": "supersedes_id"},
                )
            return await self._supersede(olds, record, vec)
        in_place: MemoryRecord | None = None
        if record.chunk_key:
            keyed = await self._store.find_by_chunk_key(record.chunk_key)
            restated = [o for o in keyed if is_restatement(o, record)]
            if restated:
                return await self._supersede(restated, record, vec)
            in_place = keyed[0] if keyed else None
        if in_place is not None:
            return await self._replace(
                in_place, record, vec, "the same passage from the same filing"
            )
        return await self._near_duplicate_or_create(record, vec)

    async def _merge_exact(self, existing: MemoryRecord, record: MemoryRecord) -> StoreOutcome:
        if existing.superseded_by_id:
            return StoreOutcome(
                record_id=existing.id,
                status="skipped",
                reason="identical content exists but was superseded by "
                f"{existing.superseded_by_id}",
            )
        merged, changes = merge_exact_duplicate(existing, record)
        if not changes:
            return StoreOutcome(
                record_id=existing.id, status="skipped", reason="identical content already stored"
            )
        await self._store.update_record(merged)
        return StoreOutcome(
            record_id=existing.id,
            status="updated",
            reason="identical content already stored; " + ", ".join(changes),
        )

    async def _supersede(
        self, olds: list[MemoryRecord], record: MemoryRecord, vec: list[float]
    ) -> StoreOutcome:
        new = record.model_copy(update={"supersedes_id": olds[0].id})
        await self._store.upsert(new, vec)
        for old in olds:
            await self._store.update_record(old.model_copy(update={"superseded_by_id": new.id}))
        return StoreOutcome(
            record_id=new.id,
            status="created",
            reason="restates "
            + ", ".join(o.id for o in olds)
            + "; the older record is kept, flagged superseded and excluded from recall",
            superseded_ids=tuple(o.id for o in olds),
        )

    async def _replace(
        self, old: MemoryRecord, record: MemoryRecord, vec: list[float], why: str
    ) -> StoreOutcome:
        new = record.model_copy(update={"id": old.id, "created_at": old.created_at})
        await self._store.upsert(new, vec)
        return StoreOutcome(record_id=old.id, status="updated", reason=f"updated in place: {why}")

    async def _near_duplicate_or_create(
        self, record: MemoryRecord, vec: list[float]
    ) -> StoreOutcome:
        probe = MemoryFilter(ticker=record.ticker, source_type=record.source_type)
        neighbours = await self._store.query(
            vec, self._policy.write.near_duplicate_candidates, probe
        )
        for m in neighbours:
            same_kind = (
                m.record.ticker == record.ticker
                and m.record.source_type == record.source_type
                and m.record.chunk_type == record.chunk_type
            )
            if same_kind and m.similarity >= self._policy.write.near_duplicate_cosine:
                if record.date < m.record.date:
                    return StoreOutcome(
                        record_id=m.record.id,
                        status="skipped",
                        reason=f"a newer near-duplicate (cosine {m.similarity:.3f}) is "
                        "already stored",
                        near_duplicate_of=m.record.id,
                        similarity=m.similarity,
                    )
                out = await self._replace(
                    m.record, record, vec, f"near-duplicate (cosine {m.similarity:.3f})"
                )
                return out.model_copy(
                    update={"near_duplicate_of": m.record.id, "similarity": m.similarity}
                )
        await self._store.upsert(record, vec)
        return StoreOutcome(record_id=record.id, status="created", reason="new record")

    # ------------------------------------------------------------------ structured
    async def _write_structured(
        self, content: str, metadata: StoreMetadata, now: datetime
    ) -> StoreOutcome:
        if self._structured is None:
            raise SchemaValidationError(
                "this memory has no structured store, so a statement record cannot be kept",
                context={"source_type": metadata.source_type.value},
            )
        try:
            canonical = json.dumps(json.loads(content), sort_keys=True, ensure_ascii=False)
        except ValueError as exc:
            raise SchemaValidationError(
                "a statement record must be a JSON object (statements are structured, not prose)",
                context={"source_type": metadata.source_type.value},
            ) from exc
        record = self._record(canonical, metadata, now)
        existing = await self._structured.find_by_hash(record.content_hash)
        if existing is not None:
            merged, changes = merge_exact_duplicate(existing, record)
            if changes:
                await self._structured.put(merged)
                return StoreOutcome(
                    record_id=existing.id,
                    status="updated",
                    reason="identical statement; " + ", ".join(changes),
                )
            return StoreOutcome(
                record_id=existing.id, status="skipped", reason="identical statement already stored"
            )
        olds = [
            o
            for o in await self._structured.find_by_chunk_key(record.chunk_key or "")
            if record.chunk_key
        ]
        restated = [o for o in olds if is_restatement(o, record)]
        for old in restated:
            await self._structured.put(old.model_copy(update={"superseded_by_id": record.id}))
        if olds and not restated:
            await self._structured.put(
                record.model_copy(update={"id": olds[0].id, "created_at": olds[0].created_at})
            )
            return StoreOutcome(
                record_id=olds[0].id,
                status="updated",
                reason="updated in place: same period from the same filing",
            )
        await self._structured.put(record)
        return StoreOutcome(
            record_id=record.id,
            status="created",
            reason="new statement record"
            if not restated
            else "restated period; older record superseded",
            superseded_ids=tuple(o.id for o in restated),
        )
