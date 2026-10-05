"""``news_sentiment`` orchestration: filtering, scoring, fallback, flags, summaries (P11).

The searcher is a **scripted double** that returns real :class:`~ara.models.evidence.ToolResult`
objects holding real :class:`~tools.search_models.WebSearchData` (the lesson of P10: a double that
returns something else proves nothing about the contract). The scorers are the real VADER and a
FinBERT-shaped fake pipeline. What the real Tavily wire format produces is covered by the cassette
tests in ``tests/component/test_news_sentiment_component.py``; the real FinBERT weights by
``test_sentiment_live.py``.
"""

from __future__ import annotations

import zlib
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
import respx
from pydantic import BaseModel

from ara.errors import (
    AraError,
    DataQualityError,
    LLMUnavailableError,
    QuotaExhaustedError,
    ToolUnavailableError,
)
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from tests.fixtures.tools import FakeClock
from tools.news_sentiment import NewsSentimentTool
from tools.search_models import SearchProvider, SearchResult, WebSearchArgs, WebSearchData
from tools.sentiment_models import NEUTRAL_BAND, NewsSentimentArgs, NewsSentimentData
from tools.sentiment_scorers import FinBertScorer, VaderScorer
from tools.sentiment_summary import Proposal
from tools.web_fetch import PageFetcher

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
FILLER = "Further details are available in the full report published by the newsroom today."
HEADLINES = [
    ("Apple beats earnings estimates and raises full-year guidance", "reuters.com"),
    ("Tesla misses delivery targets as profit plunges", "cnbc.com"),
    ("Microsoft shares surge after record cloud revenue", "ft.com"),
    ("Analyst downgrades chipmaker to sell on weak demand", "wsj.com"),
    ("Regulators open probe into bank over lending practices", "bloomberg.com"),
    ("The company will hold its annual meeting on Tuesday", "marketwatch.com"),
]


def result(
    title: str,
    publisher: str = "reuters.com",
    *,
    days_ago: float | None = 1.0,
    snippet: str = FILLER,
    tier: int = 4,
    provider: SearchProvider = "tavily",
    rank: int = 1,
) -> SearchResult:
    url = f"https://{publisher}/{zlib.crc32(title.encode())}"
    return SearchResult(
        rank=rank,
        title=title,
        url=url,
        canonical_url=url,
        publisher=publisher,
        tier=tier,
        tier_basis="mapped",
        snippet=snippet,
        published_at=None if days_ago is None else NOW - timedelta(days=days_ago),
        retrieved_at=NOW,
        provider=provider,
    )


def six() -> list[SearchResult]:
    return [result(t, p, days_ago=6 - i, rank=i + 1) for i, (t, p) in enumerate(HEADLINES)]


class ScriptedSearcher:
    """Returns (or raises) the scripted outcome of each ``web_search`` call, recording the args."""

    def __init__(self, *outcomes: list[SearchResult] | AraError) -> None:
        self.outcomes = deque(outcomes)
        self.calls: list[WebSearchArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, WebSearchArgs)
        self.calls.append(args)
        outcome = self.outcomes.popleft()
        if isinstance(outcome, AraError):
            raise outcome
        data = WebSearchData(
            query=args.query,
            effective_query=args.query,
            broadened=False,
            retrieved_at=NOW,
            results=tuple(outcome),
            attempts=(),
        )
        return ToolResult(
            tool="web_search", status=ToolStatus.OK, data=data.model_dump(mode="json")
        )


class ScriptedSummarizer:
    def __init__(self, proposals: list[Proposal] | AraError) -> None:
        self.proposals = proposals
        self.texts: list[str] = []

    async def propose(self, text: str) -> list[Proposal]:
        self.texts.append(text)
        if isinstance(self.proposals, AraError):
            raise self.proposals
        return self.proposals


def tool(searcher: ScriptedSearcher, **options: Any) -> NewsSentimentTool:
    options.setdefault("scorer", VaderScorer())
    return NewsSentimentTool(searcher, clock=FakeClock(NOW), **options)


