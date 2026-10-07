"""Tools T06 ``vector_db_search`` and T07 ``vector_db_store`` via the registry and executor (P15).

The acceptance test is the round trip: write through T07, read through T06, and get a record with
all nine fields the source specifies (id, content, embedding, ticker, source_type, date, confidence,
researcher_session, verified).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ara.errors import MemoryStoreError
from ara.models.enums import DocType, ToolStatus
from ara.models.recall import RecallResult, StoreOutcome
from tests.unit.memory_support import (
    CURRENCY,
    CYBER,
    NOW,
    SESSION,
    FakeClock,
    Rig,
    make_rig,
)
from tools.executor import ToolExecutor
from tools.tool_registry import ToolRegistry
from tools.vector_db import VectorDbSearchTool, VectorDbStoreTool

NINE = {
    "id", "content", "embedding", "ticker", "source_type", "date", "confidence",
    "researcher_session", "verified",
}  # fmt: skip


class Setup:
    def __init__(self, rig: Rig) -> None:
        self.rig = rig
        self.registry = ToolRegistry()
        clock = FakeClock()
        self.registry.register(VectorDbSearchTool(rig.memory, clock=clock))
        self.registry.register(VectorDbStoreTool(rig.memory, session_id=SESSION, clock=clock))
        self.executor = ToolExecutor(self.registry)

    async def store(self, content: str, **metadata: Any) -> Any:
        base = {
            "ticker": "MSFT",
            "date": "2025-07-30",
            "source_type": "10-K",
            "confidence": 0.9,
            "verified": True,
            "accession": "0000950170-25-100235",
        }
        return await self.executor.execute(
            "vector_db_store", {"content": content, "metadata": {**base, **metadata}}
        )

    async def search(self, query: str, **kw: Any) -> Any:
        return await self.executor.execute("vector_db_search", {"query": query, **kw})


@pytest.fixture
def tools(tmp_path: Path) -> Setup:
    return Setup(make_rig(tmp_path))


# ------------------------------ acceptance
async def test_store_then_search_returns_a_record_with_all_nine_source_fields(tools: Setup) -> None:
    stored = await tools.store(CYBER, chunk_type="risk_factor")
    assert stored.status is ToolStatus.OK
    assert StoreOutcome.model_validate(stored.data).status == "created"

    found = await tools.search(
        "cybersecurity breach of customer data", top_k=3, include_embedding=True
    )
    assert found.status is ToolStatus.OK
    hit = RecallResult.model_validate(found.data).hits[0]
    raw = json.loads(json.dumps(found.data["hits"][0]))  # what a model would actually receive
    assert set(raw["record"]) | {"embedding"} >= NINE
    assert raw["embedding"]
    assert len(raw["embedding"]) == tools.rig.embedder.dimension
    assert hit.record.id == StoreOutcome.model_validate(stored.data).record_id
    assert hit.record.content == CYBER
    assert (hit.record.ticker, hit.record.source_type, hit.record.verified) == (
        "MSFT", DocType.FILING_10K, True,
    )  # fmt: skip
    assert hit.record.researcher_session == SESSION  # filled from the tool's default
    assert hit.record.confidence == 0.9
    assert hit.record.date.isoformat().startswith("2025-07-30")


async def test_a_near_duplicate_written_through_the_tool_updates_instead_of_duplicating(
    tools: Setup,
) -> None:
    text = " ".join(f"term{i}" for i in range(40))
    first = await tools.store(text)
    second = await tools.store(text.replace("term7", "changed"), date="2025-08-05")
    assert StoreOutcome.model_validate(second.data).status == "updated"
    assert second.data["record_id"] == first.data["record_id"]
    assert second.data["near_duplicate_of"] == first.data["record_id"]
    assert await tools.rig.store.count() == 1


async def test_identical_content_is_skipped_through_the_tool(tools: Setup) -> None:
    await tools.store(CYBER)
    again = await tools.store(CYBER)
    assert again.status is ToolStatus.OK
    assert again.data["status"] == "skipped"


# ------------------------------ search status
async def test_a_clean_recall_is_ok_with_no_penalty_and_a_provenance_entry_per_hit(
    tools: Setup,
) -> None:
    await tools.store(CYBER, source_url="https://www.sec.gov/x.htm", tier=1)
    found = await tools.search("cybersecurity customer data networks")
    assert (found.status, found.confidence_penalty) == (ToolStatus.OK, 0.0)
    (prov,) = found.provenance
    assert prov.doc_type is DocType.MEMORY_RECORD
    assert prov.tier == 1
    assert prov.url == "https://www.sec.gov/x.htm"
    assert prov.accession == "0000950170-25-100235"
    assert prov.as_of is not None
    assert prov.as_of.isoformat() == "2025-07-30"
    assert prov.raw_hash is not None
    assert prov.snippet is not None
    assert prov.snippet.startswith("We face")


async def test_relaxed_filters_are_partial_with_the_configured_penalty(tools: Setup) -> None:
    await tools.store(CYBER)
    found = await tools.search(
        "cybersecurity customer data networks", filter={"ticker": "MSFT", "chunk_type": "qa_pair"}
    )
    assert found.status is ToolStatus.PARTIAL
    assert found.confidence_penalty == pytest.approx(0.05)
    assert found.data["strategy"] == "relaxed_filters"
    assert found.data["relaxed"] == ["chunk_type"]


async def test_the_keyword_fallback_is_partial_with_a_larger_penalty(tmp_path: Path) -> None:
    strict = Setup(make_rig(tmp_path, min_similarity=0.99))
    await strict.store(CURRENCY)
    found = await strict.search("foreign currency exchange")
    assert found.status is ToolStatus.PARTIAL
    assert found.confidence_penalty == pytest.approx(0.10)
    assert found.data["strategy"] == "keyword"


async def test_an_empty_recall_is_a_disclosed_absence_not_an_error(tools: Setup) -> None:
    found = await tools.search("anything about Tesla", filter={"ticker": "TSLA"})
    assert found.status is ToolStatus.PARTIAL
    assert found.data["hits"] == []
    assert found.data["strategy"] == "empty"
    assert found.data["disclosures"] == ["semantic memory is empty"]
    assert found.confidence_penalty == 0.0
    (prov,) = found.provenance  # the store itself was consulted
    assert prov.snippet is not None
    assert "no record matched" in prov.snippet
    assert prov.tier == 5


async def test_a_statement_is_stored_and_recalled_by_metadata(tools: Setup) -> None:
    payload = json.dumps({"ticker": "MSFT", "fiscal_label": "FY2025", "metrics": {"Revenue": "1"}})
    stored = await tools.store(
        payload,
        source_type="financial_statement",
        accession=None,
        source_url="https://data.sec.gov/x",
        chunk_key="MSFT|income-statement|FY2025|sec_xbrl",
    )
    assert stored.status is ToolStatus.OK
    found = await tools.search(
        "Microsoft income statement",
        filter={"ticker": "MSFT", "source_type": "financial_statement"},
    )
    assert found.status is ToolStatus.OK
    assert found.data["strategy"] == "metadata"
    assert found.data["hits"][0]["match"] == "metadata"


async def test_searches_are_never_cached(tools: Setup) -> None:
    await tools.store(CYBER)
    first = await tools.search("cybersecurity customer data networks")
    await tools.store(CURRENCY)
    second = await tools.search("cybersecurity customer data networks")
    assert not first.cache_hit
    assert not second.cache_hit


# ------------------------------ errors and edges
async def test_a_schema_violation_is_an_error_result_naming_the_field(tools: Setup) -> None:
    result = await tools.store(CYBER, accession=None, source_url=None)
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "no url or accession" in result.error


async def test_arguments_are_validated_before_the_tool_runs(tools: Setup) -> None:
    bad_k = await tools.search("cybersecurity", top_k=0)
    short = await tools.search("a")
    bad_conf = await tools.store(CYBER, confidence=1.5)
    for result in (bad_k, short, bad_conf):
        assert result.status is ToolStatus.ERROR


async def test_a_write_to_an_unavailable_store_is_partial_and_queued(tools: Setup) -> None:
    async def broken(*args: object, **kwargs: object) -> None:
        raise MemoryStoreError("simulated: store locked")

    tools.rig.store.upsert = broken  # type: ignore[method-assign]
    result = await tools.store(CYBER)
    assert result.status is ToolStatus.PARTIAL
    assert result.data["status"] == "queued"
    assert len(tools.rig.queue) == 1


async def test_a_write_with_no_session_anywhere_is_an_error(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.memory._session = None
    registry = ToolRegistry()
    registry.register(VectorDbStoreTool(rig.memory))  # no default session either
    executor = ToolExecutor(registry)
    result = await executor.execute(
        "vector_db_store",
        {
            "content": CYBER,
            "metadata": {
                "ticker": "MSFT", "date": "2025-07-30", "source_type": "10-K",
                "confidence": 0.9, "accession": "0000950170-25-100235",
            },
        },
    )  # fmt: skip
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "researcher_session is required" in result.error


# ------------------------------ contract
def test_the_tools_are_local_uncached_and_published_with_strict_schemas() -> None:
    for tool in (VectorDbSearchTool, VectorDbStoreTool):
        assert tool.provider is None
        assert tool.cache_class is None
        assert tool.cost_requests == 0
        schema = tool.published_schema()
        assert schema["additionalProperties"] is False
    assert set(VectorDbSearchTool.published_schema()["properties"]) == {
        "query", "top_k", "filter", "include_embedding",
    }  # fmt: skip
    assert set(VectorDbStoreTool.published_schema()["properties"]) == {"content", "metadata"}
    assert "call this first" in VectorDbSearchTool.description.lower()


def test_the_registry_resolves_both_as_local_tools(tools: Setup) -> None:
    for name, seconds in (("vector_db_search", 5.0), ("vector_db_store", 10.0)):
        spec = tools.registry.spec(name)
        assert spec.is_local
        assert spec.timeout_s == seconds
        assert spec.fallbacks == ()
    assert NOW.year == 2026
