"""Real tool outputs for the normalisation tests: each tool run once over recordings (P27).

Every payload returned here is what the production tool produced from responses a provider actually
sent (cassettes recorded by P07-P13). Nothing is typed in: the evidence tests assert what the
normaliser does with *those* payloads. Results are cached per process, because the tools are
deterministic over a cassette and re-running them would only slow the suite.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only here.
"""

from __future__ import annotations

from typing import Any

from ara.models.evidence import ToolResult
from tests.component import fin_support, sec_support
from tests.component.peer_support import MATRIX
from tests.component.peer_support import make_rig as peer_rig
from tests.component.peer_support import replay as peer_replay
from tests.component.profile_support import CASSETTES as PROFILE_CASSETTES
from tests.component.profile_support import make_rig as profile_rig
from tests.component.profile_support import replay as profile_replay
from tests.component.search_support import make_rig as search_rig
from tests.component.search_support import replay as search_replay
from tests.component.transcript_support import make_rig as transcript_rig
from tests.component.transcript_support import replay as transcript_replay
from tests.fixtures.tools import FakeClock, FakeSleeper

__all__ = [
    "financial_data",
    "financial_ratios",
    "news_sentiment",
    "peer_matrix",
    "profile",
    "sec_facts",
    "sec_section",
    "transcript",
    "web_search",
]

_CACHE: dict[str, ToolResult] = {}


def _sleeper() -> FakeSleeper:
    return FakeSleeper(FakeClock())


async def financial_data(ticker: str = "MSFT") -> ToolResult:
    """T04: five fiscal years of annual income statements from FMP, SEC XBRL and Yahoo."""
    key = f"fin:{ticker}"
    if key not in _CACHE:
        clock = FakeClock()
        sleeper = FakeSleeper(clock)
        names = {
            "MSFT": ["fmp__MSFT__income__A", "yahoo__MSFT__income__A", "sec_xbrl__MSFT"],
            "NVDA": ["fmp__NVDA__income__A", "yahoo__NVDA__income__A"],
        }[ticker]
        with fin_support.replay(*names, fin_support.REGISTRY):
            async with fin_support.make_rig(clock, sleeper) as rig:
                _CACHE[key] = await fin_support.run(
                    rig.tool,
                    ticker=ticker,
                    statement_type="income",
                    period="annual",
                    years=5,
                    providers=["fmp", "yahoo"]
                    if ticker == "NVDA"
                    else ["fmp", "sec_xbrl", "yahoo"],
                )
    return _CACHE[key]


async def financial_ratios(ticker: str = "MSFT") -> ToolResult:
    """T04: annual ratios (margins, current ratio), some reported by the provider, some derived."""
    key = f"ratios:{ticker}"
    if key not in _CACHE:
        clock = FakeClock()
        sleeper = FakeSleeper(clock)
        names = [f"fmp__{ticker}__ratios__A", f"yahoo__{ticker}__ratios__A"]
        with fin_support.replay(*names, fin_support.REGISTRY):
            async with fin_support.make_rig(clock, sleeper) as rig:
                _CACHE[key] = await fin_support.run(
                    rig.tool,
                    ticker=ticker,
                    statement_type="ratios",
                    period="annual",
                    years=5,
                    providers=["fmp", "yahoo"],
                )
    return _CACHE[key]


async def sec_section(ticker: str = "NVDA", section: str = "risk_factors") -> ToolResult:
    """T01: a section of the latest 10-K, split into chunks with spans."""
    key = f"sec:{ticker}:{section}"
    if key not in _CACHE:
        clock = FakeClock()
        sleeper = FakeSleeper(clock)
        with sec_support.replay("registry", ticker):
            async with sec_support.make_tool(clock, sleeper) as tool:
                _CACHE[key] = await sec_support.run_tool(
                    tool, ticker=ticker, filing_type="10-K", section=section, max_chars=200_000
                )
    return _CACHE[key]