async def call(t: NewsSentimentTool, **args: Any) -> tuple[ToolResult, NewsSentimentData]:
    args.setdefault("query", "Apple")
    args.setdefault("summarize", False)
    outcome = await t.run(NewsSentimentArgs(**args))
    return outcome, NewsSentimentData.model_validate(outcome.data)


# ===================================================================== the happy path, by hand
async def test_scores_are_deterministic_and_the_aggregate_is_the_hand_computed_mean() -> None:
    first, data = await call(tool(ScriptedSearcher(six())))
    again, data_again = await call(tool(ScriptedSearcher(six())))
    assert first.data == again.data  # same inputs, same bytes
    scores = [a.score for a in data.articles]
    assert data.aggregate.n == 6
    assert data.aggregate.mean == pytest.approx(sum(scores) / 6)
    assert data_again.aggregate.dispersion == data.aggregate.dispersion
    assert [a.label for a in data.articles] == [
        "positive",
        "negative",
        "positive",
        "negative",
        "negative",
        "neutral",
    ]
    assert data.model == "vader+fin-lexicon"
    assert not data.model_fallback
    assert all(a.model == data.model for a in data.articles)


async def test_a_clean_call_is_ok_with_no_disclosures_and_no_penalty() -> None:
    outcome, data = await call(tool(ScriptedSearcher(six())))
    assert outcome.status is ToolStatus.OK
    assert outcome.confidence_penalty == 0.0
    assert not data.low_sample
    assert data.lookback_enforced
    assert data.dropped == {} or all(v == 0 for v in data.dropped.values())
    assert data.aggregate.neutral_band == NEUTRAL_BAND
    assert data.disclosures == ()  # every article here had an excerpt, so none was headline-only


async def test_the_search_is_a_dated_news_search_asking_for_headroom() -> None:
    searcher = ScriptedSearcher(six())
    await call(tool(searcher), num_articles=6, lookback_days=10)
    [sent] = searcher.calls
    assert sent.topic == "news"
    assert sent.query == "Apple"
    assert sent.num_results == 9  # ceil(6 * 1.5): room for duplicates and non-English
    assert sent.date_range is not None
    assert sent.date_range.start == (NOW - timedelta(days=10)).date()
    assert sent.date_range.end == NOW.date()


async def test_the_search_request_is_capped_at_twenty() -> None:
    searcher = ScriptedSearcher(six())
    await call(tool(searcher), num_articles=20)
    assert searcher.calls[0].num_results == 20


async def test_num_articles_caps_the_scored_sample_in_search_order() -> None:
    _, data = await call(tool(ScriptedSearcher(six())), num_articles=3)
    assert [a.title for a in data.articles] == [t for t, _ in HEADLINES[:3]]


# ================================================================================ low sample
@pytest.mark.parametrize(("count", "low"), [(1, True), (4, True), (5, False), (6, False)])
async def test_the_low_sample_flag_flips_at_the_minimum(count: int, low: bool) -> None:
    outcome, data = await call(tool(ScriptedSearcher(six()[:count])))
    assert data.low_sample is low
    assert data.min_articles == 5
    assert (outcome.status is ToolStatus.PARTIAL) is low
    assert any("weak evidence" in d for d in data.disclosures) is low


async def test_the_minimum_is_configurable() -> None:
    _, data = await call(tool(ScriptedSearcher(six()[:3]), min_articles=3))
    assert not data.low_sample


async def test_a_low_sample_still_reports_its_n_and_leaves_dispersion_to_the_data() -> None:
    _, data = await call(tool(ScriptedSearcher(six()[:1])))
    assert data.aggregate.n == 1
    assert data.aggregate.dispersion is None


async def test_no_surviving_article_is_a_data_quality_error_that_says_what_was_dropped() -> None:
    french = result(
        "Le groupe annonce des résultats",
        snippet="Le groupe a annoncé mardi que les ventes dans le cloud ont progressé plus vite "
        "que prévu et que la société va augmenter ses dépenses pour les centres de données.",
    )
    with pytest.raises(DataQualityError, match=r"non_english=1.*No sentiment is invented"):
        await call(tool(ScriptedSearcher([french])))


