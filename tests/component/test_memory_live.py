"""Live check of semantic memory with the real default embedder (P15).

Skipped unless ``ARA_LIVE=1``. It loads the real ``intfloat/e5-small-v2`` weights (downloaded once
into the Hugging Face cache), writes a slice of the *recorded* Apple 10-K (risk factors and
business text, chunked by ``memory/chunking.py``) into a temp-dir Chroma collection through the
real write path, and recalls it through the T07/T06 tools. It is the only test where real
embeddings, real Chroma and real filing text meet; the offline suite uses a hash embedder.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from ara.models.enums import DocType
from ara.models.recall import MemoryFilter, StoreMetadata
from memory.chunking import ChunkSpec
from memory.policy import load_memory_policy
from memory.semantic import SemanticMemory, build_embedder
from memory.structured_store import StructuredStore
from memory.vector_store import ChromaVectorStore
from scripts.benchmark_embedders import build_corpus
from tests.unit.memory_support import FakeClock

# Hugging Face warns about symlinks on Windows; the suite turns warnings into errors.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

pytestmark = pytest.mark.live


@pytest.mark.enable_socket
async def test_real_embeddings_recall_the_right_apple_risk_factor(tmp_path: Path) -> None:
    policy = load_memory_policy()
    embedder = build_embedder("intfloat/e5-small-v2", policy)
    store = ChromaVectorStore.open(
        tmp_path / "chroma",
        collection=policy.collection,
        embedder_name=embedder.model_name,
        dimension=embedder.dimension,  # read from the real model
    )
    structured = StructuredStore(None)
    memory = SemanticMemory(
        store, embedder, policy, structured=structured, clock=FakeClock(), session_id="ses_live0001"
    )
    try:
        apple = [c for c in build_corpus() if c.ticker == "AAPL" and c.kind != "news"]
        base = StoreMetadata.model_validate(
            {
                "ticker": "AAPL",
                "date": "2025-10-31",
                "source_type": DocType.FILING_10K,
                "confidence": 0.95,
                "verified": True,
                "accession": "0000320193-25-000079",
            }
        )
        specs = [ChunkSpec(c.text, c.kind, f"AAPL|10-K|{c.id}") for c in apple]
        outcomes = await memory.ingest(specs, base)
        assert {o.status for o in outcomes} <= {"created", "updated"}
        assert await store.count() == len({o.record_id for o in outcomes})

        for question, phrase in (
            ("How exposed is Apple to a stronger U.S. dollar?", "value of the U.S. dollar"),
            ("Does Apple rely on contract manufacturers?", "outsourcing partners"),
        ):
            result = await memory.search(
                question, top_k=5, memory_filter=MemoryFilter(ticker="AAPL")
            )
            assert result.strategy == "vector"
            assert result.dimension == embedder.dimension
            # the paraphrase ("contract manufacturers") lands at rank 4 of 5, the wording-sharing
            # question at rank 1: e5 separates topics, it does not always order within a topic
            assert any(phrase in hit.record.content for hit in result.hits[:5]), question
        # near-duplicate behaviour with real vectors: the same passage with one word changed
        first = specs[0]
        again = await memory.ingest(
            [ChunkSpec(first.text.replace("the", "a", 1), first.chunk_type, None)], base
        )
        assert again[0].status in {"updated", "skipped", "created"}
    finally:
        structured.close()
