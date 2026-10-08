"""Episodic memory: a SQLite store of research episodes and the lessons derived from them.

PRD §25, Blueprint §7, MEM-003. Semantic memory answers "what do we know about X"; this store
answers "how did we research things like this, and what broke". Different object (a procedure),
different key (a query signature), different consumer (the planner), different test of
correctness (utility, not truth).

* **Write** - :meth:`EpisodicStore.record_episode` at the end of a run, and
  :meth:`~EpisodicStore.record_event` / :meth:`~EpisodicStore.record_calls` the moment a notable
  event (breaker trip, fallback success) happens. Writing an episode re-derives the lessons of its
  query type from every stored episode of that type (idempotent: the same episodes give the same
  lessons), then compacts if the store has grown past the threshold.
* **Read** - :meth:`~EpisodicStore.strategy_hints` ranks the applicable lessons for a request;
  :meth:`~EpisodicStore.similar_episodes` finds past runs by signature (exact type filter, then
  similarity of the signature embedding when an embedder is configured, else structural).

All of it is retained: an episode is never deleted, a compacted lesson is flagged, not removed.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ara.clock import Clock, SystemClock
from ara.errors import MemoryStoreError
from ara.models.evidence import ToolCallRecord
from ara.models.memory import Episode, QuerySignature
from ara.models.planning import QueryProfile
from memory.embeddings import Embedder, EmbeddingError
from memory.episodic_hints import (
    cosine,
    rank_lessons,
    signature_from_profile,
    structural_similarity,
)
from memory.episodic_lessons import EventIndex, extract_lessons, generalise
from memory.episodic_models import ANY_TYPE, Lesson, NotableEvent, RankedHint, signature_text
from memory.episodic_policy import EpisodicPolicy
from memory.episodic_trace import events_from_calls

__all__ = ["EpisodicStore"]

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS episodes ("
    "episode_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, query_type TEXT NOT NULL, "
    "recorded_ts REAL NOT NULL, sig_vec TEXT, embedder TEXT, episode_json TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS episodes_type ON episodes(query_type)",
    "CREATE TABLE IF NOT EXISTS events ("
    "session_id TEXT NOT NULL, tool TEXT NOT NULL, kind TEXT NOT NULL, at_ts REAL NOT NULL, "
    "event_json TEXT NOT NULL, PRIMARY KEY (session_id, tool, kind, at_ts))",
    "CREATE TABLE IF NOT EXISTS lessons ("
    "lesson_id TEXT PRIMARY KEY, query_type TEXT NOT NULL, derived INTEGER NOT NULL, "
    "compacted_into TEXT, lesson_json TEXT NOT NULL)",
)


class EpisodicStore:
    """SQLite-backed episodic memory.

    Args:
        path: Database file, or ``None`` for an in-memory database (tests).
        policy: Lesson thresholds, compaction and ranking (``config/episodic.yaml``).
        embedder: Embeds signature texts for similarity; ``None`` uses structural similarity only.
        clock: Injected time source.
    """

    def __init__(
        self,
        path: Path | None,
        policy: EpisodicPolicy,
        *,
        embedder: Embedder | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._policy = policy
        self._embedder = embedder
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(
            ":memory:" if path is None else str(path), check_same_thread=False
        )
        with self._lock:
            for statement in _SCHEMA:
                self._db.execute(statement)
            self._db.commit()

    def close(self) -> None:
        """Close the database."""
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ write
    async def record_episode(self, episode: Episode) -> list[Lesson]:
        """Store a finished run, re-derive the lessons of its type, and compact if due.

        Returns the lessons now held for the episode's query type. Recording an episode id twice
        replaces it, so a retried write cannot double a lesson's support.
        """
        sig = episode.query_signature
        vector: list[float] | None = None
        if self._embedder is not None:
            try:
                vector = (await self._embedder.embed_documents([signature_text(sig)]))[0]
            except EmbeddingError:
                vector = None  # the episode is still stored; it matches structurally
        self._exec(
            "INSERT OR REPLACE INTO episodes VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                episode.episode_id,
                episode.session_id,
                sig.query_type,
                episode.recorded_at.timestamp(),
                None if vector is None else json.dumps(vector),
                None if vector is None or self._embedder is None else self._embedder.model_name,
                episode.model_dump_json(),
            ),
        )
        return self._rederive(sig.query_type)

    async def record_event(self, event: NotableEvent) -> None:
        """Persist a notable event immediately (a later episode's lessons count it)."""
        self._exec(
            "INSERT OR IGNORE INTO events VALUES (?, ?, ?, ?, ?)",
            (
                event.session_id,
                event.tool,
                event.kind,
                event.at.timestamp(),
                event.model_dump_json(),
            ),
        )

    async def record_calls(
        self, session_id: str, calls: Sequence[ToolCallRecord]
    ) -> list[NotableEvent]:
        """Persist the notable events found in a trace; return them."""
        events = events_from_calls(session_id, calls)
        for event in events:
            await self.record_event(event)
        return events

    # ------------------------------------------------------------------ read
    def get_episode(self, episode_id: str) -> Episode | None:
        """Return one episode, or ``None``."""
        rows = self._query("SELECT episode_json FROM episodes WHERE episode_id = ?", (episode_id,))
        return Episode.model_validate_json(rows[0][0]) if rows else None

    def episodes(self, query_type: str | None = None) -> list[Episode]:
        """Return stored episodes (optionally of one query type), oldest first."""
        if query_type is None:
            rows = self._query("SELECT episode_json FROM episodes ORDER BY recorded_ts, episode_id")
        else:
            rows = self._query(
                "SELECT episode_json FROM episodes WHERE query_type = ? "
                "ORDER BY recorded_ts, episode_id",
                (query_type,),
            )
        return [Episode.model_validate_json(r[0]) for r in rows]

    def count(self) -> int:
        """Return the number of stored episodes."""
        return int(self._query("SELECT COUNT(*) FROM episodes")[0][0])

    def events(self, session_id: str | None = None) -> list[NotableEvent]:
        """Return stored notable events (optionally of one session), oldest first."""
        sql = "SELECT event_json FROM events"
        params: tuple[Any, ...] = ()
        if session_id is not None:
            sql, params = sql + " WHERE session_id = ?", (session_id,)
        return [
            NotableEvent.model_validate_json(r[0])
            for r in self._query(sql + " ORDER BY at_ts", params)
        ]

    def lessons(
        self, query_type: str | None = None, *, include_compacted: bool = False
    ) -> list[Lesson]:
        """Return stored lessons, by id (compacted ones only when asked for)."""
        sql = "SELECT lesson_json, compacted_into FROM lessons WHERE 1=1"
        params: list[Any] = []
        if query_type is not None:
            sql += " AND query_type = ?"
            params.append(query_type)
        if not include_compacted:
            sql += " AND compacted_into IS NULL"
        rows = self._query(sql + " ORDER BY lesson_id", tuple(params))
        return [
            Lesson.model_validate_json(r[0]).model_copy(update={"compacted_into": r[1]})
            for r in rows
        ]

    async def similar_episodes(
        self, sig: QuerySignature, k: int = 5, *, same_type_only: bool = True
    ) -> list[tuple[Episode, float]]:
        """Return the ``k`` past runs closest to a signature, best first.

        The query type is an exact filter (unless ``same_type_only`` is off); within it,
        similarity is structural, blended with the signature-embedding cosine when both sides have
        a vector from the same embedder.
        """
        query_vec = await self._embed_query(sig)
        out: list[tuple[Episode, float]] = []
        for ep, vec in self._episode_rows(sig.query_type if same_type_only else None):
            out.append((ep, self._similarity(sig, ep.query_signature, query_vec, vec)))
        out.sort(key=lambda p: (-p[1], p[0].episode_id))
        return out[:k]

    async def strategy_hints(
        self, profile: QueryProfile, *, top_k: int | None = None
    ) -> list[RankedHint]:
        """Return ranked hints for a request: lessons of its query type and derived ones.

        Each hint carries its support, similarity to this request, and recency; the planner
        applies them with :func:`~memory.episodic_hints.order_candidates`.
        """
        sig = signature_from_profile(profile)
        applicable = [
            *self.lessons(sig.query_type),
            *self.lessons(ANY_TYPE),
        ]
        if not applicable:
            return []
        wanted = {i for lesson in applicable for i in lesson.episode_ids}
        info = {
            ep.episode_id: (ep.query_signature, vec)
            for ep, vec in self._episode_rows(None)
            if ep.episode_id in wanted
        }
        return rank_lessons(
            applicable,
            sig,
            await self._embed_query(sig),
            info,
            self._clock.now(),
            self._policy.ranking,
            top_k,
        )

    # ------------------------------------------------------------------ lessons
    def _rederive(self, query_type: str) -> list[Lesson]:
        episodes = self.episodes(query_type)
        events: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
        for event in self.events():
            events[event.session_id][event.tool].add(event.kind)
        index: EventIndex = {
            s: {t: frozenset(k) for t, k in tools.items()} for s, tools in events.items()
        }
        fresh = extract_lessons(episodes, query_type, index, self._policy.lessons)
        with self._lock:
            self._db.execute("DELETE FROM lessons WHERE query_type = ?", (query_type,))
            for lesson in fresh:
                self._put_lesson(lesson)
            self._db.commit()
        self._compact()
        return self.lessons(query_type, include_compacted=True)

    def _compact(self) -> None:
        """Rebuild the derived lessons (and the compacted flags) from the per-type ones."""
        with self._lock:
            self._db.execute("DELETE FROM lessons WHERE derived = 1")
            self._db.execute("UPDATE lessons SET compacted_into = NULL")
            self._db.commit()
        if self.count() < self._policy.compaction.after_episodes:
            return
        per_type = self.lessons(include_compacted=True)
        derived = generalise(per_type, self._policy.compaction)
        with self._lock:
            for rule in derived:
                self._put_lesson(rule)
                members = [m for m in per_type if m.rule == rule.rule and m.tool == rule.tool]
                for m in members:
                    self._db.execute(
                        "UPDATE lessons SET compacted_into = ? WHERE lesson_id = ?",
                        (rule.lesson_id, m.lesson_id),
                    )
            self._db.commit()

    def _put_lesson(self, lesson: Lesson) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO lessons VALUES (?, ?, ?, ?, ?)",
            (
                lesson.lesson_id,
                lesson.query_type,
                int(lesson.derived),
                lesson.compacted_into,
                lesson.model_dump_json(),
            ),
        )

    # ------------------------------------------------------------------ helpers
    def _exec(self, sql: str, params: tuple[Any, ...]) -> None:
        try:
            with self._lock:
                self._db.execute(sql, params)
                self._db.commit()
        except sqlite3.Error as exc:
            raise MemoryStoreError(f"episodic store write failed: {exc}") from exc

    def _query(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        try:
            with self._lock:
                return [tuple(r) for r in self._db.execute(sql, params).fetchall()]
        except sqlite3.Error as exc:
            raise MemoryStoreError(f"episodic store read failed: {exc}") from exc

    def _episode_rows(self, query_type: str | None) -> list[tuple[Episode, list[float] | None]]:
        name = None if self._embedder is None else self._embedder.model_name
        sql = "SELECT episode_json, sig_vec, embedder FROM episodes"
        params: tuple[Any, ...] = ()
        if query_type is not None:
            sql, params = sql + " WHERE query_type = ?", (query_type,)
        out: list[tuple[Episode, list[float] | None]] = []
        for raw, vec, embedder in self._query(sql + " ORDER BY recorded_ts, episode_id", params):
            usable = vec is not None and embedder == name
            out.append((Episode.model_validate_json(raw), json.loads(vec) if usable else None))
        return out

    async def _embed_query(self, sig: QuerySignature) -> list[float] | None:
        if self._embedder is None:
            return None
        try:
            return await self._embedder.embed_query(signature_text(sig))
        except EmbeddingError:
            return None

    def _similarity(
        self,
        a: QuerySignature,
        b: QuerySignature,
        va: list[float] | None,
        vb: list[float] | None,
    ) -> float:
        sim = structural_similarity(a, b)
        if va is not None and vb is not None:
            share = self._policy.ranking.embedding_share
            sim = (1.0 - share) * sim + share * max(0.0, cosine(va, vb))
        return min(1.0, sim)
