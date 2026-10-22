"""Five tasks writing to one shared Chroma store at the same time (P50; stress).

Whole-run tests give every offline run its own data directory, so they say nothing about the one
shared resource a service would have: the long-term memory. These tests drive one real Chroma
collection from five tasks, each writing its own company's passages plus one passage that every task
writes (the duplicate path), while other tasks search.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from ara.models.recall import MemoryFilter
from tests.unit.memory_support import Rig, make_rig, meta

pytestmark = pytest.mark.stress

TICKERS = ("MSFT", "AAPL", "NVDA", "TSLA", "AMZN")
PER_TASK = 8
SHARED = "The registrant's fiscal year ends on the last day of June and is reported annually."


def passage(ticker: str, n: int) -> str:
    return (
        f"{ticker} segment {n}: revenue from product line {n} changed year over year for {ticker}."
    )


async def writer(rig: Rig, ticker: str) -> list[str]:
    statuses: list[str] = []
    for n in range(PER_TASK):
        out = await rig.memory.store(passage(ticker, n), meta(ticker=ticker))
        statuses.append(out.status)
        await asyncio.sleep(0)
    out = await rig.memory.store(SHARED, meta(ticker="MSFT"))
    statuses.append(out.status)
    return statuses


async def test_concurrent_writers_lose_nothing_and_never_mix_companies(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    results = await asyncio.gather(*(writer(rig, t) for t in TICKERS))
    assert all(s.count("created") >= PER_TASK for s in results)
    records = await rig.memory.list_records(limit=1000)
    for ticker in TICKERS:
        own = [r for r in records if r.ticker == ticker and "segment" in r.content]
        assert len(own) == PER_TASK, ticker
        assert all(ticker in r.content for r in own)  # no other task's text under this ticker
    found = await rig.memory.search(
        "product line revenue", top_k=5, memory_filter=MemoryFilter(ticker="NVDA")
    )
    assert found.hits
    assert {h.record.ticker for h in found.hits} == {"NVDA"}


async def test_the_same_passage_written_by_five_tasks_is_stored_once(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    outcomes = await asyncio.gather(*(rig.memory.store(SHARED, meta()) for _ in TICKERS))
    stored = [r for r in await rig.memory.list_records(limit=1000) if r.content == SHARED]
    assert len(stored) == 1
    assert [o.status for o in outcomes].count("created") == 1
    assert {o.record_id for o in outcomes} == {stored[0].id}


async def test_reads_during_writes_return_whole_records(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    for n in range(PER_TASK):
        await rig.memory.store(passage("MSFT", n), meta())

    async def reader() -> int:
        total = 0
        for _ in range(PER_TASK):
            got = await rig.memory.search(
                "product line revenue", top_k=3, memory_filter=MemoryFilter(ticker="MSFT")
            )
            assert all(h.record.content and h.record.ticker == "MSFT" for h in got.hits)
            total += len(got.hits)
            await asyncio.sleep(0)
        return total

    reads = asyncio.gather(*(reader() for _ in range(3)))
    writes = asyncio.gather(*(writer(rig, t) for t in TICKERS[1:]))
    totals, _ = await asyncio.gather(reads, writes)
    assert all(t > 0 for t in totals)
