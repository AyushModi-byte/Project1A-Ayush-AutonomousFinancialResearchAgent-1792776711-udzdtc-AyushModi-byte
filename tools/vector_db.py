"""Tools T06 ``vector_db_search`` and T07 ``vector_db_store`` (PRD §24, §27; Blueprint §6).

Two thin :class:`~tools.base.BaseTool` wrappers over a semantic-memory service. All behaviour - the
metadata filter, vector search, re-ranking, staleness, the fallback chain, dedupe, supersede and the
write-ahead queue - lives in ``memory.semantic`` and is reached through the
:class:`~ara.memory_api.SemanticMemoryAPI` protocol, because ``tools`` and ``memory`` are sibling
layers that may not import each other (Blueprint §13). The composition root passes the real
:class:`~memory.semantic.SemanticMemory` in.

* **T06** is called *first* in planning (PRD §20): what ARA-1 already verified costs no API call and
  counts towards AB-4. A degraded recall - filters relaxed, keyword fallback - is returned as
  ``partial`` with the confidence penalty from ``config/fallbacks.yaml`` and the disclosure on the
  result; an empty recall is a disclosed absence, never an error.
* **T07** persists findings. ``created`` / ``updated`` / ``skipped`` say what the dedupe policy did;
  ``queued`` means the store was unavailable and the write waits in the write-ahead queue
  (returned as ``partial``).

Both are local: no provider, no quota, never cached.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from ara.clock import Clock, SystemClock
from ara.fallbacks import FallbacksConfig, load_fallbacks
from ara.memory_api import SemanticMemoryAPI
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.models.recall import MemoryFilter, RecallResult, StoreMetadata, StoreOutcome
from tools.base import BaseTool

__all__ = ["VectorDbSearchTool", "VectorDbStoreTool", "VectorSearchArgs", "VectorStoreArgs"]

SEARCH_TOOL = "vector_db_search"
STORE_TOOL = "vector_db_store"
CHAIN = "vector_db_search"


class VectorSearchArgs(BaseModel):
    """Arguments of ``vector_db_search`` (source A2.2: ``query``, ``top_k``, ``filter``).

    Args:
        query: What to recall, in natural language.
        top_k: How many records to return.
        filter: Metadata filter, applied before the vector search. ``ticker`` is never relaxed.
        include_embedding: Also return each record's stored vector (large; off by default).
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(min_length=2, max_length=500)
    top_k: int = Field(default=5, ge=1, le=20)
    filter: MemoryFilter | None = None
    include_embedding: bool = False


