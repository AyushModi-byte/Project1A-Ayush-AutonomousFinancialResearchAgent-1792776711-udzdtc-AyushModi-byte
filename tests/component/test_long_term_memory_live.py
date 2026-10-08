"""Live check of the long-term memory service with the real default embedder (P19).

Skipped unless ``ARA_LIVE=1``. Loads the real ``intfloat/e5-small-v2`` weights (cached by the
Hugging Face hub), writes the *recorded* Apple 10-K (chunked by ``memory/chunking.py``) through the
service's own write path, and asks for it back the way an executor would. It measures what the
offline suite cannot: whether the substitution query clears the real embedder's similarity floor
(TD-102) and whether a section memory does not hold is refused.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from ara.models.enums import DocType, EvidenceKind, FiscalConvention
from ara.models.evidence import Evidence
from ara.models.primitives import Period, Provenance
from memory.policy import load_memory_policy
from memory.recall_policy import load_recall_policy
from memory.semantic import SemanticMemory, build_embedder
from memory.service import LongTermMemory
from memory.structured_store import StructuredStore
from memory.vector_store import ChromaVectorStore
from scripts.benchmark_embedders import build_corpus
from tests.unit.memory_support import FakeClock

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

pytestmark = pytest.mark.live

FY2025 = Period(
    start=date(2024, 9, 29),
    end=date(2025, 9, 27),
    fiscal_label="FY2025",
    convention=FiscalConvention.FISCAL_OCT_SEP,
)


@pytest.mark.enable_socket
async def test_real_embeddings_answer_a_filing_section_from_memory(tmp_path: Path) -> None:
    policy = load_memory_policy()
    embedder = build_embedder("intfloat/e5-small-v2", policy)
    store = ChromaVectorStore.open(
        tmp_path / "chroma",
        collection=policy.collection,
        embedder_name=embedder.model_name,
        dimension=embedder.dimension,
    )
    structured = StructuredStore(None)
    clock = FakeClock()
    memory = SemanticMemory(
        store, embedder, policy, structured=structured, clock=clock, session_id="ses_live0001"
    )
    ltm = LongTermMemory(memory, load_recall_policy(), session_id="ses_live0001", clock=clock)
    try:
        apple = [c for c in build_corpus() if c.ticker == "AAPL" and c.kind == "risk_factor"]
        assert apple, "the recorded Apple 10-K should yield risk-factor chunks"
        provenance = Provenance(
            tool="sec_filing_search",
            doc_type=DocType.FILING_10K,
            tier=1,
            url="https://www.sec.gov/Archives/edgar/data/320193/aapl-20250927.htm",
            accession="0000320193-25-000079",
            retrieved_at=datetime(2026, 10, 7, tzinfo=UTC),
            as_of=date(2025, 10, 31),
        )
        evidence = [
            Evidence(
                evidence_id=f"E{n}",
                kind=EvidenceKind.TEXTUAL,
                entity_id="AAPL",
                text=c.text,
                period=FY2025,
                as_of=datetime(2025, 10, 31, tzinfo=UTC),
                source=provenance,
                extraction_confidence=0.95,
            )
            for n, c in enumerate(apple, start=1)
        ]
        written = await ltm.write_incremental(evidence)
        assert written.written == len(evidence)
        # The service writes prose evidence without section keys, so give the same passages the
        # chunker's key (as T07's ingest does) and ask for the section.
        records = await store.list_records()
        for record in records:
            await store.update_record(
                record.model_copy(update={"chunk_key": f"AAPL|10-K|item_1a|{record.id}"})
            )
        args = {"ticker": "AAPL", "filing_type": "10-K", "year": 2025, "section": "risk_factors"}
        found = await ltm.lookup_before_call("sec_filing_search", args)
        assert found.substitution is not None, found.reason
        assert {e.entity_id for e in found.substitution.evidence} == {"AAPL"}
        assert all(e.source.accession == provenance.accession for e in found.substitution.evidence)
        assert ltm.ledger.snapshot().total_calls_avoided == 1
        other = await ltm.lookup_before_call("sec_filing_search", {**args, "section": "mdna"})
        assert other.substitution is None
    finally:
        structured.close()
