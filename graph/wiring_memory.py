"""Opening the memory layers for a run (P25; PRD §25, §29, Blueprint §7).

Semantic memory needs a local embedding model and a Chroma collection; episodic memory needs a
SQLite file. Either can be unavailable - no model downloaded, a collection built with another
embedder, a locked directory - and a research run must not die of it. :func:`open_memory` therefore
returns what it could open and a plain-language reason for what it could not, which the
memory-recall node turns into a disclosed degradation note (nothing pretends memory was consulted).

The embedder is built lazily, so ``memory.embedder`` costs nothing until the first embed; opening
the collection reads the embedder's dimension, which is when a missing model shows up.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ara.clock import Clock
from ara.config import Settings, load_ttl_config
from ara.errors import ConfigError, EmbedderMismatchError, MemoryStoreError
from memory.embeddings import Embedder, EmbeddingError
from memory.episodic import EpisodicStore
from memory.episodic_policy import load_episodic_policy
from memory.policy import load_memory_policy
from memory.recall_policy import load_recall_policy
from memory.semantic import SemanticMemory, build_embedder
from memory.service import LongTermMemory
from memory.structured_store import StructuredStore
from memory.vector_store import ChromaVectorStore
from memory.write_queue import WriteQueue

__all__ = ["MemoryServices", "open_memory"]

_OPEN_ERRORS = (EmbeddingError, EmbedderMismatchError, MemoryStoreError, ConfigError, OSError)


@dataclass(slots=True)
class MemoryServices:
    """The memory layers a run could open, and why any is missing."""

    semantic: SemanticMemory | None = None
    long_term: LongTermMemory | None = None
    episodic: EpisodicStore | None = None
    structured: StructuredStore | None = None
    unavailable: str | None = None
    """Why semantic memory is not in use, or ``None`` when it is."""

    def close(self) -> None:
        """Release the stores this object opened."""
        if self.structured is not None:
            self.structured.close()
        if self.episodic is not None:
            self.episodic.close()


async def open_memory(
    settings: Settings,
    *,
    data_dir: Path,
    chroma_dir: Path,
    session_id: str,
    clock: Clock,
    embedder: Embedder | None = None,
) -> MemoryServices:
    """Open semantic and episodic memory under ``data_dir``, degrading rather than failing.

    Args:
        settings: Supplies the embedding model name and the config directory.
        data_dir: Where the episodic database and write queue live.
        chroma_dir: The Chroma persistence directory.
        session_id: The run's session id (the ``researcher_session`` of what it writes).
        clock: Injected time source.
        embedder: Overrides the configured local model (tests inject a deterministic one).
    """
    out = MemoryServices()
    policy = load_memory_policy(settings.config_dir)
    embedder = embedder or build_embedder(settings.embedding_model, policy)
    try:
        store = ChromaVectorStore.open(
            chroma_dir,
            collection=policy.collection,
            embedder_name=embedder.model_name,
            dimension=embedder.dimension,
        )
    except _OPEN_ERRORS as exc:
        out.unavailable = f"{type(exc).__name__}: {exc}"[:300]
        return _with_episodic(out, settings, data_dir, clock, None)
    structured = StructuredStore(data_dir / "statements.sqlite", policy.structured_table)
    out.structured = structured
    semantic = SemanticMemory(
        store,
        embedder,
        policy,
        structured=structured,
        queue=WriteQueue(data_dir / "memory_write_queue.jsonl"),
        clock=clock,
        session_id=session_id,
    )
    out.semantic = semantic
    out.long_term = LongTermMemory(
        semantic,
        load_recall_policy(settings.config_dir, load_ttl_config(settings.config_dir)),
        session_id=session_id,
        clock=clock,
    )
    return _with_episodic(out, settings, data_dir, clock, embedder)


def _with_episodic(
    out: MemoryServices,
    settings: Settings,
    data_dir: Path,
    clock: Clock,
    embedder: Embedder | None,
) -> MemoryServices:
    """Add the episodic store (structural matching works without an embedder)."""
    try:
        out.episodic = EpisodicStore(
            data_dir / "episodic.sqlite",
            load_episodic_policy(settings.config_dir),
            embedder=embedder,
            clock=clock,
        )
    except (MemoryStoreError, ConfigError, OSError) as exc:
        reason = f"episodic memory could not be opened ({type(exc).__name__}: {exc})"
        out.unavailable = f"{out.unavailable}; {reason}" if out.unavailable else reason
    return out
