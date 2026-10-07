"""The vector-store interface and its Chroma persistent adapter (PRD §30, §31, Blueprint §6).

:class:`VectorStore` is what the rest of ARA-1 sees; Chroma is one implementation (Qdrant, Pinecone
or Weaviate adapters would be others, PRD §30). Three rules are enforced here rather than left to
callers:

* **A collection is bound to the embedder that built it.** The collection's metadata records the
  embedder name and the dimension *read from the model* (never written in code; ERROR_LOG E5).
  Opening
  it with a different embedder - or the same dimension from a different model, whose vectors live
  in a different space - is a hard :class:`~ara.errors.EmbedderMismatchError` carrying the migration
  instruction, not a silently degraded retrieval.
* **Cosine space.** The collection is created with ``hnsw:space = cosine`` so ``1 - distance`` is
  the cosine similarity the near-duplicate threshold and the re-ranker are defined on.
* **Records round-trip.** A record is stored as content (the Chroma document), filter columns and
  the full record JSON (:mod:`memory.records`), so everything the schema holds comes back.

Chroma is synchronous; every call runs in a worker thread so the async graph is not blocked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol, TypeVar

import chromadb
from chromadb.config import Settings

from ara.errors import EmbedderMismatchError, MemoryStoreError
from ara.models.memory import MemoryRecord
from ara.models.recall import MemoryFilter
from memory.records import chroma_where, hydrate, to_metadata

__all__ = ["ChromaVectorStore", "VectorMatch", "VectorStore", "migration_hint"]

SCHEMA_VERSION = 1
_T = TypeVar("_T")


@dataclass(frozen=True)
class VectorMatch:
    """A nearest-neighbour result: the record, its cosine similarity and (optionally) its vector."""

    record: MemoryRecord
    similarity: float
    embedding: tuple[float, ...] | None = None


def migration_hint(path: Path, built_with: str, now_using: str) -> str:
    """Return the instruction for a collection/embedder mismatch."""
    return (
        f"The collection at {path} was built with {built_with}, but the embedder now in use is "
        f"{now_using}. Vectors from different models are not comparable. Either set "
        "EMBEDDING_MODEL "
        "back to the model that built it, or migrate: `python scripts/memory_migrate.py --path "
        f"{path} --embedder {now_using}` exports every record, re-embeds it and rebuilds the "
        "collection (the old directory is kept as a backup)."
    )


class VectorStore(Protocol):
    """Persistent vector storage for :class:`~ara.models.memory.MemoryRecord`."""

    @property
    def embedder_name(self) -> str:
        """The embedding model the collection was built with."""
        ...

    @property
    def dimension(self) -> int:
        """The vector dimension the collection holds."""
        ...

    async def count(self) -> int:
        """Return the number of records, superseded ones included."""
        ...

    async def upsert(self, record: MemoryRecord, vector: list[float]) -> None:
        """Insert or replace a record and its vector."""
        ...

    async def update_record(self, record: MemoryRecord) -> None:
        """Replace a record's content and metadata, keeping its stored vector."""
        ...

    async def query(
        self,
        vector: list[float],
        n_results: int,
        memory_filter: MemoryFilter | None = None,
        *,
        include_embeddings: bool = False,
    ) -> list[VectorMatch]:
        """Return up to ``n_results`` nearest records satisfying the filter, nearest first."""
        ...

    async def get(self, ids: list[str]) -> list[MemoryRecord]:
        """Return the records that exist among ``ids``."""
        ...

    async def find_by_hash(self, content_hash: str) -> MemoryRecord | None:
        """Return the record holding this exact content, if any."""
        ...

    async def find_by_chunk_key(self, chunk_key: str) -> list[MemoryRecord]:
        """Return the live (not superseded) records with this chunk key."""
        ...

    async def list_records(
        self, memory_filter: MemoryFilter | None = None, limit: int = 5000
    ) -> list[MemoryRecord]:
        """Return records satisfying the filter, for the keyword fallback and export."""
        ...

    async def delete(self, ids: list[str]) -> None:
        """Remove records by id."""
        ...

    async def export_all(self) -> list[tuple[MemoryRecord, tuple[float, ...]]]:
        """Return every record with its vector, for migration."""
        ...


