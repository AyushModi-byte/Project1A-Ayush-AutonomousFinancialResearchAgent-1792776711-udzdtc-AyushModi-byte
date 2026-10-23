"""Shared helpers and fixtures for test_sec_client and its parts (split in P57)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import respx

from ara.cache import SqliteCache
from ara.config import BudgetsConfig, ProviderBudget, load_budgets_config, load_ttl_config
from ara.errors import (
    CacheError,
)
from ara.ratelimit import ProviderRateLimiter
from tests.component.sec_support import sec_settings
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.sec_client import (
    EdgarClient,
)

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBS_URL = "https://data.sec.gov/submissions/CIK0000320193.json"
DOC_URL = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm"
TICKERS = {
    "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    "1": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"},
}


def budgets(sec_rps: float | None = 5.0) -> BudgetsConfig:
    """The shipped budgets file with its providers replaced, so everything else stays valid.

    ``sec_rps=None`` leaves ``sec`` out entirely, which models a limiter that does not pace SEC.
    """
    providers: dict[str, ProviderBudget] = {}
    if sec_rps is not None:
        providers["sec"] = ProviderBudget(requests_per_second=sec_rps, evidence="test")
    return load_budgets_config().model_copy(update={"providers": providers})


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleeper(clock: FakeClock) -> FakeSleeper:
    return FakeSleeper(clock)


@pytest.fixture
def limiter(clock: FakeClock, sleeper: FakeSleeper) -> ProviderRateLimiter:
    return ProviderRateLimiter(budgets(5.0), clock=clock, sleeper=sleeper)


@pytest.fixture
def cache(clock: FakeClock) -> Iterator[SqliteCache]:
    """An in-memory cache using the shipped TTL file, closed afterwards."""
    with SqliteCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as store:
        yield store


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as mock:
        yield mock


@asynccontextmanager
async def make(
    clock: FakeClock, limiter: ProviderRateLimiter | None, **kwargs: Any
) -> AsyncIterator[EdgarClient]:
    """Build a client over a plain injected :class:`httpx.AsyncClient`.

    The httpx client deliberately carries no ``User-Agent`` of ours, to prove the EDGAR client
    supplies it per request rather than trusting its caller's client.
    """
    settings = kwargs.pop("settings", None) or sec_settings()
    async with httpx.AsyncClient() as http:
        yield EdgarClient(settings, http=http, limiter=limiter, clock=clock, **kwargs)


# =========================================================================== error classification
RATE_BODY = "Your Request Rate Threshold Exceeded: please slow down."
UA_BODY = "Your Request Originates from an Undeclared Automated Tool"


class Endless(httpx.AsyncByteStream):
    """A body with no declared length that never ends, counting what the client pulled."""

    def __init__(self) -> None:
        self.pulled = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(100_000):
            self.pulled += 1
            yield b"x" * 1024


class BrokenCache(SqliteCache):
    """A cache whose every operation fails, to prove a cache fault costs a request, not a result."""

    def get(self, key: str, *, allow_stale: bool = False) -> Any:
        raise CacheError("read failed")

    def set(self, key: str, **kwargs: Any) -> Any:
        raise CacheError("write failed")


@pytest.fixture
def broken_cache(clock: FakeClock) -> Iterator[BrokenCache]:
    with BrokenCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as store:
        yield store


# =========================================================================== submissions
def submissions_doc(
    *, forms: list[tuple[str, str, str]] | None = None, older: list[dict[str, str]] | None = None
) -> dict[str, Any]:
    rows = forms or [("0000320193-25-000079", "10-K", "2025-10-31")]
    return {
        "cik": "320193",
        "name": "Apple Inc.",
        "sic": "3571",
        "sicDescription": "Electronic Computers",
        "fiscalYearEnd": "0926",
        "exchanges": ["Nasdaq"],
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": [r[0] for r in rows],
                "form": [r[1] for r in rows],
                "filingDate": [r[2] for r in rows],
                "reportDate": ["2025-09-27"] * len(rows),
                "primaryDocument": ["aapl.htm"] * len(rows),
            },
            "files": older or [],
        },
    }


OLDER = {
    "name": "CIK0000320193-submissions-001.json",
    "filingFrom": "1994-01-26",
    "filingTo": "2015-09-08",
}
OLDER_URL = "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json"

__all__ = [
    "DOC_URL",
    "OLDER",
    "OLDER_URL",
    "RATE_BODY",
    "SUBS_URL",
    "TICKERS",
    "TICKERS_URL",
    "UA_BODY",
    "BrokenCache",
    "Endless",
    "broken_cache",
    "budgets",
    "cache",
    "clock",
    "limiter",
    "make",
    "router",
    "sleeper",
    "submissions_doc",
]
