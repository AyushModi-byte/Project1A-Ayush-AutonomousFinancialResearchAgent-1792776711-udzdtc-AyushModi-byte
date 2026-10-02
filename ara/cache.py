"""SQLite-backed TTL cache for tool results (PRD §21, §83; Blueprint §6 "Cache TTL").

The cache is a correctness feature before it is a performance one. On free tiers the binding
constraint is the quota, and the quickest way to exhaust Tavily's 1,000 monthly credits is to ask
the same question twice. Every tool call therefore looks here first, keyed on
``(tool, canonical args)`` — :func:`~ara.ids.args_fingerprint`, the same function the
circular-reasoning guard uses, so a repeat the guard would catch is a repeat the cache already
served.

**TTL is a property of the data, not of the cache.** An accepted filing never changes, so it is
held for thirty days; a news snapshot is stale within hours. The values live in
``config/ttl.yaml``, one per cache class, and a class mapped to ``null`` is never cached at all —
that is how local, deterministic operations (a calculation, a vector search) opt out, rather than
by every call site remembering not to cache.

**stale-if-error is opt-in and always flagged.** When a live call fails and the only remaining
answer is an expired entry, serving it beats failing the step — but only if the report says so.
:meth:`SqliteCache.get` will not return an expired entry unless the caller asks for one, and when
it does the entry comes back with :attr:`CacheEntry.stale` set, which the executor turns into a
disclosed confidence penalty (Blueprint §9 "stale data").

SQLite rather than a dict: the quota it protects is persistent, so the cache has to outlive the
process, and a development loop that re-runs a challenge should not re-spend yesterday's credits.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Final, Self

from pydantic import Field, field_validator

from ara.clock import Clock, SystemClock
from ara.config import TtlConfig
from ara.errors import CacheError
from ara.ids import args_fingerprint
from ara.models.base import AraModel

__all__ = ["CacheEntry", "SqliteCache", "cache_key"]

#: In-memory database name. Used by tests and by a dry run; the schema is identical.
MEMORY_DB: Final[str] = ":memory:"

_SCHEMA: Final[str] = """
CREATE TABLE IF NOT EXISTS cache_entries (
    key         TEXT PRIMARY KEY,
    tool        TEXT NOT NULL,
    cache_class TEXT,
    payload     TEXT NOT NULL,
    stored_at   TEXT NOT NULL,
    expires_at  TEXT
);
CREATE INDEX IF NOT EXISTS cache_entries_expiry ON cache_entries (expires_at);
CREATE INDEX IF NOT EXISTS cache_entries_tool ON cache_entries (tool);
"""


def cache_key(tool: str, args: Mapping[str, Any]) -> str:
    """Return the cache key for a call: ``(tool, canonical args)``.

    Delegates to :func:`~ara.ids.args_fingerprint` so that the cache key and the
    circular-reasoning fingerprint cannot drift apart — if they did, the guard would flag a repeat
    the cache had already served from a different key, or worse, miss one.
    """
    return args_fingerprint(tool, dict(args))


class CacheEntry(AraModel):
    """One stored tool payload and its lifetime.

    Args:
        key: Cache key, i.e. the call fingerprint.
        tool: Tool the payload came from, kept for targeted invalidation and for the hit-rate
            metrics.
        cache_class: TTL class from ``config/ttl.yaml`` that set the lifetime.
        payload: The cached value. A JSON object, because that is what survives a round trip
            through SQLite without a custom codec.
        stored_at: When it was written.
        expires_at: When it stops being fresh. ``None`` means it never expires, which only applies
            to classes deliberately configured that way.
        stale: Set on *retrieval*, not on storage: True when this entry was served past its expiry
            under stale-if-error. A stored entry always has it False.
    """

    key: str = Field(min_length=8, max_length=64)
    tool: str = Field(min_length=1, max_length=64)
    cache_class: str | None = Field(default=None, max_length=64)
    payload: dict[str, Any]
    stored_at: datetime
    expires_at: datetime | None = None
    stale: bool = False

    @field_validator("stored_at", "expires_at")
    @classmethod
    def _utc(cls, value: datetime | None) -> datetime | None:
        """Require aware UTC timestamps; a naive one makes expiry unanswerable."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("cache timestamps must be timezone-aware (ISO-8601 UTC)")
        return value.astimezone(UTC)

    def is_fresh(self, now: datetime) -> bool:
        """Return True when this entry has not expired as of ``now``."""
        return self.expires_at is None or now < self.expires_at

    def age_seconds(self, now: datetime) -> float:
        """Return how long ago this entry was stored, never negative."""
        return max(0.0, (now - self.stored_at).total_seconds())


