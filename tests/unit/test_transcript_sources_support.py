"""Shared helpers and fixtures for test_transcript_sources and its parts (split in P57)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import httpx
import respx

from ara.budget import BudgetGovernor
from ara.config import load_budgets_config
from ara.fiscal import FiscalCalendar, FiscalQuarter, fiscal_quarter
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.component.transcript_support import RECORDED_AT, transcript_settings
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.search_tiers import load_publisher_tiering
from tools.sec_client import EdgarClient
from tools.sec_index import FilingRecord, Submissions
from tools.transcript_fmp import TOOL_NAME, FmpTranscriptAdapter
from tools.transcript_rights import TranscriptSources
from tools.transcript_sec import (
    SecSubstituteSource,
)
from tools.transcript_web import IssuerPageSource
from tools.web_fetch import PageFetcher

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "earnings_transcript"


# =========================================================================== FMP
@asynccontextmanager
async def fmp_adapter(
    sleeper: FakeSleeper, **settings: object
) -> AsyncIterator[tuple[FmpTranscriptAdapter, BudgetGovernor]]:
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = load_budgets_config()
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    guard = ProviderGuard("fmp", governor=governor, limiter=limiter)
    async with httpx.AsyncClient() as client:
        try:
            http = ProviderHttp("fmp", guard, client, tool=TOOL_NAME)
            yield FmpTranscriptAdapter(http, transcript_settings(**settings)), governor
        finally:
            store.close()


ROW = {
    "symbol": "NWND",
    "quarter": 2,
    "year": 2027,
    "date": "2027-07-29 17:00:00",
    "content": "Operator: Good day.\nAlice Brown: Welcome.",
}


# =========================================================================== the issuer's page
CALENDAR = FiscalCalendar("NWND", 12)
Q2_2027 = fiscal_quarter(CALENDAR, 2027, 2)  # April-June 2027
STANDALONE = (FIXTURES / "standalone_layout.txt").read_text(encoding="utf-8")


def page_html(title: str, body: str) -> str:
    lines = "".join(f"<p>{line}</p>" for line in body.split("\n") if line.strip())
    return (
        f"<html><head><title>{title}</title></head>"
        f"<body><nav>Home</nav><div>{lines}</div></body></html>"
    )


def policy(**more: object) -> TranscriptSources:
    entry = {
        "ticker": "NWND",
        "label": "Northwind investor relations",
        "host": "www.northwind.example",
        "path_prefix": "/investor/events/",
        "basis": "issuer_published",
        "url_templates": ["https://www.northwind.example/investor/events/fy-{fy}/q{q}-call"],
        **more,
    }
    notice = {"basis": "b", "store_full_text": False, "max_quote_words": 75, "note": "n"}
    return TranscriptSources.model_validate(
        {
            "version": 1,
            "rights": dict.fromkeys(("fmp", "web", "sec_filings", "memory"), notice),
            "web": {"enabled": True, "allow": [entry], "review_needed": []},
        }
    )


URL = "https://www.northwind.example/investor/events/fy-2027/q2-call"


def stand_up_site(
    *, title: str, body: str = STANDALONE, status: int = 200, robots: str = ""
) -> None:
    respx.get("https://www.northwind.example/robots.txt").mock(
        return_value=httpx.Response(200, text=robots) if robots else httpx.Response(404)
    )
    respx.get(URL).mock(
        return_value=httpx.Response(
            status, text=page_html(title, body), headers={"content-type": "text/html"}
        )
    )


@asynccontextmanager
async def issuer_source(**fetcher_options: object) -> AsyncIterator[IssuerPageSource]:
    async with httpx.AsyncClient() as client:
        fetcher = PageFetcher(client, clock=FakeClock(RECORDED_AT), **fetcher_options)  # type: ignore[arg-type]
        yield IssuerPageSource(fetcher, policy(), load_publisher_tiering())


GOOD_TITLE = "Northwind Instruments Fiscal Year 2027 Second Quarter Earnings Conference Call"


# =========================================================================== SEC substitute
@asynccontextmanager
async def sec(sleeper: FakeSleeper) -> AsyncIterator[tuple[EdgarClient, SecSubstituteSource]]:
    clock = sleeper.clock
    clock._now = RECORDED_AT
    limiter = ProviderRateLimiter(load_budgets_config(), clock=clock, sleeper=sleeper)
    async with httpx.AsyncClient() as http:
        edgar = EdgarClient(transcript_settings(), http=http, limiter=limiter, clock=clock)
        yield edgar, SecSubstituteSource(edgar, clock=clock)


def quarter(ticker: str, month: int, year: int, number: int) -> FiscalQuarter:
    return fiscal_quarter(FiscalCalendar(ticker, month), year, number)


# =========================================================================== selection rules
def record(
    form: str, filed: str, *, report: str | None = None, items: str | None = None
) -> FilingRecord:
    return FilingRecord(
        accession=f"0000000001-26-{abs(hash((form, filed, report))) % 900000 + 100000:06d}",
        form=form,
        filing_date=date.fromisoformat(filed),
        report_date=date.fromisoformat(report) if report else None,
        primary_document="x.htm",
        items=items,
    )


def subs(*filings: FilingRecord) -> Submissions:
    return Submissions(cik="0000000001", name="Test Co", filings=filings)


Q3 = quarter("AAPL", 9, 2026, 3)  # ends 2026-06-30

__all__ = [
    "CALENDAR",
    "FIXTURES",
    "GOOD_TITLE",
    "Q2_2027",
    "Q3",
    "ROW",
    "STANDALONE",
    "URL",
    "fmp_adapter",
    "issuer_source",
    "page_html",
    "policy",
    "quarter",
    "record",
    "sec",
    "stand_up_site",
    "subs",
]
