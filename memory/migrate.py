"""Re-embed a collection with a different embedder (the migration a mismatch error points to).

A Chroma collection is bound to the embedder that built it (:mod:`memory.vector_store`), so changing
the embedding model means rebuilding the vectors. :func:`migrate_collection` does that without
trusting the old vectors: it reads every record's *content and metadata* from the old collection
(without opening it as an ARA-1 store, which would refuse), moves the old directory aside as a
backup (it is never deleted), builds a fresh collection with the new embedder and re-embeds
every record into it. Records keep their ids, so supersession links and write-ahead-queue
entries stay valid.

Structured statement records are not touched: they hold no vectors.
"""

from __future__ import annotations

import asyncio
import gc
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import chromadb
from chromadb.api.shared_system_client import SharedSystemClient
from chromadb.config import Settings

from ara.errors import MemoryStoreError
from ara.models.memory import MemoryRecord
from memory.embeddings import Embedder
from memory.records import hydrate
from memory.vector_store import ChromaVectorStore, iter_batches

__all__ = ["MigrationReport", "migrate_collection", "read_collection"]

_BATCH = 64


@dataclass(frozen=True)
class MigrationReport:
    """What a migration did."""

    records: int
    old_embedder: str | None
    old_dimension: int | None
    new_embedder: str
    new_dimension: int
    backup: Path


def read_collection(
    path: Path, collection: str
) -> tuple[str | None, int | None, list[MemoryRecord]]:
    """Read a collection's embedder record and every record, without any embedder check.

    Raises:
        MemoryStoreError: The directory or collection cannot be read.
    """
    try:
        client = chromadb.PersistentClient(
            path=str(path), settings=Settings(anonymized_telemetry=False)
        )
        handle: Any = client.get_collection(collection, embedding_function=None)
        meta = handle.metadata or {}
        raw = handle.get(include=["documents", "metadatas"])
    except Exception as exc:  # chromadb raises its own hierarchy
        raise MemoryStoreError(f"cannot read collection {collection!r} at {path}: {exc}") from exc
    records = [hydrate(d, m) for d, m in zip(raw["documents"], raw["metadatas"], strict=True)]
    return meta.get("embedder"), meta.get("dimension"), records


async def migrate_collection(
    path: Path, collection: str, embedder: Embedder, *, tag: datetime
) -> MigrationReport:
    """Rebuild ``collection`` at ``path`` with ``embedder``; the old directory is kept as a backup.

    Args:
        path: Chroma persistence directory.
        collection: Collection name.
        embedder: The new embedder.
        tag: Timestamp used to name the backup directory.

    Raises:
        MemoryStoreError: The old collection cannot be read or the backup already exists.
    """
    old_name, old_dim, records = await asyncio.to_thread(read_collection, path, collection)
    # Chroma keeps its files open for as long as a client lives; on Windows they cannot be moved
    # while it does. Stopping every cached client here is safe: nothing else is mid-write during a
    # migration, and each store reopens its own client.
    SharedSystemClient.clear_system_cache()
    gc.collect()  # drop reference cycles still holding the index files
    backup = path.with_name(f"{path.name}.bak-{tag:%Y%m%dT%H%M%S}")
    if backup.exists():
        raise MemoryStoreError(f"backup directory {backup} already exists; move it aside first")
    await asyncio.to_thread(shutil.move, str(path), str(backup))
    store = ChromaVectorStore.open(
        path, collection=collection, embedder_name=embedder.model_name, dimension=embedder.dimension
    )
    for batch in iter_batches(records, _BATCH):
        vectors = await embedder.embed_documents([r.content for r in batch])
        for record, vector in zip(batch, vectors, strict=True):
            await store.upsert(record, vector)
    return MigrationReport(
        records=len(records),
        old_embedder=old_name,
        old_dimension=old_dim,
        new_embedder=embedder.model_name,
        new_dimension=embedder.dimension,
        backup=backup,
    )
