"""Shared helpers and fixtures for test_sec_tool and its parts (split in P57)."""

from __future__ import annotations

import re
from datetime import date

from tests.component.sec_support import (
    make_tool,
    replay,
    run_tool,
)
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.sec_models import SecFilingData, TextChunk

#: What each recorded 10-K is, as observed on 2026-10-04. (accession, period, URL tail)
FILINGS = {
    "TSLA": ("0001628280-26-003952", date(2025, 12, 31), "tsla-20251231.htm"),
    "AAPL": ("0000320193-25-000079", date(2025, 9, 27), "aapl-20250927.htm"),
    "NVDA": ("0001045810-26-000021", date(2026, 1, 25), "nvda-20260125.htm"),
    "MSFT": ("0001193125-26-323660", date(2026, 6, 30), "msft-20260630.htm"),
    "PLTR": ("0001321655-26-000011", date(2025, 12, 31), "pltr-20251231.htm"),
}
#: Plausible bounds on the number of separately-headlined risk factors in each filing.
RISK_FACTOR_RANGE = {
    "TSLA": (35, 46),
    "AAPL": (22, 32),
    "NVDA": (20, 30),
    "MSFT": (15, 26),
    "PLTR": (70, 95),
}
ACCESSION_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")


async def fetch(
    clock: FakeClock, sleeper: FakeSleeper, cassettes: tuple[str, ...], **args: object
) -> tuple[SecFilingData, object, list[str]]:
    """Run the tool against ``cassettes`` and return (typed data, ToolResult, URLs requested)."""
    with replay("registry", *cassettes) as played:
        async with make_tool(clock, sleeper) as tool:
            result = await run_tool(tool, **args)
    return SecFilingData.model_validate(result.data), result, played.urls()


async def all_risk_factors(
    clock: FakeClock, sleeper: FakeSleeper, ticker: str
) -> tuple[list[TextChunk], int]:
    """Page through every risk factor of ``ticker``'s 10-K; return them and the page count.

    Paging is the only way to reach all of PLTR's, whose section (297 k characters) is larger
    than the 200 k ceiling on ``max_chars`` — which is exactly why the paging contract exists.
    """
    chunks: list[TextChunk] = []
    pages = 0
    offset = 0
    with replay("registry", ticker):
        async with make_tool(clock, sleeper) as tool:
            while True:
                result = await run_tool(
                    tool,
                    ticker=ticker,
                    filing_type="10-K",
                    section="risk_factors",
                    max_chars=200_000,
                    chunk_offset=offset,
                )
                section = SecFilingData.model_validate(result.data).section
                assert section is not None
                chunks.extend(section.chunks)
                pages += 1
                if section.next_chunk_offset is None:
                    return chunks, pages
                offset = section.next_chunk_offset


__all__ = ["ACCESSION_RE", "FILINGS", "RISK_FACTOR_RANGE", "all_risk_factors", "fetch"]
