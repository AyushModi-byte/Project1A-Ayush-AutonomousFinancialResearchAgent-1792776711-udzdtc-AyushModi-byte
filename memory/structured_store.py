"""Structured statement records, stored as JSON and retrieved by metadata, never embedded.

PRD §24 and §28 (source chunking rule): a financial statement is not prose. Embedding a table of
figures gives a vector that is "about" statements in general and nothing about *which* figures, so
recall by similarity would return the wrong company's or the wrong year's numbers with high
confidence. A statement period is stored whole, as a JSON object of metrics, and retrieved by what
it is - ticker, statement type, fiscal period - which is exact.

This is a small SQLite table beside the vector collection. Records are the same
:class:`~ara.models.memory.MemoryRecord` the vector store holds (content = the JSON), so a caller
reads either store through one model and a restated period supersedes its predecessor exactly as a
restated prose chunk does.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

from ara.errors import MemoryStoreError
from ara.models.memory import MemoryRecord
from ara.models.recall import MemoryFilter
from memory.records import matches

__all__ = ["StructuredStore"]


class StructuredStore:
    """SQLite-backed store of statement records.

    Args:
        path: Database file, or ``None`` for an in-memory database (tests).
        table: Table name (``config/memory.yaml: structured_table``).
    """

    def __init__(self, path: Path | None, table: str = "statements") -> None:
        if not table.isidentifier():
            raise MemoryStoreError(f"invalid table name {table!r}")
        self._table = table
        self._lock = threading.Lock()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(
            ":memory:" if path is None else str(path), check_same_thread=False
        )
        with self._lock:
            self._db.execute(
                f"CREATE TABLE IF NOT EXISTS {table} ("
                "id TEXT PRIMARY KEY, ticker TEXT NOT NULL, chunk_key TEXT, "
                "content_hash TEXT NOT NULL, superseded INTEGER NOT NULL DEFAULT 0, "
                "record_json TEXT NOT NULL)"
            )
            self._db.execute(f"CREATE INDEX IF NOT EXISTS {table}_t ON {table}(ticker)")
            self._db.execute(f"CREATE INDEX IF NOT EXISTS {table}_k ON {table}(chunk_key)")
            self._db.commit()

    def close(self) -> None:
        """Close the database."""
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------------ sync internals
    def _put(self, record: MemoryRecord) -> None:
        with self._lock:
            self._db.execute(
                f"INSERT OR REPLACE INTO {self._table} VALUES (?, ?, ?, ?, ?, ?)",  # noqa: S608
                (
                    record.id,
                    record.ticker or "",
                    record.chunk_key,
                    record.content_hash,
                    int(record.superseded_by_id is not None),
                    record.model_dump_json(),
                ),
            )
            self._db.commit()

    def _select(self, where: str, args: tuple[object, ...]) -> list[MemoryRecord]:
        with self._lock:
            rows = self._db.execute(
                f"SELECT record_json FROM {self._table} {where}",  # noqa: S608
                args,
            ).fetchall()
        return [MemoryRecord.model_validate_json(r[0]) for r in rows]

    # ------------------------------------------------------------------ async API
    async def put(self, record: MemoryRecord) -> None:
        """Insert or replace a record."""
        await asyncio.to_thread(self._put, record)

    async def get(self, record_id: str) -> MemoryRecord | None:
        """Return one record by id."""
        found = await asyncio.to_thread(self._select, "WHERE id = ?", (record_id,))
        return found[0] if found else None

    async def find_by_hash(self, content_hash: str) -> MemoryRecord | None:
        """Return the record holding this exact content."""
        found = await asyncio.to_thread(self._select, "WHERE content_hash = ?", (content_hash,))
        return found[0] if found else None

    async def find_by_chunk_key(self, chunk_key: str) -> list[MemoryRecord]:
        """Return the live records with this key (one per statement period)."""
        return await asyncio.to_thread(
            self._select, "WHERE chunk_key = ? AND superseded = 0", (chunk_key,)
        )

    async def query(
        self, memory_filter: MemoryFilter | None = None, limit: int = 100
    ) -> list[MemoryRecord]:
        """Return records satisfying the filter, newest source date first.

        The ticker is filtered in SQL; everything else with the same predicate the keyword fallback
        uses, so the two stores agree on what a filter means.
        """
        f = memory_filter or MemoryFilter()
        if f.ticker:
            rows = await asyncio.to_thread(self._select, "WHERE ticker = ?", (f.ticker,))
        else:
            rows = await asyncio.to_thread(self._select, "", ())
        kept = [r for r in rows if matches(r, f)]
        return sorted(kept, key=lambda r: r.date, reverse=True)[:limit]

    async def count(self) -> int:
        """Return the number of records, superseded ones included."""

        def run() -> int:
            with self._lock:
                row = self._db.execute(f"SELECT COUNT(*) FROM {self._table}").fetchone()  # noqa: S608
            return int(row[0])

        return await asyncio.to_thread(run)
