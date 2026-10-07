"""The recall pipeline: metadata filter -> vector search -> re-rank -> annotate (PRD §24, §27).

``Recaller.search`` is the whole of T06's behaviour, in the order the specification gives:

1. **Metadata filter first.** The filter is pushed into the vector query, so only records that
   satisfy it are candidates (ticker, source type, date range, period, chunk type, verified-only;
   superseded records excluded unless asked for).
2. **Vector search** for ``max(min_candidates, top_k x candidate_multiplier)`` candidates by cosine.
3. **Thresholds.** Candidates below ``min_similarity`` are dropped - relevance is not rescued by
  tier
   or recency - and records past their TTL are withheld if their source type is *hard-stale* (news).
4. **Re-rank** with ``0.5 sim + 0.25 tier + 0.25 recency``; if a cross-encoder is configured and
  loads, it rescores the head of the list first (:mod:`memory.rerank`).
5. **Annotate.** Every hit says how old it is, whether it is past its TTL, and what its stored
   confidence has decayed to.

When the strict recall is empty the **fallback chain** runs (Blueprint T06): drop filters one at a
time in the configured order (never the ticker, never ``verified_only``), then a BM25 keyword search
over the
stored text, then an explicit empty result that says what the store holds. Every step is named on
the result, so a degraded recall is never presented as a clean one.
"""

from __future__ import annotations

from datetime import datetime

from ara.clock import Clock
from ara.models.enums import DocType
from ara.models.memory import MemoryRecord
from ara.models.recall import MemoryFilter, RecallHit, RecallResult
from memory.bm25 import Bm25Index
from memory.embeddings import Embedder
from memory.policy import MemoryPolicy
from memory.rerank import Reranker, RerankError, combine, confidence_decay, recency
from memory.structured_store import StructuredStore
from memory.vector_store import VectorMatch, VectorStore

__all__ = ["Recaller", "annotate"]

_FILTER_FIELDS = ("date_from", "date_to", "fiscal_label", "chunk_type", "source_type")


def annotate(
    record: MemoryRecord, now: datetime, policy: MemoryPolicy
) -> tuple[float, bool, str | None, float]:
    """Return ``(age_days, stale, staleness_note, effective_confidence)`` for a record."""
    age = max(0.0, (now - record.date).total_seconds() / 86400.0)
    stale = record.is_stale(now)
    note = None
    if stale and record.ttl_expires_at is not None:
        over = (now - record.ttl_expires_at).total_seconds() / 86400.0
        note = (
            f"past its {record.source_type.value} lifetime by {over:.0f} days "
            f"(expired {record.ttl_expires_at.date()}); treat as historical context"
        )
    half_life = (
        policy.half_life_days(record.source_type.value) * policy.confidence_half_life_multiple
    )
    return age, stale, note, confidence_decay(record.confidence, age, half_life)


