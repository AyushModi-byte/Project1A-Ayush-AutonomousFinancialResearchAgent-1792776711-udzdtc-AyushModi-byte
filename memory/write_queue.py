"""Write-ahead JSONL queue for writes the store could not take (Blueprint §6 T07 fallback 2).

A failed write is appended here *before* the caller is told, so a finding verified at some cost is
not lost to a locked or unavailable store. Each line is a self-contained JSON object (the content
and its metadata). :meth:`WriteQueue.drain` returns them for replay and :meth:`WriteQueue.replace`
writes back whichever still failed. Replay is safe to repeat: the write path dedupes by content
hash, so a line that was written but not removed becomes a ``skipped`` duplicate, not a second
record.

The file is rewritten atomically (temp file + replace), so a crash mid-compaction leaves the old
queue intact.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from ara.errors import MemoryStoreError

__all__ = ["WriteQueue"]


class WriteQueue:
    """Append-only queue of pending writes backed by one JSONL file."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        """The queue file."""
        return self._path

    def append(self, entry: dict[str, Any]) -> None:
        """Append one pending write, flushed to disk before returning.

        Raises:
            MemoryStoreError: The queue file cannot be written - the one failure with nowhere
                further to fall back to, so it is loud.
        """
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        except OSError as exc:
            raise MemoryStoreError(
                f"cannot write the write-ahead queue {self._path}: {exc}",
                context={"path": str(self._path)},
            ) from exc

    def drain(self) -> list[dict[str, Any]]:
        """Return every pending entry (the file is left in place until :meth:`replace`).

        A line that is not valid JSON is skipped, not fatal: one torn line from a crash must not
        block the rest.
        """
        if not self._path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self._path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                parsed = json.loads(line)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                entries.append(parsed)
        return entries

    def replace(self, remaining: list[dict[str, Any]]) -> None:
        """Atomically replace the queue with ``remaining`` (removing the file when empty)."""
        if not remaining:
            self._path.unlink(missing_ok=True)
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                for entry in remaining:
                    handle.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
            os.replace(tmp, self._path)
        except OSError as exc:
            Path(tmp).unlink(missing_ok=True)
            raise MemoryStoreError(f"cannot rewrite the write-ahead queue: {exc}") from exc

    def __len__(self) -> int:
        """Return the number of pending entries."""
        return len(self.drain())