# ===================================================================== filtering and dedupe
async def test_confidently_non_english_articles_are_removed_and_counted() -> None:
    french = result(
        "Le groupe annonce des résultats",
        "lemonde.fr",
        snippet="Le groupe a annoncé mardi que les ventes dans le cloud ont progressé plus vite "
        "que prévu et que la société va augmenter ses dépenses pour les centres de données.",
    )
    _, data = await call(tool(ScriptedSearcher([*six(), french])))
    assert data.aggregate.n == 6
    assert data.dropped["non_english"] == 1
    assert any("non-English" in d for d in data.disclosures)
    assert "lemonde.fr" not in data.aggregate.source_mix.by_publisher


async def test_syndicated_copies_are_one_article_and_do_not_weight_the_mean() -> None:
    wire = "Tesla recalls 100,000 vehicles over seat belt defect"
    copies = [
        result(wire + " - Reuters", "reuters.com", rank=1),
        result(wire, "blog.example", tier=5, rank=2),
        result(wire.upper(), "msn.com", rank=3),
    ]
    _, data = await call(tool(ScriptedSearcher(copies + six())))
    assert data.dropped["duplicate"] == 2
    assert data.aggregate.n == 7
    [survivor] = [a for a in data.articles if a.syndicated_copies]
    assert survivor.publisher == "reuters.com"
    assert survivor.syndicated_copies == 2
    assert any("2 syndicated duplicate" in d for d in data.disclosures)


async def test_a_story_syndicated_five_times_counts_once_in_the_mean() -> None:
    wire = "Tesla recalls 100,000 vehicles over seat belt defect"
    spam = [result(wire, f"site{i}.example", tier=5, rank=i + 1) for i in range(5)]
    _, with_spam = await call(tool(ScriptedSearcher(spam + six())))
    _, without = await call(tool(ScriptedSearcher(spam[:1] + six())))
    assert with_spam.aggregate.mean == without.aggregate.mean
    assert with_spam.aggregate.n == without.aggregate.n == 7


async def test_a_dated_article_outside_the_window_is_dropped_and_counted() -> None:
    old = result("Tesla recalls 50,000 vehicles in an older story about seat belts", days_ago=30)
    _, data = await call(tool(ScriptedSearcher([*six(), old])), lookback_days=7)
    assert data.dropped["out_of_window"] == 1
    assert data.aggregate.n == 6


# ====================================================================== the undated fallback
async def test_when_no_dated_result_exists_the_search_is_retried_without_the_window() -> None:
    undated = [result(t, p, days_ago=None, rank=i + 1) for i, (t, p) in enumerate(HEADLINES)]
    searcher = ScriptedSearcher(DataQualityError("no usable result: undated"), undated)
    outcome, data = await call(tool(searcher))
    assert [c.date_range is not None for c in searcher.calls] == [True, False]
    assert not data.lookback_enforced
    assert any("lookback_days could not be applied" in d for d in data.disclosures)
    assert outcome.status is ToolStatus.PARTIAL
    assert data.aggregate.trend.direction == "insufficient"
    assert data.aggregate.trend.dated_articles == 0


async def test_a_second_empty_search_is_the_final_error() -> None:
    searcher = ScriptedSearcher(DataQualityError("a"), DataQualityError("b"))
    with pytest.raises(DataQualityError, match="b"):
        await call(tool(searcher))


@pytest.mark.parametrize(
    "failure",
    [
        QuotaExhaustedError("spent", tool="web_search"),
        ToolUnavailableError("down", tool="web_search"),
    ],
)
async def test_a_retrieval_failure_propagates_with_its_own_type(failure: AraError) -> None:
    with pytest.raises(type(failure)):
        await call(tool(ScriptedSearcher(failure)))


