"""The contract tools T06/T07 need from semantic memory (Blueprint §6, §13).

``tools`` and ``memory`` are sibling layers and may not import each other, so the tools depend on
this protocol and the composition root (``agent``/``graph``, or a test) passes in an implementation:
``memory.semantic.SemanticMemory`` in production.
"""

from __future__ import annotations

from typing import Protocol

from ara.models.recall import MemoryFilter, RecallResult, StoreMetadata, StoreOutcome

__all__ = ["SemanticMemoryAPI"]


class SemanticMemoryAPI(Protocol):
    """Recall and persist findings."""

    async def search(
        self,
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        """Return ranked recalled records.

        Raises:
            ara.errors.EmbedderMismatchError: The store was built with a different embedder.
            ara.errors.MemoryStoreError: The store could not be read.
        """
        ...

    async def store(self, content: str, metadata: StoreMetadata) -> StoreOutcome:
        """Persist ``content`` under the write policy (dedupe, supersede, TTL).

        Raises:
            ara.errors.SchemaValidationError: The content or metadata violates the record schema.
            ara.errors.EmbedderMismatchError: The store was built with a different embedder.
        """
        ...
