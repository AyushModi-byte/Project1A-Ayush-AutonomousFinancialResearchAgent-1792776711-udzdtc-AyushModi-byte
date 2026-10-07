"""Builders and doubles for the semantic-memory tests (P15).

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only there.

:class:`HashEmbedder` is a deterministic bag-of-words embedder: each word is hashed into one of
``dim`` buckets and the count vector is L2-normalised. It is not a language model - texts that
share words are similar, texts that share none are orthogonal - which is exactly what the store,
dedupe and ranking tests need: *predictable* similarity, with no network and no torch. Retrieval
*quality* of real models is measured by the benchmark script, not here.
"""

from __future__ import annotations

import math
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ara.models.enums import DocType
from ara.models.primitives import Period
from ara.models.recall import StoreMetadata
from memory.embeddings import EmbeddingError
from memory.policy import MemoryPolicy, load_memory_policy
from memory.semantic import SemanticMemory
from memory.structured_store import StructuredStore
from memory.vector_store import ChromaVectorStore
from memory.write_queue import WriteQueue

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
ACCESSION = "0000950170-25-100235"
SESSION = "ses_test0001"


class FakeClock:
    """A settable clock (the repo's ``Clock`` protocol)."""

    def __init__(self, now: datetime = NOW) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return 0.0

    def advance(self, **kwargs: float) -> None:
        self._now += timedelta(**kwargs)


class HashEmbedder:
    """Deterministic bag-of-words embedder (see module docstring)."""

    def __init__(self, dim: int = 256, name: str = "test/hash-embedder") -> None:
        self._dim = dim
        self._name = name
        self.calls = 0
        self.fail = False

    @property
    def model_name(self) -> str:
        return self._name

    @property
    def dimension(self) -> int:
        return self._dim

    def _vec(self, text: str) -> list[float]:
        if not text.strip():
            raise EmbeddingError("empty text")
        counts = [0.0] * self._dim
        for word in text.lower().split():
            counts[zlib.crc32(word.strip(".,;:()\"'").encode()) % self._dim] += 1.0
        norm = math.sqrt(sum(c * c for c in counts)) or 1.0
        return [c / norm for c in counts]

    async def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.fail:
            raise EmbeddingError("simulated embedding failure")
        return [self._vec(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed_documents([text]))[0]


@dataclass
class Rig:
    """A memory over a temp-dir Chroma collection, with its parts exposed."""

    memory: SemanticMemory
    store: ChromaVectorStore
    structured: StructuredStore
    embedder: HashEmbedder
    clock: FakeClock
    queue: WriteQueue
    policy: MemoryPolicy
    path: Path


def make_rig(
    tmp_path: Path,
    *,
    embedder: HashEmbedder | None = None,
    clock: FakeClock | None = None,
    policy: MemoryPolicy | None = None,
    reranker: object | None = None,
    min_similarity: float | None = None,
) -> Rig:
    pol = policy or load_memory_policy()
    if min_similarity is not None:
        floor = pol.retrieval.min_similarity.model_copy(update={"default": min_similarity})
        retrieval = pol.retrieval.model_copy(update={"min_similarity": floor})
        pol = pol.model_copy(update={"retrieval": retrieval})
    emb = embedder or HashEmbedder()
    clk = clock or FakeClock()
    path = tmp_path / "chroma"
    store = ChromaVectorStore.open(
        path, collection=pol.collection, embedder_name=emb.model_name, dimension=emb.dimension
    )
    structured = StructuredStore(None, pol.structured_table)
    queue = WriteQueue(tmp_path / "queue.jsonl")
    memory = SemanticMemory(
        store,
        emb,
        pol,
        structured=structured,
        reranker=reranker,  # type: ignore[arg-type]
        queue=queue,
        clock=clk,
        session_id=SESSION,
    )
    rig = Rig(memory, store, structured, emb, clk, queue, pol, path)
    OPEN_RIGS.append(rig)
    return rig


#: Rigs opened by a test; ``tests/unit/conftest.py`` closes them so no SQLite handle leaks.
OPEN_RIGS: list[Rig] = []


def meta(**overrides: object) -> StoreMetadata:
    """A valid 10-K finding's metadata, with any field overridden."""
    base: dict[str, object] = {
        "ticker": "MSFT",
        "date": datetime(2025, 7, 30, tzinfo=UTC),
        "source_type": DocType.FILING_10K,
        "confidence": 0.9,
        "verified": True,
        "accession": ACCESSION,
        "source_url": "https://www.sec.gov/Archives/edgar/data/789019/msft-10k.htm",
    }
    base.update(overrides)
    return StoreMetadata.model_validate(base)


def period(label: str = "FY2025") -> Period:
    from datetime import date

    from ara.models.enums import FiscalConvention

    year = int(label[2:6])
    return Period(
        start=date(year - 1, 7, 1),
        end=date(year, 6, 30),
        fiscal_label=label,
        convention=FiscalConvention.FISCAL_JUL_JUN,
    )


CYBER = (
    "We face cybersecurity threats including attempts to gain unauthorized access to our "
    "networks, cloud services and customer data, and a material breach could harm our reputation."
)
CURRENCY = (
    "Fluctuations in foreign currency exchange rates affect our reported revenue and operating "
    "income because a significant share of our sales is denominated in currencies other than "
    "the US dollar."
)
CLOUD = (
    "Azure and other cloud services revenue grew as customers moved workloads to the cloud and "
    "adopted our artificial intelligence services at scale."
)