async def sec_facts() -> ToolResult:
    """T01: Palantir's XBRL concepts, with the filings that reported each period."""
    if "sec:facts" not in _CACHE:
        clock = FakeClock()
        sleeper = FakeSleeper(clock)
        with sec_support.replay("registry", "PLTR_facts"):
            async with sec_support.make_tool(clock, sleeper) as tool:
                _CACHE["sec:facts"] = await sec_support.run_tool(
                    tool,
                    ticker="PLTR",
                    filing_type="10-K",
                    concepts=[
                        "RevenueFromContractWithCustomerExcludingAssessedTax",
                        "AccruedLiabilitiesCurrent",
                    ],
                )
    return _CACHE["sec:facts"]


async def transcript(which: str = "aapl_q3") -> ToolResult:
    """T03: Apple's fiscal Q3 2026 (the SEC 8-K release substitute) or NVIDIA's fiscal Q2 2026."""
    if f"tr:{which}" not in _CACHE:
        args, cassette = {
            "aapl_q3": (
                {
                    "ticker": "AAPL",
                    "quarter": "Q3",
                    "year": 2026,
                    "sources": ["web", "sec_filings"],
                },
                "sec__AAPL_FY2026Q3",
            ),
            "nvda_q2": (
                {
                    "ticker": "NVDA",
                    "quarter": "Q2",
                    "year": 2026,
                    "sources": ["web", "sec_filings"],
                },
                "sec__NVDA_FY2026Q2",
            ),
        }[which]
        async with transcript_rig(_sleeper()) as rig:
            with transcript_replay(cassette):
                _CACHE[f"tr:{which}"] = await rig.executor.execute("earnings_transcript", args)
    return _CACHE[f"tr:{which}"]


async def web_search() -> ToolResult:
    """T02: Tavily's recorded answer for 'Microsoft Azure growth fiscal 2026'."""
    if "web" not in _CACHE:
        async with search_rig(_sleeper()) as rig:
            with search_replay("tavily__basic"):
                _CACHE["web"] = await rig.executor.execute(
                    "web_search", {"query": "Microsoft Azure growth fiscal 2026"}
                )
    return _CACHE["web"]


async def news_sentiment() -> ToolResult:
    """T05: a week of recorded 'Tesla recalls' news, scored."""
    if "news" not in _CACHE:
        from tests.component.test_news_sentiment_component import rig as news_rig

        async with news_rig(_sleeper()) as r:
            with search_replay("tavily__news_week"):
                _CACHE["news"] = await r.executor.execute(
                    "news_sentiment",
                    {"query": "Tesla recalls", "num_articles": 7, "lookback_days": 7},
                )
    return _CACHE["news"]


async def profile(ticker: str = "MSFT") -> ToolResult:
    """T08: a company profile from SEC and FMP, every field with its origin."""
    key = f"profile:{ticker}"
    if key not in _CACHE:
        async with profile_rig(_sleeper()) as rig:
            with profile_replay(*PROFILE_CASSETTES[ticker]):
                _CACHE[key] = await rig.executor.execute("company_profile", {"ticker": ticker})
    return _CACHE[key]


async def segment_matrix() -> ToolResult:
    """T09 in segment mode: AWS, Intelligent Cloud and Google Cloud from the real 10-K notes."""
    if "segment" not in _CACHE:
        from tests.component.peer_support import SEGMENT

        async with peer_rig(_sleeper()) as rig:
            with peer_replay(*SEGMENT):
                _CACHE["segment"] = await rig.executor.execute(
                    "peer_comparison", {"mode": "segment", "segment_group": "cloud_infrastructure"}
                )
    return _CACHE["segment"]


async def peer_matrix() -> ToolResult:
    """T09: Microsoft against Alphabet and Apple on six metrics."""
    if "peer" not in _CACHE:
        from tests.component.test_peer_comparison_component import ARGS

        args: dict[str, Any] = dict(ARGS)
        async with peer_rig(_sleeper()) as rig:
            with peer_replay(*MATRIX):
                _CACHE["peer"] = await rig.executor.execute("peer_comparison", args)
    return _CACHE["peer"]
