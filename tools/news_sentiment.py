"""``news_sentiment`` (T05): recent articles on a company or topic, scored locally.

One call takes ``query``, ``num_articles`` and ``lookback_days`` and returns, per article, a
``{label, score, model}`` sentiment, a lead excerpt and (when a model is configured) a
quote-grounded two-sentence summary; and, over the sample, the mean, dispersion, source mix and
trend (:class:`~tools.sentiment_models.NewsSentimentData`). It feeds
``synthesis/sentiment_fact.py``.

**Retrieval is T02's.** Articles come from :class:`~tools.web_search.WebSearchTool` (``news`` topic,
a date window, Tavily then DuckDuckGo then GDELT), so provider order, metering and the source tier
of each publisher are inherited rather than re-implemented. Article bodies are read with
:class:`~tools.web_fetch.PageFetcher` (robots.txt obeyed); a page that cannot be read is scored on
its search excerpt, or its headline, and each article says which (``scored_text``).

**Sentiment is local.** FinBERT (lazy) with VADER as the floor; one model for the whole call
(:mod:`tools.sentiment_scorers`). No quota is spent on scoring.

**What is removed, and said.** Confidently non-English articles, syndicated copies of one story
(counted into the survivor's ``syndicated_copies``), and dated articles outside the window. The
counts are in ``dropped``.

**Few articles is a result, not an error**: fewer than ``min_articles`` survivors sets
``low_sample`` and the call is ``partial``. *No* surviving article raises
:class:`~ara.errors.DataQualityError` - the executor demands provenance of a success and a cached
empty would later be replayed as one (the same reasoning as ``web_search``).
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Literal, Protocol

import httpx
from pydantic import BaseModel

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import ConfigError, DataQualityError, LLMError, QuotaExhaustedError
from ara.fallbacks import FallbacksConfig, load_fallbacks
from ara.http import build_async_client, default_user_agent
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.provider_http import ProviderGuard
from tools.search_models import DateRange, SearchResult, WebSearchArgs, WebSearchData
from tools.sentiment_aggregate import aggregate
from tools.sentiment_assemble import (
    candidate,
    disclose,
    filter_articles,
    headline_only,
    make_article,
    nonzero,
    provenance_for,
    text_to_score,
)
from tools.sentiment_models import (
    ArticleSentiment,
    ArticleSummary,
    NewsSentimentArgs,
    NewsSentimentData,
)
from tools.sentiment_scorers import (
    FinBertScorer,
    SentimentScorer,
    VaderScorer,
    score_with_fallback,
)
from tools.sentiment_summary import LlmSummarizer, Proposal, Summarizer, build_summary
from tools.sentiment_text import dedupe
from tools.web_fetch import FetchedPage, PageFetcher
from tools.web_search import WebSearchTool

__all__ = ["NewsSentimentTool"]

TOOL_NAME = "news_sentiment"
CHAIN = "news_sentiment"
_FETCH_CONCURRENCY = 4
_PAGE_FAILURES = (QuotaExhaustedError, ConfigError)


class ArticleSearcher(Protocol):
    """The slice of :class:`~tools.web_search.WebSearchTool` this tool uses."""

    async def run(self, args: BaseModel) -> ToolResult:
        """Run a ``web_search``; raises a typed error when nothing usable came back."""
        ...


class NewsSentimentTool(BaseTool):
    """Sentiment of recent news on a query (see the module docstring)."""

    name = "news_sentiment"
    description = (
        "Retrieve recent news articles on a company, ticker or topic and score their sentiment "
        "locally (FinBERT, or VADER if it cannot load). Returns per-article label, a score from "
        "-1 (negative) to +1 (positive) and the model used; a lead excerpt and a quote-grounded "
        "summary; and the sample's mean, dispersion, source mix and trend over lookback_days. "
        "Syndicated copies and non-English articles are removed and counted. If few articles "
        "survive, low_sample is set and the statistics should not be leaned on. Sentiment is "
        "evidence about coverage, never a recommendation or a price prediction."
    )
    input_model = NewsSentimentArgs
    output_model = NewsSentimentData
    cache_class = "news_sentiment"
    timeout_s = 60.0
    #: No executor-level provider: web_search's adapters meter Tavily themselves (ADR-033), and
    #: scoring is local, so charging here too would bill one call twice.
    provider = None
    cost_requests = 0
    fallbacks = ("web_search", "vector_db_search")

    def __init__(
        self,
        searcher: ArticleSearcher,
        scorer: SentimentScorer,
        *,
        fetcher: PageFetcher | None = None,
        fallback_scorer: SentimentScorer | None = None,
        summarizer: Summarizer | None = None,
        clock: Clock | None = None,
        fallbacks: FallbacksConfig | None = None,
        min_articles: int = 5,
        max_summaries: int = 5,
        closers: tuple[httpx.AsyncClient, ...] = (),
    ) -> None:
        self._searcher = searcher
        self._scorer = scorer
        self._fallback_scorer = fallback_scorer or VaderScorer()
        self._fetcher = fetcher
        self._summarizer = summarizer
        self._clock = clock or SystemClock()
        self._fallbacks = fallbacks or load_fallbacks()
        self._min_articles = min_articles
        self._max_summaries = max_summaries
        self._closers = closers

    @classmethod
    def create(
        cls,
        settings: Settings,
        *,
        limiter: ProviderRateLimiter | None = None,
        governor: BudgetGovernor | None = None,
        cache: SqliteCache | None = None,
        clock: Clock | None = None,
        http: httpx.AsyncClient | None = None,
        router: object | None = None,
    ) -> NewsSentimentTool:
        """Assemble the tool over a real :class:`WebSearchTool`, page fetcher and local scorers.

        Pass the *same* ``limiter`` and ``governor`` the executor uses. ``router`` (an
        :class:`agent.llm.router.LLMRouter`) enables model summaries; without it only the
        extractive lead is produced. ``settings.sentiment_backend`` chooses FinBERT (default,
        lazy, falling back to VADER) or VADER only.
        """
        resolved_clock = clock or SystemClock()
        client = http or build_async_client(
            settings=settings, user_agent=default_user_agent(settings), timeout_s=15.0
        )
        vader = VaderScorer()
        scorer: SentimentScorer = (
            FinBertScorer() if settings.sentiment_backend == "finbert" else vader
        )
        return cls(
            WebSearchTool.create(
                settings,
                limiter=limiter,
                governor=governor,
                clock=resolved_clock,
                http=client,
                cache=cache,
            ),
            scorer,
            fetcher=PageFetcher(
                client,
                guard=ProviderGuard("webfetch", governor=governor, limiter=limiter),
                clock=resolved_clock,
                cache=cache,
            ),
            fallback_scorer=vader,
            summarizer=LlmSummarizer(router) if router is not None else None,
            clock=resolved_clock,
            closers=() if http else (client,),
        )

    async def aclose(self) -> None:
        """Close the HTTP client this tool created."""
        for closer in self._closers:
            await closer.aclose()

    # ------------------------------------------------------------------------------- run
    async def run(self, args: BaseModel) -> ToolResult:
        """Retrieve, filter, score, summarise and aggregate.

        Raises:
            ara.errors.ToolError: Retrieval failed outright (a spent quota, a bad key ...), as
                ``web_search`` raised it.
            ara.errors.DataQualityError: No article survived filtering.
            ara.errors.ToolUnavailableError: Neither FinBERT nor VADER could score.
        """
        if not isinstance(args, NewsSentimentArgs):
            raise TypeError(f"{TOOL_NAME} expects NewsSentimentArgs, got {type(args).__name__}")
        now = self._clock.now()
        hits, enforced = await self._retrieve(args, now)
        disclosures: list[str] = []
        dropped: dict[str, int] = {}

        pool = filter_articles(hits, now, args.lookback_days, dropped)
        kept, copies = dedupe([candidate(i, r) for i, r in enumerate(pool)])
        dropped["duplicate"] = len(pool) - len(kept)
        chosen = [pool[i] for i in kept][: args.num_articles]
        counts = [copies[i] for i in kept][: args.num_articles]
        if not chosen:
            raise DataQualityError(
                f"news_sentiment found no usable article for {args.query!r} in the last "
                f"{args.lookback_days} days; dropped {nonzero(dropped)}. No sentiment is invented."
            )

        pages = await self._read_pages(chosen, disclosures)
        texts = [text_to_score(r, p) for r, p in zip(chosen, pages, strict=True)]
        outcome = await score_with_fallback(
            [t for t, _ in texts], self._scorer, self._fallback_scorer
        )
        articles = [
            make_article(r, score, outcome.model, texts[i][1], counts[i])
            for i, (r, score) in enumerate(zip(chosen, outcome.scores, strict=True))
        ]
        articles = await self._summarise(args, articles, chosen, pages, disclosures)

        stats = aggregate(articles, now=now, lookback_days=args.lookback_days)
        low_sample = stats.n < self._min_articles
        disclose(disclosures, outcome, low_sample, stats.n, self._min_articles, enforced, dropped)
        disclosures.extend(headline_only(articles))
        search_degraded = bool(hits) and hits[0].provider != "tavily"
        data = NewsSentimentData(
            query=args.query,
            lookback_days=args.lookback_days,
            retrieved_at=now,
            model=outcome.model,
            model_fallback=outcome.fell_back,
            low_sample=low_sample,
            min_articles=self._min_articles,
            articles=tuple(articles),
            aggregate=stats,
            retrieval_providers=tuple(sorted({r.provider for r in chosen})),
            lookback_enforced=enforced,
            dropped={k: v for k, v in dropped.items() if v},
            disclosures=tuple(disclosures),
        )
        degraded = outcome.fell_back or low_sample or not enforced or search_degraded
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if degraded else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=tuple(provenance_for(r, now) for r in chosen),
            confidence_penalty=self._fallbacks.penalty(CHAIN, "vader")
            if outcome.fell_back
            else 0.0,
        )

    # --------------------------------------------------------------------------- stages
    async def _retrieve(
        self, args: NewsSentimentArgs, now: datetime
    ) -> tuple[tuple[SearchResult, ...], bool]:
        """Search the news window; if only undated results exist, search again without it."""
        wanted = min(20, math.ceil(args.num_articles * 1.5))
        window = DateRange(start=(now - timedelta(days=args.lookback_days)).date(), end=now.date())
        try:
            result = await self._searcher.run(
                WebSearchArgs(query=args.query, num_results=wanted, topic="news", date_range=window)
            )
            enforced = True
        except DataQualityError:
            result = await self._searcher.run(
                WebSearchArgs(query=args.query, num_results=wanted, topic="news")
            )
            enforced = False
        return WebSearchData.model_validate(result.data).results, enforced

    async def _read_pages(
        self, results: list[SearchResult], disclosures: list[str]
    ) -> list[FetchedPage | None]:
        if self._fetcher is None:
            return [None] * len(results)
        fetcher = self._fetcher
        gate = asyncio.Semaphore(_FETCH_CONCURRENCY)
        stopped: list[str] = []

        async def one(result: SearchResult) -> FetchedPage | None:
            async with gate:
                try:
                    page = await fetcher.fetch(result)
                except _PAGE_FAILURES as exc:
                    stopped.append(exc.message)
                    return None
            return page if page.status == "ok" and page.text.strip() else None

        pages = list(await asyncio.gather(*(one(r) for r in results)))
        if stopped:
            disclosures.append(
                f"article pages could not be fetched ({stopped[0][:120]}); scored on search "
                "excerpts"
            )
        return pages

    async def _summarise(
        self,
        args: NewsSentimentArgs,
        articles: list[ArticleSentiment],
        results: list[SearchResult],
        pages: list[FetchedPage | None],
        disclosures: list[str],
    ) -> list[ArticleSentiment]:
        """Attach summaries: the lead for all, the model's for the first few."""
        summarizer = self._summarizer
        use_model = args.summarize
        summarised: list[ArticleSentiment] = []
        for i, (article, result, page) in enumerate(zip(articles, results, pages, strict=True)):
            text = page.text if page else result.snippet
            source: Literal["page", "snippet"] = "page" if page else "snippet"
            proposals: Sequence[Proposal] = ()
            if summarizer is not None and use_model and i < self._max_summaries and text.strip():
                try:
                    proposals = await summarizer.propose(text)
                except LLMError as exc:
                    use_model = False
                    disclosures.append(
                        f"model summaries unavailable ({type(exc).__name__}); extractive leads only"
                    )
            summary: ArticleSummary | None = build_summary(
                text, source, proposals, title=result.title
            )
            summarised.append(article.model_copy(update={"summary": summary}))
        if args.summarize and self._summarizer is None:
            disclosures.append("no language model is configured; summaries are extractive leads")
        return summarised