def _guard(operation: str, fn: Callable[[], _T]) -> _T:
    """Run a Chroma call, mapping its failures to :class:`MemoryStoreError`."""
    try:
        return fn()
    except (EmbedderMismatchError, MemoryStoreError):
        raise
    except Exception as exc:  # chromadb raises its own hierarchy plus sqlite errors
        raise MemoryStoreError(
            f"the vector store failed during {operation}: {type(exc).__name__}: {exc}",
            context={"operation": operation},
        ) from exc


class ChromaVectorStore:
    """:class:`VectorStore` over a persistent Chroma collection.

    Build one with :meth:`open`, which creates the collection or verifies it was built with the same
    embedder.
    """

    def __init__(self, collection: Any, path: Path, embedder_name: str, dimension: int) -> None:
        self._collection = collection
        self._path = path
        self._embedder_name = embedder_name
        self._dimension = dimension

    @classmethod
    def open(
        cls, path: Path, *, collection: str, embedder_name: str, dimension: int
    ) -> ChromaVectorStore:
        """Open (or create) the persistent collection at ``path``.

        Args:
            path: Chroma persistence directory.
            collection: Collection name.
            embedder_name: The embedding model in use.
            dimension: Its dimension, read from the model by the caller.

        Raises:
            EmbedderMismatchError: The collection exists but was built with another embedder or
                dimension, or carries no embedder record at all.
            MemoryStoreError: Chroma could not open the directory.
        """
        client = _guard(
            "open",
            lambda: chromadb.PersistentClient(
                path=str(path), settings=Settings(anonymized_telemetry=False)
            ),
        )
        existing = _guard("list collections", lambda: {c.name for c in client.list_collections()})
        if collection in existing:
            handle = _guard(
                "get collection",
                lambda: client.get_collection(collection, embedding_function=None),
            )
            meta = handle.metadata or {}
            built_with = meta.get("embedder")
            built_dim = meta.get("dimension")
            if built_with != embedder_name or built_dim != dimension:
                label = (
                    f"{built_with} ({built_dim} dimensions)"
                    if built_with
                    else "an unknown embedder (no record in the collection)"
                )
                raise EmbedderMismatchError(
                    migration_hint(path, label, f"{embedder_name} ({dimension} dimensions)"),
                    context={"built_with": built_with, "using": embedder_name},
                )
        else:
            handle = _guard(
                "create collection",
                lambda: client.create_collection(
                    collection,
                    embedding_function=None,
                    metadata={
                        "hnsw:space": "cosine",
                        "embedder": embedder_name,
                        "dimension": dimension,
                        "schema_version": SCHEMA_VERSION,
                    },
                ),
            )
        return cls(handle, path, embedder_name, dimension)

    # ------------------------------------------------------------------ properties
    @property
    def embedder_name(self) -> str:
        """The embedding model the collection was built with."""
        return self._embedder_name

    @property
    def dimension(self) -> int:
        """The vector dimension the collection holds."""
        return self._dimension

    def _check_vector(self, vector: list[float]) -> None:
        if len(vector) != self._dimension:
            raise EmbedderMismatchError(
                f"a {len(vector)}-dimensional vector was given to a collection of "
                f"{self._dimension} dimensions built with {self._embedder_name}; "
                + migration_hint(self._path, self._embedder_name, "a different embedder"),
                context={"got": len(vector), "expected": self._dimension},
            )

    # ------------------------------------------------------------------ operations
    async def count(self) -> int:
        """Return the number of records."""
        return await asyncio.to_thread(lambda: _guard("count", self._collection.count))

    async def upsert(self, record: MemoryRecord, vector: list[float]) -> None:
        """Insert or replace a record and its vector."""
        self._check_vector(vector)

        def run() -> None:
            self._collection.upsert(
                ids=[record.id],
                embeddings=[vector],
                documents=[record.content],
                metadatas=[to_metadata(record)],
            )

        await asyncio.to_thread(lambda: _guard("upsert", run))

    async def update_record(self, record: MemoryRecord) -> None:
        """Replace a record's content and metadata, keeping its stored vector."""

        def run() -> None:
            # Chroma re-embeds a document it is given without a vector, with its own default model,
            # so the stored vector is read back and passed explicitly.
            current = self._collection.get(ids=[record.id], include=["embeddings"])
            if len(current["ids"]) == 0:
                raise MemoryStoreError(f"cannot update {record.id}: it is not stored")
            self._collection.upsert(
                ids=[record.id],
                embeddings=[list(map(float, current["embeddings"][0]))],
                documents=[record.content],
                metadatas=[to_metadata(record)],
            )

        await asyncio.to_thread(lambda: _guard("update", run))

    async def query(
        self,
        vector: list[float],
        n_results: int,
        memory_filter: MemoryFilter | None = None,
        *,
        include_embeddings: bool = False,
    ) -> list[VectorMatch]:
        """Return up to ``n_results`` nearest records satisfying the filter, nearest first."""
        self._check_vector(vector)
        include = ["documents", "metadatas", "distances"]
        if include_embeddings:
            include.append("embeddings")

        def run() -> Any:
            return self._collection.query(
                query_embeddings=[vector],
                n_results=max(1, n_results),
                where=chroma_where(memory_filter),
                include=include,
            )

        raw = await asyncio.to_thread(lambda: _guard("query", run))
        vectors = raw.get("embeddings")
        matches: list[VectorMatch] = []
        for index in range(len(raw["ids"][0])):
            record = hydrate(raw["documents"][0][index], raw["metadatas"][0][index])
            similarity = max(-1.0, min(1.0, 1.0 - float(raw["distances"][0][index])))
            embedding = tuple(float(x) for x in vectors[0][index]) if vectors is not None else None
            matches.append(VectorMatch(record, similarity, embedding))
        return matches

    async def get(self, ids: list[str]) -> list[MemoryRecord]:
        """Return the records that exist among ``ids``."""
        if not ids:
            return []
        raw = await asyncio.to_thread(
            lambda: _guard(
                "get",
                lambda: self._collection.get(ids=ids, include=["documents", "metadatas"]),
            )
        )
        return [hydrate(d, m) for d, m in zip(raw["documents"], raw["metadatas"], strict=True)]

    async def find_by_hash(self, content_hash: str) -> MemoryRecord | None:
        """Return the record holding this exact content, if any."""
        raw = await asyncio.to_thread(
            lambda: _guard(
                "find by hash",
                lambda: self._collection.get(
                    where={"content_hash": {"$eq": content_hash}},
                    limit=1,
                    include=["documents", "metadatas"],
                ),
            )
        )
        if not raw["ids"]:
            return None
        return hydrate(raw["documents"][0], raw["metadatas"][0])

    async def find_by_chunk_key(self, chunk_key: str) -> list[MemoryRecord]:
        """Return the live (not superseded) records with this chunk key."""
        raw = await asyncio.to_thread(
            lambda: _guard(
                "find by chunk key",
                lambda: self._collection.get(
                    where={
                        "$and": [
                            {"chunk_key": {"$eq": chunk_key}},
                            {"superseded": {"$eq": False}},
                        ]
                    },
                    include=["documents", "metadatas"],
                ),
            )
        )
        return [hydrate(d, m) for d, m in zip(raw["documents"], raw["metadatas"], strict=True)]

    async def list_records(
        self, memory_filter: MemoryFilter | None = None, limit: int = 5000
    ) -> list[MemoryRecord]:
        """Return records satisfying the filter, for the keyword fallback and export."""
        raw = await asyncio.to_thread(
            lambda: _guard(
                "list",
                lambda: self._collection.get(
                    where=chroma_where(memory_filter),
                    limit=limit,
                    include=["documents", "metadatas"],
                ),
            )
        )
        return [hydrate(d, m) for d, m in zip(raw["documents"], raw["metadatas"], strict=True)]

    async def delete(self, ids: list[str]) -> None:
        """Remove records by id."""
        if ids:
            await asyncio.to_thread(
                lambda: _guard("delete", lambda: self._collection.delete(ids=ids))
            )

    async def export_all(self) -> list[tuple[MemoryRecord, tuple[float, ...]]]:
        """Return every record with its vector, for migration."""
        raw = await asyncio.to_thread(
            lambda: _guard(
                "export",
                lambda: self._collection.get(include=["documents", "metadatas", "embeddings"]),
            )
        )
        return [
            (hydrate(d, m), tuple(float(x) for x in e))
            for d, m, e in zip(raw["documents"], raw["metadatas"], raw["embeddings"], strict=True)
        ]


def iter_batches(items: list[_T], size: int) -> Iterator[list[_T]]:
    """Yield ``items`` in batches of ``size`` (Chroma caps a single write)."""
    for start in range(0, len(items), size):
        yield items[start : start + size]
