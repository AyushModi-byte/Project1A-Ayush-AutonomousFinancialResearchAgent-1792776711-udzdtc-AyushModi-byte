"""Live ``web_search`` and ``fetch_page`` tests against the real services (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1``. They need the real ``.env``: ``TAVILY_API_KEY`` for Tavily;
DuckDuckGo needs nothing; ``SEC_CONTACT_EMAIL`` identifies the client. GDELT is disabled
(``config/budgets.yaml``, TD-041) and is not exercised.

Like the other live tests they assert **shape and invariants, never a value that moves** (what a
search engine ranks first changes daily): they catch what cassettes cannot - a renamed field, a
changed page layout, a policy change. Cost: two Tavily credits (of 1,000/month), two DuckDuckGo
requests and a handful of page fetches, all metered by the same governor the system uses.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.http import build_async_client, default_user_agent
from ara.models.enums import ToolStatus
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.provider_http import ProviderGuard
from tools.search_models import SearchResult, WebSearchArgs, WebSearchData
from tools.web_fetch import FetchedPage, PageFetcher
from tools.web_search import WebSearchTool

pytestmark = pytest.mark.live

QUERY = "Microsoft Azure growth fiscal 2026"


@pytest.fixture
async def wired() -> AsyncIterator[tuple[WebSearchTool, BudgetGovernor, ProviderRateLimiter]]:
    """Production wiring: real settings, the shipped budgets, an in-memory quota ledger."""
    settings = get_settings()
    budgets = load_budgets_config()
    store = QuotaStore(":memory:")
    governor = BudgetGovernor(budgets=budgets, store=store)
    limiter = ProviderRateLimiter(budgets)
    tool = WebSearchTool.create(settings, limiter=limiter, governor=governor)
    try:
        yield tool, governor, limiter
    finally:
        await tool.aclose()
        store.close()


def assert_result_invariants(data: WebSearchData) -> None:
    """The acceptance criteria, on live data: retrieved_at, URL and tier on every result."""
    assert data.results
    assert len({r.canonical_url for r in data.results}) == len(data.results)
    for found in data.results:
        assert found.retrieved_at.tzinfo is not None
        assert found.url.startswith(("http://", "https://"))
        assert found.canonical_url.startswith("https://")
        assert 1 <= found.tier <= 5
        assert found.tier_basis in {"mapped", "heuristic", "unclassified"}
        assert found.title
        assert len(found.snippet) <= 500


async def test_live_tavily_search_meets_the_acceptance_invariants(
    wired: tuple[WebSearchTool, BudgetGovernor, ProviderRateLimiter],
) -> None:
    tool, governor, _ = wired
    if not get_settings().tavily_api_key:
        pytest.skip("TAVILY_API_KEY not configured")
    result = await tool.run(WebSearchArgs(query=QUERY, num_results=5, providers=("tavily",)))
    data = WebSearchData.model_validate(result.data)
    assert result.status is ToolStatus.OK
    assert_result_invariants(data)
    assert {r.provider for r in data.results} == {"tavily"}
    assert governor.remaining("tavily").used["credits"] == 1
    assert len(result.provenance) == len(data.results)


async def test_live_tavily_news_search_returns_dates_inside_the_window(
    wired: tuple[WebSearchTool, BudgetGovernor, ProviderRateLimiter],
) -> None:
    from datetime import UTC, datetime, timedelta

    tool, _, _ = wired
    if not get_settings().tavily_api_key:
        pytest.skip("TAVILY_API_KEY not configured")
    today = datetime.now(UTC).date()
    start = today - timedelta(days=30)
    result = await tool.run(
        WebSearchArgs.model_validate(
            {
                "query": "Tesla recalls",
                "num_results": 5,
                "topic": "news",
                "date_range": {"start": start.isoformat(), "end": today.isoformat()},
                "providers": ["tavily"],
            }
        )
    )
    data = WebSearchData.model_validate(result.data)
    assert_result_invariants(data)
    for found in data.results:
        assert found.published_at is not None
        assert start <= found.published_at.date() <= today


async def test_live_duckduckgo_fallback_parses_the_current_page_layout(
    wired: tuple[WebSearchTool, BudgetGovernor, ProviderRateLimiter],
) -> None:
    """An early warning: if DuckDuckGo changes its markup this fails loudly, not silently empty."""
    tool, _, _ = wired
    result = await tool.run(WebSearchArgs(query=QUERY, providers=("duckduckgo",)))
    data = WebSearchData.model_validate(result.data)
    assert_result_invariants(data)
    assert {r.provider for r in data.results} == {"duckduckgo"}
    assert all(r.published_at is None for r in data.results)


async def test_live_a_bad_tavily_key_falls_back_to_duckduckgo(
    wired: tuple[WebSearchTool, BudgetGovernor, ProviderRateLimiter],
) -> None:
    from pydantic import SecretStr

    _, governor, limiter = wired
    settings = get_settings().model_copy(update={"tavily_api_key": SecretStr("invalid")})
    tool = WebSearchTool.create(settings, limiter=limiter, governor=governor)
    try:
        result = await tool.run(WebSearchArgs(query=QUERY, providers=("tavily", "duckduckgo")))
    finally:
        await tool.aclose()
    data = WebSearchData.model_validate(result.data)
    assert [(a.provider, a.status) for a in data.attempts[:2]] == [
        ("tavily", "error"),
        ("duckduckgo", "ok"),
    ]
    assert result.status is ToolStatus.PARTIAL


async def _fetch(url: str) -> FetchedPage:
    """Fetch ``url`` as a surfaced result."""
    from datetime import UTC, datetime

    from tools.search_normalize import normalize_hits
    from tools.search_providers import RawHit
    from tools.search_tiers import load_publisher_tiering

    settings = get_settings()
    surfaced: SearchResult = normalize_hits(
        [("tavily", [RawHit(url=url, title="surfaced", snippet="")])],
        tiering=load_publisher_tiering(),
        retrieved_at=datetime.now(UTC),
        date_range=None,
        limit=1,
    ).results[0]
    client: httpx.AsyncClient = build_async_client(
        settings=settings, user_agent=default_user_agent(settings), timeout_s=20.0
    )
    try:
        fetcher = PageFetcher(client, guard=ProviderGuard("webfetch"))
        page = await fetcher.fetch(surfaced)
    finally:
        await client.aclose()
    return page


async def test_live_fetch_reads_a_permissive_page() -> None:
    page = await _fetch("https://example.com/")
    assert page.status == "ok"
    assert page.title == "Example Domain"
    assert "documentation examples" in page.text


async def test_live_fetch_respects_a_disallowing_robots_txt() -> None:
    """Reddit's robots.txt disallows crawlers; the page must not be requested."""
    page = await _fetch("https://www.reddit.com/r/stocks/")
    assert page.status == "robots_disallowed"
    assert page.text == ""
