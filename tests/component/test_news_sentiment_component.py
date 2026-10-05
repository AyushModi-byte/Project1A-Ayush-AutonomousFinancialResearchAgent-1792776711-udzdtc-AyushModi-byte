"""``news_sentiment`` end to end over a recorded Tavily news response (P11).

The production wiring - real :class:`~tools.web_search.WebSearchTool`, executor, budget governor,
rate limiter and cache, fake clock - answers HTTP from ``tavily__news_week``, recorded on
2026-10-05 for the query "Tesla recalls". What the articles *say* is whatever Tavily returned that
day; what is asserted is what the tool does with it. Article pages are not fetched here (the
cassette holds none), so scoring is on the search excerpt; page reading is covered in
``tests/unit/test_news_sentiment_tool.py``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.models.enums import ToolStatus
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.component.search_support import (
    RECORDED_AT,
    _budgets,
    _ttl,
    replay,
    search_settings,
)
from tests.fixtures.tools import FakeSleeper
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.news_sentiment import NewsSentimentTool
from tools.sentiment_models import NewsSentimentData
from tools.sentiment_scorers import VaderScorer
from tools.tool_registry import ToolRegistry
from tools.web_search import WebSearchTool

QUERY = "Tesla recalls"
WINDOW_START = datetime(2026, 9, 28, 12, 0, tzinfo=UTC)  # 7 days before RECORDED_AT


@dataclass
class Rig:
    executor: ToolExecutor
    governor: BudgetGovernor
    tool: NewsSentimentTool


@asynccontextmanager
async def rig(sleeper: FakeSleeper) -> AsyncIterator[Rig]:
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = _budgets()
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    with SqliteCache(":memory:", ttl_config=_ttl(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            search = WebSearchTool.create(
                search_settings(), limiter=limiter, governor=governor, clock=clock, http=http
            )
            tool = NewsSentimentTool(search, VaderScorer(), clock=clock)
            registry = ToolRegistry(manifest=load_manifest())
            registry.register(tool)
            executor = ToolExecutor(
                registry, cache=cache, governor=governor, limiter=limiter, clock=clock
            )
            try:
                yield Rig(executor, governor, tool)
            finally:
                store.close()


def data_of(result: object) -> NewsSentimentData:
    return NewsSentimentData.model_validate(result.data)  # type: ignore[attr-defined]


async def test_recorded_news_is_scored_aggregated_and_cited(fake_sleeper: FakeSleeper) -> None:
    async with rig(fake_sleeper) as r:
        with replay("tavily__news_week"):
            result = await r.executor.execute(
                "news_sentiment", {"query": QUERY, "num_articles": 7, "lookback_days": 7}
            )
    data = data_of(result)
    assert result.status is ToolStatus.OK, result.error
    assert data.model == "vader+fin-lexicon"
    assert data.lookback_enforced
    assert not data.low_sample
    assert data.aggregate.n == len(data.articles) == len(result.provenance) == 7
    # Recall headlines are bad news; the lexicon has to see that for this to be negative.
    assert data.aggregate.mean is not None
    assert data.aggregate.mean < 0
    assert data.aggregate.negative > data.aggregate.positive
    assert all(-1.0 <= a.score <= 1.0 and a.model == data.model for a in data.articles)
    assert all(a.published_at is not None for a in data.articles)
    assert data.aggregate.source_mix.publishers == len({a.publisher for a in data.articles})


async def test_the_one_dated_article_before_the_window_is_dropped_by_the_tool(
    fake_sleeper: FakeSleeper,
) -> None:
    """Tavily's start_date is a calendar day; the tool's window is 7 x 24 h back from 12:00."""
    async with rig(fake_sleeper) as r:
        with replay("tavily__news_week"):
            result = await r.executor.execute(
                "news_sentiment", {"query": QUERY, "num_articles": 20, "lookback_days": 7}
            )
    data = data_of(result)
    assert data.dropped == {"out_of_window": 1}
    assert all(a.published_at and a.published_at >= WINDOW_START for a in data.articles)
    assert not any("Tesla Semi 2026" in a.title for a in data.articles)  # Sep 28 09:55 UTC


async def test_scores_are_identical_on_a_second_run_over_the_same_recording(
    fake_sleeper: FakeSleeper,
) -> None:
    args = {"query": QUERY, "num_articles": 7, "lookback_days": 7}
    async with rig(fake_sleeper) as first:
        with replay("tavily__news_week"):
            a = await first.executor.execute("news_sentiment", args)
    async with rig(fake_sleeper) as second:
        with replay("tavily__news_week"):
            b = await second.executor.execute("news_sentiment", args)
    assert a.data == b.data
    assert data_of(a).aggregate.mean == data_of(b).aggregate.mean


async def test_one_call_spends_one_tavily_credit_and_a_repeat_is_free_for_six_hours(
    fake_sleeper: FakeSleeper,
) -> None:
    """The executor meters nothing here (provider=None); web_search's adapter meters Tavily."""
    args = {"query": QUERY, "num_articles": 7, "lookback_days": 7}
    async with rig(fake_sleeper) as r:
        with replay("tavily__news_week") as played:
            first = await r.executor.execute("news_sentiment", args)
            second = await r.executor.execute("news_sentiment", args)
            assert (first.cache_hit, second.cache_hit) == (False, True)
            assert r.governor.remaining("tavily").used["credits"] == 1
            assert len(played.requests) == 1
            fake_sleeper.clock.advance(6 * 3600 + 1)
        with replay("tavily__news_week") as played_again:
            third = await r.executor.execute("news_sentiment", args)
        assert not third.cache_hit
        assert len(played_again.requests) == 1
        assert r.governor.remaining("tavily").used["credits"] == 2


async def test_the_search_is_the_news_topic_over_the_lookback_window(
    fake_sleeper: FakeSleeper,
) -> None:
    async with rig(fake_sleeper) as r:
        with replay("tavily__news_week") as played:
            await r.executor.execute(
                "news_sentiment", {"query": QUERY, "num_articles": 7, "lookback_days": 7}
            )
    body = played.requests[0].content.decode()
    assert '"topic":"news"' in body.replace(" ", "")
    assert "2026-09-28" in body
    assert "2026-10-05" in body