class SqliteCache:
    """A TTL cache in a SQLite file.

    Args:
        path: Database file, or :data:`MEMORY_DB`. Parent directories are created.
        ttl_config: Lifetimes per cache class, from ``config/ttl.yaml``.
        clock: Injected time source, so expiry is testable without waiting.

    The connection is shared and guarded by a re-entrant lock rather than opened per thread. Tool
    calls are I/O-bound and the critical sections are microseconds of local SQLite, so contention
    is not the cost that matters; a single connection with ``WAL`` keeps a concurrent reader from
    blocking and keeps the invariant simple enough to test (``test_cache_is_safe_under_concurrent
    _writers``).

    Raises:
        ara.errors.CacheError: If the database cannot be opened or its schema created.
    """

    __slots__ = ("_clock", "_conn", "_lock", "_ttl", "path")

    def __init__(
        self,
        path: Path | str,
        *,
        ttl_config: TtlConfig,
        clock: Clock | None = None,
    ) -> None:
        self.path = str(path)
        self._ttl = ttl_config
        self._clock = clock or SystemClock()
        self._lock = threading.RLock()
        self._conn = self._connect()

    def _connect(self) -> sqlite3.Connection:
        """Open the database and ensure the schema exists."""
        if self.path != MEMORY_DB:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        try:
            conn = sqlite3.connect(self.path, check_same_thread=False, timeout=5.0)
            conn.row_factory = sqlite3.Row
            if self.path != MEMORY_DB:
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        except sqlite3.Error as exc:
            raise CacheError(
                f"cache database {self.path} could not be opened: {exc}",
                context={"path": self.path},
            ) from exc
        return conn

    # ------------------------------------------------------------------ policy
    def ttl_for(self, cache_class: str | None) -> int | None:
        """Return the lifetime in seconds for ``cache_class``, or None for "do not cache".

        ``None`` as the *class* also means "do not cache": a tool that declares no cache class has
        not been given a lifetime, and guessing one is how a stale figure reaches a report.
        """
        if cache_class is None:
            return None
        return self._ttl.for_class(cache_class)

    def caches(self, cache_class: str | None) -> bool:
        """Return True when results of ``cache_class`` are stored at all."""
        return self.ttl_for(cache_class) is not None

    # ------------------------------------------------------------------ operations
    def get(self, key: str, *, allow_stale: bool = False) -> CacheEntry | None:
        """Return the entry for ``key``, or None.

        Args:
            key: Cache key from :func:`cache_key`.
            allow_stale: When True, an expired entry is returned with
                :attr:`CacheEntry.stale` set instead of being treated as a miss. Reserved for the
                stale-if-error path, which must disclose what it did.

        Raises:
            ara.errors.CacheError: If the read fails. The caller proceeds to the live source; a
                cache failure costs quota, never correctness.
        """
        row = self._fetch(key)
        if row is None:
            return None
        entry = self._row_to_entry(row)
        now = self._clock.now()
        if entry.is_fresh(now):
            return entry
        if not allow_stale:
            return None
        return entry.model_copy(update={"stale": True})

    def set(
        self,
        key: str,
        *,
        tool: str,
        payload: Mapping[str, Any],
        cache_class: str | None,
    ) -> CacheEntry | None:
        """Store ``payload`` under ``key``, returning the entry, or None when not cacheable.

        Raises:
            ara.errors.CacheError: If the payload is not JSON-serialisable, or the write fails.
        """
        ttl_seconds = self.ttl_for(cache_class)
        if ttl_seconds is None:
            return None
        now = self._clock.now()
        entry = CacheEntry(
            key=key,
            tool=tool,
            cache_class=cache_class,
            payload=dict(payload),
            stored_at=now,
            expires_at=now + timedelta(seconds=ttl_seconds),
        )
        try:
            blob = json.dumps(entry.payload, separators=(",", ":"), sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise CacheError(
                f"{tool} returned a payload that is not JSON-serialisable, so it cannot be cached",
                context={"tool": tool, "key": key},
            ) from exc
        self._write(
            "INSERT OR REPLACE INTO cache_entries "
            "(key, tool, cache_class, payload, stored_at, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                entry.key,
                entry.tool,
                entry.cache_class,
                blob,
                entry.stored_at.isoformat(),
                None if entry.expires_at is None else entry.expires_at.isoformat(),
            ),
        )
        return entry

    def invalidate(self, key: str) -> bool:
        """Remove one entry. Returns True when something was removed."""
        return self._write("DELETE FROM cache_entries WHERE key = ?", (key,)) > 0

    def invalidate_tool(self, tool: str) -> int:
        """Remove every entry belonging to ``tool``, returning how many went."""
        return self._write("DELETE FROM cache_entries WHERE tool = ?", (tool,))

    def purge_expired(self) -> int:
        """Remove every expired entry, returning how many went.

        Not called on the read path on purpose: an expired entry is exactly what stale-if-error
        needs, so eviction is a maintenance action rather than a side effect of a miss.
        """
        now = self._clock.now().isoformat()
        return self._write(
            "DELETE FROM cache_entries WHERE expires_at IS NOT NULL AND expires_at <= ?", (now,)
        )

    def size(self) -> int:
        """Return the number of stored entries, fresh or not."""
        with self._lock:
            try:
                row = self._conn.execute("SELECT COUNT(*) AS n FROM cache_entries").fetchone()
            except sqlite3.Error as exc:
                raise CacheError(f"cache count failed: {exc}", context={"path": self.path}) from exc
        count: int = row["n"]
        return count

    def close(self) -> None:
        """Close the database connection."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Self:
        """Enter a context that closes the connection on exit."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the connection."""
        self.close()

    # ------------------------------------------------------------------ plumbing
    def _fetch(self, key: str) -> sqlite3.Row | None:
        with self._lock:
            try:
                row: sqlite3.Row | None = self._conn.execute(
                    "SELECT key, tool, cache_class, payload, stored_at, expires_at "
                    "FROM cache_entries WHERE key = ?",
                    (key,),
                ).fetchone()
            except sqlite3.Error as exc:
                raise CacheError(
                    f"cache read failed for key {key}: {exc}",
                    context={"path": self.path, "key": key},
                ) from exc
            return row

    def _write(self, statement: str, parameters: tuple[object, ...]) -> int:
        with self._lock:
            try:
                cursor = self._conn.execute(statement, parameters)
                self._conn.commit()
            except sqlite3.Error as exc:
                raise CacheError(f"cache write failed: {exc}", context={"path": self.path}) from exc
            return cursor.rowcount

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> CacheEntry:
        """Rebuild an entry from a database row.

        Raises:
            ara.errors.CacheError: If the stored payload is not readable. A corrupt row is treated
                as a hard cache error rather than silently as a miss, because silently re-fetching
                would hide a cache that had stopped working.
        """
        try:
            payload = json.loads(row["payload"])
        except (TypeError, ValueError) as exc:
            raise CacheError(
                f"cache entry {row['key']} holds unreadable JSON", context={"key": row["key"]}
            ) from exc
        if not isinstance(payload, dict):
            raise CacheError(
                f"cache entry {row['key']} holds a {type(payload).__name__}, expected an object",
                context={"key": row["key"]},
            )
        expires_raw = row["expires_at"]
        return CacheEntry(
            key=row["key"],
            tool=row["tool"],
            cache_class=row["cache_class"],
            payload=payload,
            stored_at=datetime.fromisoformat(row["stored_at"]),
            expires_at=None if expires_raw is None else datetime.fromisoformat(expires_raw),
        )