class Recaller:
    """Recall over a vector store and a structured store.

    Args:
        store: Vector store (prose chunks).
        structured: Structured store (statement records), or ``None`` when there is none.
        embedder: Embeds the query; its name and dimension are reported on the result.
        policy: Weights, thresholds, fallback order.
        clock: Injected time source.
        reranker: Optional cross-encoder.
    """

    def __init__(
        self,
        store: VectorStore,
        structured: StructuredStore | None,
        embedder: Embedder,
        policy: MemoryPolicy,
        clock: Clock,
        reranker: Reranker | None = None,
    ) -> None:
        self._store = store
        self._structured = structured
        self._embedder = embedder
        self._policy = policy
        self._clock = clock
        self._reranker = reranker

    # ------------------------------------------------------------------ public
    async def search(
        self,
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        """Run the recall pipeline and its fallback chain."""
        f = memory_filter or MemoryFilter()
        structured_types = {DocType.FINANCIAL_STATEMENT, DocType.XBRL_FACTS}
        if self._structured is not None and f.source_type in structured_types:
            return await self._metadata_route(query, top_k, f)
        vector = await self._embedder.embed_query(query)
        size = await self._store.count()
        base = {
            "query": query,
            "embedder": self._store.embedder_name,
            "dimension": self._store.dimension,
            "store_size": size,
        }
        if size == 0:
            return RecallResult.model_validate(
                {
                    **base,
                    "hits": (),
                    "strategy": "empty",
                    "disclosures": ("semantic memory is empty",),
                }
            )
        notes: list[str] = []
        reranker_used: str | None = None
        current = f
        relaxed: list[str] = []
        for step in range(len(self._policy.retrieval.relax_order) + 1):
            hits, considered, hard_stale, used = await self._vector_pass(
                vector, query, top_k, current, include_embedding, notes
            )
            reranker_used = used or reranker_used
            if hits:
                strategy = "relaxed_filters" if relaxed else "vector"
                if relaxed:
                    notes.append(
                        "no record matched the strict filter; dropped "
                        + ", ".join(relaxed)
                        + " (ticker and verified_only are never dropped)"
                    )
                return self._result(
                    base,
                    hits,
                    strategy,
                    tuple(relaxed),
                    reranker_used,
                    considered,
                    hard_stale,
                    notes,
                )
            if step == len(self._policy.retrieval.relax_order):
                break
            field = self._policy.retrieval.relax_order[step]
            if field in _FILTER_FIELDS and getattr(current, field) is not None:
                current = current.model_copy(update={field: None})
                relaxed.append(field)
        if self._policy.retrieval.keyword_fallback:
            hits, hard_stale = await self._keyword_pass(query, top_k, current)
            if hits:
                notes.append(
                    "the vector search found nothing relevant; these are keyword (BM25) "
                    "matches over the stored text, scored on word overlap, not meaning"
                )
                return self._result(
                    base, hits, "keyword", tuple(relaxed), reranker_used, 0, hard_stale, notes
                )
        filt = ", ".join(
            f"{k}={v}" for k, v in f.model_dump(exclude_defaults=True, mode="json").items()
        )
        notes.append(
            f"no stored record answers this (store holds {size} records"
            + (f"; filter: {filt}" if filt else "")
            + ")"
        )
        return RecallResult.model_validate(
            {
                **base,
                "hits": (),
                "strategy": "empty",
                "relaxed": tuple(relaxed),
                "reranker": reranker_used,
                "disclosures": tuple(notes),
            }
        )

    # ------------------------------------------------------------------ passes
    async def _vector_pass(
        self,
        vector: list[float],
        query: str,
        top_k: int,
        f: MemoryFilter,
        include_embedding: bool,
        notes: list[str],
    ) -> tuple[list[RecallHit], int, int, str | None]:
        r = self._policy.retrieval
        n = max(r.min_candidates, top_k * r.candidate_multiplier)
        floor = self._policy.min_similarity_for(self._store.embedder_name)
        matches = await self._store.query(vector, n, f, include_embeddings=include_embedding)
        now = self._clock.now()
        kept: list[VectorMatch] = []
        hard_stale = 0
        for m in matches:
            if self._is_hard_stale(m.record, now):
                hard_stale += 1
            elif m.similarity >= floor:
                kept.append(m)
        similarities = {m.record.id: m.similarity for m in kept}
        used: str | None = None
        if self._reranker is not None and r.reranker.enabled and kept:
            head = kept[: r.reranker.pool]
            try:
                scores = await self._reranker.score(query, [m.record.content for m in head])
                similarities.update({m.record.id: s for m, s in zip(head, scores, strict=True)})
                used = self._reranker.name
            except RerankError as exc:
                notes.append(
                    f"cross-encoder unavailable ({exc.message}); ranked by weighted cosine"
                )
        hits = [
            self._hit(m.record, similarities[m.record.id], m.similarity, "vector", now, m.embedding)
            for m in kept
        ]
        hits.sort(key=lambda h: (-h.rerank_score, -(h.similarity or 0.0), h.record.id))
        return hits[:top_k], len(matches), hard_stale, used

    async def _keyword_pass(
        self, query: str, top_k: int, f: MemoryFilter
    ) -> tuple[list[RecallHit], int]:
        records = await self._store.list_records(f)
        now = self._clock.now()
        live = [r for r in records if not self._is_hard_stale(r, now)]
        hard_stale = len(records) - len(live)
        if not live:
            return [], hard_stale
        scores = Bm25Index([r.content for r in live]).scores(query)
        top = max(scores) if scores else 0.0
        if top <= 0.0:
            return [], hard_stale
        hits = [
            self._hit(r, s / top, None, "keyword", now, None)
            for r, s in zip(live, scores, strict=True)
            if s > 0.0
        ]
        hits.sort(key=lambda h: (-h.rerank_score, h.record.id))
        return hits[:top_k], hard_stale

    async def _metadata_route(self, query: str, top_k: int, f: MemoryFilter) -> RecallResult:
        if self._structured is None:  # pragma: no cover - the caller checks
            return RecallResult(
                query=query,
                hits=(),
                strategy="empty",
                embedder=self._store.embedder_name,
                dimension=self._store.dimension,
            )
        records = await self._structured.query(f, limit=top_k)
        now = self._clock.now()
        hits = [self._hit(r, 1.0, None, "metadata", now, None) for r in records]
        size = await self._structured.count()
        notes = (
            ("structured statement records are retrieved by metadata, not similarity",)
            if hits
            else (f"no structured statement record matches (the structured store holds {size})",)
        )
        return RecallResult(
            query=query,
            hits=tuple(hits),
            strategy="metadata" if hits else "empty",
            embedder=self._store.embedder_name,
            dimension=self._store.dimension,
            store_size=size,
            disclosures=notes,
        )

    # ------------------------------------------------------------------ helpers
    def _is_hard_stale(self, record: MemoryRecord, now: datetime) -> bool:
        return record.source_type.value in self._policy.hard_stale and record.is_stale(now)

    def _hit(
        self,
        record: MemoryRecord,
        similarity_term: float,
        cosine: float | None,
        match: str,
        now: datetime,
        embedding: tuple[float, ...] | None,
    ) -> RecallHit:
        age, stale, note, effective = annotate(record, now, self._policy)
        w = self._policy.retrieval.weights
        score, parts = combine(
            similarity_term,
            self._policy.tier_weight(record.tier),
            recency(age, self._policy.half_life_days(record.source_type.value)),
            (w.similarity, w.tier, w.recency),
        )
        return RecallHit.model_validate(
            {
                "record": record,
                "similarity": cosine,
                "rerank_score": score,
                "parts": parts,
                "match": match,
                "age_days": age,
                "stale": stale,
                "staleness_note": note,
                "effective_confidence": effective,
                "embedding": embedding,
            }
        )

    def _result(
        self,
        base: dict[str, object],
        hits: list[RecallHit],
        strategy: str,
        relaxed: tuple[str, ...],
        reranker: str | None,
        considered: int,
        hard_stale: int,
        notes: list[str],
    ) -> RecallResult:
        if hits and all(h.stale for h in hits):
            notes.append(f"all {len(hits)} recalled records are past their lifetime (stale)")
        unverified = sum(1 for h in hits if not h.record.verified)
        if unverified:
            notes.append(
                f"{unverified} of {len(hits)} recalled records are unverified "
                "(confidence-tagged only)"
            )
        if hard_stale:
            notes.append(f"{hard_stale} expired news/web record(s) were withheld (hard-stale)")
        return RecallResult.model_validate(
            {
                **base,
                "hits": hits,
                "strategy": strategy,
                "relaxed": relaxed,
                "reranker": reranker,
                "candidates_considered": considered,
                "excluded_hard_stale": hard_stale,
                "disclosures": tuple(notes),
            }
        )