async def test_an_answer_from_a_later_provider_makes_the_call_partial() -> None:
    from_ddg = [r.model_copy(update={"provider": "duckduckgo"}) for r in six()]
    outcome, _ = await call(tool(ScriptedSearcher(from_ddg)))
    assert outcome.status is ToolStatus.PARTIAL


# ================================================================================ model choice
def finbert_table(titles_to_probs: dict[str, tuple[float, float, float]]) -> Any:
    def factory(_model: str) -> Any:
        def pipeline(texts: list[str]) -> list[list[dict[str, Any]]]:
            rows = []
            for text in texts:
                pos, neg, neu = next(p for t, p in titles_to_probs.items() if text.startswith(t))
                rows.append(
                    [
                        {"label": "positive", "score": pos},
                        {"label": "negative", "score": neg},
                        {"label": "neutral", "score": neu},
                    ]
                )
            return rows

        return pipeline

    return factory


async def test_finbert_is_preferred_and_its_scores_are_what_the_result_reports() -> None:
    probs = {t: (0.8, 0.1, 0.1) for t, _ in HEADLINES}
    scorer = FinBertScorer(factory=finbert_table(probs))
    outcome, data = await call(tool(ScriptedSearcher(six()), scorer=scorer))
    assert data.model == "finbert"
    assert not data.model_fallback
    assert all(a.score == pytest.approx(0.7) and a.model == "finbert" for a in data.articles)
    assert data.aggregate.mean == pytest.approx(0.7)
    assert data.aggregate.dispersion == pytest.approx(0)
    assert outcome.status is ToolStatus.OK
    assert outcome.confidence_penalty == 0.0


async def test_a_finbert_load_failure_falls_back_to_vader_with_disclosure_and_a_penalty() -> None:
    def broken(_model: str) -> Any:
        raise OSError("model weights not found")

    outcome, data = await call(tool(ScriptedSearcher(six()), scorer=FinBertScorer(factory=broken)))
    assert data.model == "vader+fin-lexicon"
    assert data.model_fallback
    assert {a.model for a in data.articles} == {"vader+fin-lexicon"}  # one model per call
    assert outcome.status is ToolStatus.PARTIAL
    assert outcome.confidence_penalty == pytest.approx(0.10)
    [note] = [d for d in data.disclosures if "FinBERT was unavailable" in d]
    assert "model weights not found" in note
    assert "coarser" in note


async def test_the_fallback_scores_equal_what_vader_alone_would_have_given() -> None:
    def broken(_model: str) -> Any:
        raise OSError("x")

    _, fell = await call(tool(ScriptedSearcher(six()), scorer=FinBertScorer(factory=broken)))
    _, plain = await call(tool(ScriptedSearcher(six())))
    assert [a.score for a in fell.articles] == [a.score for a in plain.articles]


# ===================================================================== headlines, provenance
async def test_an_article_with_no_excerpt_is_scored_on_its_headline_and_says_so() -> None:
    bare = [result(t, p, snippet="", rank=i + 1) for i, (t, p) in enumerate(HEADLINES)]
    _, data = await call(tool(ScriptedSearcher(bare)))
    assert {a.scored_text for a in data.articles} == {"title"}
    assert any("6 article(s) scored on the headline alone" in d for d in data.disclosures)
    assert data.articles[0].label == "positive"


async def test_every_scored_article_has_provenance_pointing_at_its_url_and_date() -> None:
    outcome, data = await call(tool(ScriptedSearcher(six())))
    assert len(outcome.provenance) == len(data.articles) == 6
    for prov, article in zip(outcome.provenance, data.articles, strict=True):
        assert prov.tool == "news_sentiment"
        assert prov.doc_type is DocType.NEWS_ARTICLE
        assert prov.url == article.url
        assert prov.tier == article.tier
        assert (
            prov.as_of == article.published_at.date()
            if article.published_at
            else prov.as_of is None
        )
        assert prov.retrieved_at == NOW


async def test_the_result_states_what_article_text_it_keeps() -> None:
    _, data = await call(tool(ScriptedSearcher(six())))
    assert "not returned or stored" in data.rights_note
    assert "600 characters" in data.rights_note


