"""Live checks for ``news_sentiment`` (P11): the real FinBERT weights, and real news.

Skipped unless ``ARA_LIVE=1``. The first test loads ``ProsusAI/finbert`` (~440 MB; downloaded once
into the Hugging Face cache) - it is the only place the real model is exercised; offline tests
inject a fake pipeline. The second spends one Tavily credit.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.news_sentiment import NewsSentimentTool
from tools.sentiment_models import NewsSentimentArgs, NewsSentimentData
from tools.sentiment_scorers import FinBertScorer

pytestmark = pytest.mark.live


@pytest.fixture
async def tool() -> AsyncIterator[tuple[NewsSentimentTool, BudgetGovernor]]:
    """Production wiring: real settings, the shipped budgets, an in-memory quota ledger."""
    settings = get_settings()
    budgets = load_budgets_config()
    store = QuotaStore(":memory:")
    governor = BudgetGovernor(budgets=budgets, store=store)
    built = NewsSentimentTool.create(
        settings, limiter=ProviderRateLimiter(budgets), governor=governor
    )
    try:
        yield built, governor
    finally:
        await built.aclose()
        store.close()


# The Hugging Face hub check is a *blocking* connect, which the socket guard stops.
@pytest.mark.enable_socket
async def test_real_finbert_scores_finance_headlines_in_the_right_direction() -> None:
    scorer = FinBertScorer()
    texts = [
        "Apple beats earnings estimates and raises full-year guidance",
        "Tesla misses delivery targets as profit plunges",
        "The company will hold its annual meeting on Tuesday",
        "Analyst downgrades stock to sell",
    ]
    up, down, flat, sell = await scorer.score(texts)
    assert scorer.loaded
    assert up.label == "positive"
    assert up.score > 0.5
    assert down.label == "negative"
    assert down.score < -0.5
    assert flat.label == "neutral"
    assert abs(flat.score) < 0.3
    assert sell.label == "negative"
    again = await scorer.score(texts)
    assert [s.score for s in again] == [up.score, down.score, flat.score, sell.score]


async def test_real_news_end_to_end_with_finbert_and_page_fetching(
    tool: tuple[NewsSentimentTool, BudgetGovernor],
) -> None:
    """One Tavily credit; shape and invariants only - what the news says moves daily."""
    built, governor = tool
    args = NewsSentimentArgs(
        query="Microsoft earnings", num_articles=6, lookback_days=14, summarize=False
    )
    result = await built.run(args)
    data = NewsSentimentData.model_validate(result.data)
    assert result.succeeded
    assert data.aggregate.n >= 1
    assert data.model in {"finbert", "vader+fin-lexicon"}
    assert {a.model for a in data.articles} == {data.model}
    assert all(-1.0 <= a.score <= 1.0 and a.url.startswith("http") for a in data.articles)
    assert len(result.provenance) == data.aggregate.n
    assert governor.remaining("tavily").used["credits"] >= 1
