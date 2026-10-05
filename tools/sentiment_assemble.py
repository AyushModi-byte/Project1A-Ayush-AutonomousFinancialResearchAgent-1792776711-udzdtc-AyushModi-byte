"""Pure assembly steps for ``news_sentiment`` (T05): filtering, text, disclosures, provenance.

Split from :mod:`tools.news_sentiment` so the tool file holds orchestration only.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ara.models.enums import DocType
from ara.models.primitives import Provenance
from tools.search_models import SearchResult
from tools.sentiment_models import ArticleSentiment
from tools.sentiment_scorers import Score, ScorerOutcome
from tools.sentiment_text import Candidate, detect_language
from tools.web_fetch import FetchedPage

__all__ = [
    "candidate",
    "disclose",
    "filter_articles",
    "headline_only",
    "make_article",
    "nonzero",
    "provenance_for",
    "text_to_score",
]

TOOL_NAME = "news_sentiment"
_SCORED_CHARS = 1200
_SNIPPET_IN_PROVENANCE = 300


def filter_articles(
    hits: tuple[SearchResult, ...], now: datetime, lookback_days: int, dropped: dict[str, int]
) -> list[SearchResult]:
    """Drop confidently non-English articles and dated ones outside the window."""
    start = now - timedelta(days=lookback_days)
    kept: list[SearchResult] = []
    dropped.update({"non_english": 0, "out_of_window": 0})
    for hit in hits:
        if detect_language(f"{hit.title}. {hit.snippet}") == "non_english":
            dropped["non_english"] += 1
        elif hit.published_at is not None and not start <= hit.published_at <= now:
            dropped["out_of_window"] += 1
        else:
            kept.append(hit)
    return kept


def candidate(index: int, result: SearchResult) -> Candidate:
    """Describe a result to the de-duplicator."""
    return Candidate(index, result.title, result.snippet, result.tier, result.publisher)


def text_to_score(result: SearchResult, page: FetchedPage | None) -> tuple[str, str]:
    """The text to score and which kind it is. The title leads: it is what the editor chose."""
    body, kind = (page.text, "title+page") if page else (result.snippet, "title+snippet")
    flat = " ".join(body.split())[:_SCORED_CHARS]
    if not flat:
        return result.title, "title"
    return f"{result.title}. {flat}", kind


def make_article(
    result: SearchResult, score: Score, model: str, kind: str, copies: int
) -> ArticleSentiment:
    """Build the scored article record."""
    return ArticleSentiment(
        title=result.title,
        url=result.url,
        canonical_url=result.canonical_url,
        publisher=result.publisher,
        tier=result.tier,
        tier_basis=result.tier_basis,
        published_at=result.published_at,
        label=score.label,
        score=score.score,
        model=model,
        scored_text=kind,  # type: ignore[arg-type]
        syndicated_copies=copies,
    )


def nonzero(counts: dict[str, int]) -> str:
    """Render the non-zero counts for an error message."""
    return ", ".join(f"{k}={v}" for k, v in counts.items() if v) or "nothing"


def disclose(
    disclosures: list[str],
    outcome: ScorerOutcome,
    low_sample: bool,
    n: int,
    minimum: int,
    enforced: bool,
    dropped: dict[str, int],
) -> None:
    """Append the disclosures a report must repeat."""
    if outcome.fell_back:
        disclosures.append(
            f"FinBERT was unavailable ({(outcome.reason or 'unknown reason')[:160]}); every "
            f"article was scored with {outcome.model}, a general-purpose lexicon model that is "
            "coarser on finance text"
        )
    if low_sample:
        disclosures.append(
            f"only {n} article(s) survived filtering (threshold {minimum}); the mean, dispersion "
            "and trend are weak evidence"
        )
    if not enforced:
        disclosures.append(
            "no result carried a publication date, so lookback_days could not be applied to the "
            "search; undated articles are excluded from the trend"
        )
    if dropped.get("non_english"):
        disclosures.append(f"{dropped['non_english']} apparently non-English article(s) removed")
    if dropped.get("duplicate"):
        disclosures.append(f"{dropped['duplicate']} syndicated duplicate(s) collapsed")


def headline_only(articles: list[ArticleSentiment]) -> list[str]:
    """Disclose articles scored on the headline alone."""
    count = sum(a.scored_text == "title" for a in articles)
    return [f"{count} article(s) scored on the headline alone"] if count else []


def provenance_for(result: SearchResult, now: datetime) -> Provenance:
    """Provenance for one article that fed the result."""
    return Provenance(
        tool=TOOL_NAME,
        doc_type=DocType.NEWS_ARTICLE,
        tier=result.tier,
        url=result.url,
        retrieved_at=now.astimezone(UTC),
        as_of=result.published_at.date() if result.published_at else None,
        snippet=result.snippet[:_SNIPPET_IN_PROVENANCE] or None,
    )