def test_the_tool_is_local_for_the_executor_because_web_search_meters_tavily() -> None:
    spec = NewsSentimentTool.default_spec()
    assert spec.provider is None
    assert spec.cost_credits == 0
    assert spec.cost_requests == 0
    assert spec.cache_class == "news_sentiment"
    assert spec.fallbacks == (
        "web_search",
        "vector_db_search",
    )


async def test_the_wrong_argument_type_is_refused() -> None:
    with pytest.raises(TypeError, match="NewsSentimentArgs"):
        await tool(ScriptedSearcher()).run(WebSearchArgs(query="Apple"))


# ======================================================================================= pages
def serve(html: str, host: str = "reuters.com") -> None:
    respx.get(f"https://{host}/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    respx.get(url__regex=rf"https://{host}/\d+").mock(
        return_value=httpx.Response(200, text=html, headers={"content-type": "text/html"})
    )


PAGE = (
    "<html><title>t</title><body><p>By Jane Reporter</p><p>Apple said on Thursday that quarterly "
    "profit beat expectations and that it will raise its dividend by four percent this year, a "
    "move analysts had predicted.</p><p>Second paragraph.</p></body></html>"
)


@respx.mock
async def test_the_article_page_is_fetched_scored_and_summarised_by_its_lead() -> None:
    serve(PAGE)
    async with httpx.AsyncClient() as client:
        t = tool(
            ScriptedSearcher([result(HEADLINES[0][0])]),
            fetcher=PageFetcher(client, clock=FakeClock(NOW)),
        )
        _, data = await call(t, summarize=True)
    [article] = data.articles
    assert article.scored_text == "title+page"
    assert article.summary is not None
    assert article.summary.text_source == "page"
    assert article.summary.lead.startswith("Apple said on Thursday")


@respx.mock
async def test_a_page_that_cannot_be_read_is_scored_on_its_excerpt_not_dropped() -> None:
    respx.get("https://reuters.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nDisallow: /\n")
    )
    async with httpx.AsyncClient() as client:
        t = tool(ScriptedSearcher(six()[:1]), fetcher=PageFetcher(client, clock=FakeClock(NOW)))
        _, data = await call(t, summarize=True)
    [article] = data.articles
    assert article.scored_text == "title+snippet"
    assert article.summary is not None
    assert article.summary.text_source == "snippet"


# ================================================================================== summaries
LEAD = (
    "Apple said on Thursday that quarterly profit beat expectations and that it will raise its "
    "dividend by four percent this year, a move analysts had predicted."
)
QUOTE = "quarterly profit beat expectations and that it will raise its dividend by four percent"


@respx.mock
async def test_a_grounded_model_sentence_is_attached_and_an_ungrounded_one_is_counted() -> None:
    serve(PAGE)
    summarizer = ScriptedSummarizer(
        [
            Proposal(
                "Apple's profit beat expectations and its dividend rises by four percent.", QUOTE
            ),
            Proposal(
                "Apple will buy back $50 billion of stock.", "Apple will buy back stock this year"
            ),
        ]
    )
    async with httpx.AsyncClient() as client:
        t = tool(
            ScriptedSearcher([result(HEADLINES[0][0])]),
            fetcher=PageFetcher(client, clock=FakeClock(NOW)),
            summarizer=summarizer,
        )
        _, data = await call(t, summarize=True)
    summary = data.articles[0].summary
    assert summary is not None
    assert len(summary.llm_summary) == 1
    assert summary.llm_rejected == 1
    [grounded] = summary.llm_summary
    assert grounded.quote == QUOTE
    assert summarizer.texts
    assert "Apple said on Thursday" in summarizer.texts[0]


async def test_summaries_are_attempted_for_the_first_few_articles_only() -> None:
    summarizer = ScriptedSummarizer([])
    t = tool(ScriptedSearcher(six()), summarizer=summarizer, max_summaries=2)
    _, data = await call(t, summarize=True)
    assert len(summarizer.texts) == 2
    assert all(a.summary is not None for a in data.articles)  # the extractive lead is for all