class VectorStoreArgs(BaseModel):
    """Arguments of ``vector_db_store`` (source A2.2: ``content``, ``metadata``).

    Args:
        content: The finding or passage to keep.
        metadata: Where it came from and how far to trust it. ``confidence`` is required: only
            verified or explicitly confidence-tagged findings are stored (PRD §24).
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    content: str = Field(min_length=1, max_length=20000)
    metadata: StoreMetadata


class VectorDbSearchTool(BaseTool):
    """T06: recall prior findings from semantic memory.

    Args:
        memory: The semantic-memory service.
        fallbacks: Confidence penalties per fallback step; defaults to ``config/fallbacks.yaml``.
        clock: Injected time source.
    """

    name = SEARCH_TOOL
    description = (
        "Recall what has already been researched and stored: prior verified findings, filing "
        "passages, transcript Q&A and news summaries. Call this FIRST when planning, before any "
        "external call - a recalled finding costs no API quota. Give a natural-language query, "
        "top_k, and optionally a filter (ticker, source_type, date_from/date_to, fiscal_label, "
        "chunk_type, verified_only). Returns ranked records with every stored field, similarity, "
        "age, a staleness note and a confidence decayed by age. Filters are applied first and "
        "never relaxed for ticker or verified_only; if nothing matches the tool relaxes other "
        "filters, then falls back to keyword search, and says so. Stored financial statements are "
        "structured "
        "records: ask with filter source_type='financial_statement' and a ticker. An empty result "
        "means nothing is stored, not that nothing exists."
    )
    input_model = VectorSearchArgs
    output_model = RecallResult
    provider = None
    cache_class = None
    timeout_s = 5.0
    cost_requests = 0

    def __init__(
        self,
        memory: SemanticMemoryAPI,
        *,
        fallbacks: FallbacksConfig | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._memory = memory
        self._fallbacks = fallbacks or load_fallbacks()
        self._clock = clock or SystemClock()

    async def run(self, args: VectorSearchArgs) -> ToolResult:  # type: ignore[override]
        """Recall records; degrade visibly, never fail on an empty store.

        Raises:
            ara.errors.EmbedderMismatchError: The store was built with another embedder.
            ara.errors.MemoryStoreError: The store could not be read.
        """
        result = await self._memory.search(
            args.query,
            top_k=args.top_k,
            memory_filter=args.filter,
            include_embedding=args.include_embedding,
        )
        now = self._clock.now()
        clean = result.strategy in {"vector", "metadata"}
        penalty = (
            self._fallbacks.penalty(CHAIN, result.strategy)
            if result.strategy in {"relaxed_filters", "keyword"}
            else 0.0
        )
        return ToolResult(
            tool=SEARCH_TOOL,
            status=ToolStatus.OK if clean else ToolStatus.PARTIAL,
            data=result.model_dump(mode="json"),
            provenance=self._provenance(result, now),
            confidence_penalty=penalty,
        )

    @staticmethod
    def _provenance(result: RecallResult, now: datetime) -> tuple[Provenance, ...]:
        """One entry per recalled record; one for the store itself when nothing was recalled.

        The pipeline requires a source for every result, and an empty recall *did* consult a source:
        the memory store. The entry says so, at the lowest tier, with what the store held.
        """
        if not result.hits:
            return (
                Provenance(
                    tool=SEARCH_TOOL,
                    doc_type=DocType.MEMORY_RECORD,
                    tier=5,
                    retrieved_at=now,
                    snippet=f"semantic memory queried; no record matched (store holds "
                    f"{result.store_size} records)",
                ),
            )
        return tuple(
            Provenance(
                tool=SEARCH_TOOL,
                doc_type=DocType.MEMORY_RECORD,
                tier=hit.record.tier,
                url=hit.record.source_url,
                accession=hit.record.accession,
                retrieved_at=now,
                as_of=hit.record.date.date(),
                raw_hash=hit.record.content_hash,
                snippet=hit.record.content[:300],
            )
            for hit in result.hits
        )


class VectorDbStoreTool(BaseTool):
    """T07: persist a finding to semantic memory.

    Args:
        memory: The semantic-memory service.
        session_id: Default ``researcher_session`` for writes that do not state one.
        clock: Injected time source.
    """

    name = STORE_TOOL
    description = (
        "Persist a finding so later runs can recall it instead of re-fetching it. Give content and "
        "metadata: ticker, date (of the SOURCE information), source_type, confidence (0-1, "
        "required), verified (true only after the claim has been checked), and a source_url or "
        "accession so it can be cited again. Optional: period, chunk_type, chunk_key (stable "
        "identity of a passage across filings - a later filing with the same key supersedes the "
        "earlier), supersedes_id, ttl_days. Duplicates are not stored twice: identical content is "
        "skipped (or upgraded to verified), a near-duplicate updates the existing record, a "
        "restatement supersedes the old one. Statements go in as JSON objects with source_type "
        "financial_statement and are stored as structured records, not embedded. Returns the "
        "record id and what happened: created, updated, skipped or queued."
    )
    input_model = VectorStoreArgs
    output_model = StoreOutcome
    provider = None
    cache_class = None
    timeout_s = 10.0
    cost_requests = 0

    def __init__(
        self,
        memory: SemanticMemoryAPI,
        *,
        session_id: str | None = None,
        clock: Clock | None = None,
    ) -> None:
        self._memory = memory
        self._session = session_id
        self._clock = clock or SystemClock()

    async def run(self, args: VectorStoreArgs) -> ToolResult:  # type: ignore[override]
        """Write the finding under the memory write policy.

        Raises:
            ara.errors.SchemaValidationError: The content or metadata violates the record schema
                (for example a filing with neither URL nor accession).
            ara.errors.EmbedderMismatchError: The store was built with another embedder.
        """
        meta = args.metadata
        if meta.researcher_session is None and self._session is not None:
            meta = meta.model_copy(update={"researcher_session": self._session})
        outcome = await self._memory.store(args.content, meta)
        return ToolResult(
            tool=STORE_TOOL,
            status=ToolStatus.PARTIAL if outcome.status == "queued" else ToolStatus.OK,
            data=outcome.model_dump(mode="json"),
            provenance=(
                Provenance(
                    tool=STORE_TOOL,
                    doc_type=DocType.MEMORY_RECORD,
                    tier=meta.tier or 3,
                    retrieved_at=self._clock.now(),
                    as_of=meta.date.date(),
                    snippet=args.content[:300],
                ),
            ),
        )