async def test_summarize_false_never_calls_the_model() -> None:
    summarizer = ScriptedSummarizer([])
    _, data = await call(tool(ScriptedSearcher(six()), summarizer=summarizer), summarize=False)
    assert summarizer.texts == []
    assert not any("language model" in d for d in data.disclosures)


async def test_a_model_failure_is_disclosed_and_stops_further_summary_calls() -> None:
    summarizer = ScriptedSummarizer(LLMUnavailableError("503", provider="gemini"))
    t = tool(ScriptedSearcher(six()), summarizer=summarizer)
    outcome, data = await call(t, summarize=True)
    assert len(summarizer.texts) == 1  # one failure, then no more spent
    assert any("model summaries unavailable (LLMUnavailableError)" in d for d in data.disclosures)
    assert all(a.summary is not None and a.summary.llm_summary == () for a in data.articles)
    assert outcome.succeeded


async def test_without_a_model_the_leads_are_extractive_and_that_is_disclosed() -> None:
    _, data = await call(tool(ScriptedSearcher(six())), summarize=True)
    assert any("no language model is configured" in d for d in data.disclosures)
    assert all(a.summary is not None and a.summary.lead for a in data.articles)


# ====================================================================== page-fetch availability
@respx.mock
async def test_an_exhausted_fetch_allowance_degrades_to_excerpts_with_a_disclosure() -> None:
    class Spent:
        async def fetch(self, _result: SearchResult) -> Any:
            raise QuotaExhaustedError("webfetch allowance spent", tool="web_search")

    t = tool(ScriptedSearcher(six()), fetcher=Spent())
    outcome, data = await call(t)
    assert data.aggregate.n == 6
    assert {a.scored_text for a in data.articles} == {"title+snippet"}
    assert any("article pages could not be fetched" in d for d in data.disclosures)
    assert outcome.succeeded


# ===================================================================================== wiring
def test_create_chooses_the_scorer_from_settings_and_the_summarizer_from_the_router() -> None:
    from tests.component.search_support import search_settings
    from tools.sentiment_summary import LlmSummarizer

    finbert = NewsSentimentTool.create(search_settings(), router=object())
    vader = NewsSentimentTool.create(search_settings(sentiment_backend="vader"))
    assert isinstance(finbert._scorer, FinBertScorer)
    assert not finbert._scorer.loaded
    assert isinstance(finbert._summarizer, LlmSummarizer)
    assert isinstance(vader._scorer, VaderScorer)
    assert vader._summarizer is None
    assert finbert._fallback_scorer.name == "vader+fin-lexicon"


async def test_a_client_the_tool_built_is_closed_and_one_it_was_given_is_not() -> None:
    from tests.component.search_support import search_settings

    owned = NewsSentimentTool.create(search_settings())
    client = owned._closers[0]
    await owned.aclose()
    assert client.is_closed
    async with httpx.AsyncClient() as borrowed:
        shared = NewsSentimentTool.create(search_settings(), http=borrowed)
        await shared.aclose()
        assert not borrowed.is_closed


@pytest.mark.parametrize("query", ["", " ", "a", "  a  "])
def test_a_query_that_is_empty_after_trimming_is_refused(query: str) -> None:
    with pytest.raises(ValueError, match="at least 2 characters"):
        NewsSentimentArgs(query=query)


def test_a_query_is_whitespace_collapsed() -> None:
    assert NewsSentimentArgs(query="  Apple   earnings  ").query == "Apple earnings"


@pytest.mark.parametrize(
    "bad", [{"num_articles": 0}, {"num_articles": 21}, {"lookback_days": 0}, {"lookback_days": 91}]
)
def test_the_numeric_arguments_are_bounded(bad: dict[str, int]) -> None:
    with pytest.raises(ValueError, match=r"greater than or equal|less than or equal"):
        NewsSentimentArgs.model_validate({"query": "Apple", **bad})
