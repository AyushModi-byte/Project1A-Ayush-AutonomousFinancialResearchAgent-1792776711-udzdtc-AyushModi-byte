"""Argument and result models for ``news_sentiment`` (T05).

Scores live on one scale, ``[-1, 1]``, whichever model produced them: **VADER's compound** and
**FinBERT's P(positive) - P(negative)** are both signed, bounded and 0-centred, which is what lets
the aggregate be a plain mean and lets ``synthesis/sentiment_fact.py`` (P27) take
``sign(score - neutral band)`` without caring about the model. They are *not* the same quantity,
so one call is always scored by exactly one model (:attr:`NewsSentimentData.model`) and the result
says which; scores from different calls with different models must not be averaged.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Final, Literal

from pydantic import Field, field_validator

from ara.models.base import AraModel
from tools.search_tiers import TierBasis

__all__ = [
    "NEUTRAL_BAND",
    "RIGHTS_NOTE",
    "ArticleSentiment",
    "ArticleSummary",
    "GroundedSentence",
    "NewsSentimentArgs",
    "NewsSentimentData",
    "SentimentAggregate",
    "SentimentLabel",
    "SourceMix",
    "TrendSummary",
]

SentimentLabel = Literal["positive", "negative", "neutral"]
#: ``|score| <= NEUTRAL_BAND`` is neutral for VADER (its documented +/-0.05 convention) and for the
#: aggregate. Published in the result so the P27 alignment uses the same band.
NEUTRAL_BAND: Final[float] = 0.05
#: ARA-1's convention for news text (not a legal conclusion): keep what a citation needs, no more.
RIGHTS_NOTE: Final[str] = (
    "Articles are third-party copyright. This result keeps the title, URL, a lead excerpt of at "
    "most 500 characters and at most two quoted passages of at most 600 characters per article, "
    "each with its source; the full text is read to score it and is not returned or stored."
)


class NewsSentimentArgs(AraModel):
    """Arguments of ``news_sentiment``: ``query``, ``num_articles`` and ``lookback_days``."""

    query: str = Field(
        min_length=2, max_length=400, description="Company, ticker or topic to read the news on."
    )
    num_articles: int = Field(default=10, ge=1, le=20, description="Articles to retrieve.")
    lookback_days: int = Field(default=7, ge=1, le=90, description="Only articles this recent.")
    summarize: bool = Field(
        default=True,
        description="Add a two-sentence model summary, quote-grounded, to the first few articles. "
        "Needs a configured model; the extractive lead paragraph is always given.",
    )

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        return " ".join(value.split())


class GroundedSentence(AraModel):
    """One summary sentence and the article words it rests on."""

    text: str = Field(description="The summary sentence.")
    quote: str = Field(description="Verbatim excerpt of the article that supports it.")
    char_span: tuple[int, int] = Field(
        description="Offsets of ``quote`` in the article text that was read (``text_source``)."
    )


class ArticleSummary(AraModel):
    """What an article says, in two forms of differing trust."""

    lead: str = Field(description="Extractive: the article's first paragraph, verbatim, trimmed.")
    lead_span: tuple[int, int] | None = Field(
        default=None, description="Offsets of ``lead`` in the text read; None for a bare snippet."
    )
    text_source: Literal["page", "snippet"] = Field(
        description="'page' = the fetched article body; 'snippet' = the search excerpt only."
    )
    llm_summary: tuple[GroundedSentence, ...] = Field(
        default=(),
        description="Up to two sentences, each kept only if its quote is verbatim in the text and "
        "carries every number the sentence states. Empty when no model ran or none verified.",
    )
    llm_rejected: int = Field(default=0, ge=0, description="Proposed sentences that failed checks.")


class ArticleSentiment(AraModel):
    """One scored, de-duplicated article."""

    title: str
    url: str
    canonical_url: str
    publisher: str
    tier: int = Field(ge=1, le=5)
    tier_basis: TierBasis
    published_at: datetime | None = None
    label: SentimentLabel
    score: float = Field(ge=-1.0, le=1.0, description="Signed, -1 (negative) to +1 (positive).")
    model: str = Field(description="The model that scored this article, e.g. 'vader+fin-lexicon'.")
    scored_text: Literal["title+page", "title+snippet", "title"] = Field(
        description="What was scored: the title with the article body, with the search excerpt, "
        "or the title alone (a headline-only score is weaker evidence)."
    )
    syndicated_copies: int = Field(
        default=0, ge=0, description="Other copies of this story removed as duplicates."
    )
    summary: ArticleSummary | None = None


class SourceMix(AraModel):
    """Who the sample is made of; a sentiment from one outlet is not a market view."""

    by_tier: dict[str, int] = Field(description="Article count per source tier ('1'..'5').")
    by_publisher: dict[str, int] = Field(description="Article count per publisher host.")
    publishers: int = Field(ge=0)
    top_publisher_share: float = Field(ge=0.0, le=1.0)


class TrendSummary(AraModel):
    """Whether sentiment moved across the lookback window, from dated articles only."""

    direction: Literal["improving", "deteriorating", "flat", "insufficient"]
    dated_articles: int = Field(ge=0)
    first_half_mean: float | None = None
    second_half_mean: float | None = None
    delta: float | None = Field(default=None, description="Second-half mean minus first-half mean.")
    slope_per_day: float | None = Field(
        default=None, description="Least-squares change in score per day across dated articles."
    )
    window_start: date | None = None
    window_end: date | None = None
    note: str | None = None


class SentimentAggregate(AraModel):
    """The call's summary statistics. All are over the scored, de-duplicated articles."""

    n: int = Field(ge=0)
    mean: float | None = None
    median: float | None = None
    dispersion: float | None = Field(
        default=None, description="Sample standard deviation (n-1); None when n < 2."
    )
    label: SentimentLabel | None = Field(description="Of the mean, using ``neutral_band``.")
    neutral_band: float = NEUTRAL_BAND
    positive: int = Field(ge=0)
    negative: int = Field(ge=0)
    neutral: int = Field(ge=0)
    source_mix: SourceMix
    trend: TrendSummary


class NewsSentimentData(AraModel):
    """Result of one ``news_sentiment`` call."""

    query: str
    lookback_days: int
    retrieved_at: datetime
    model: str = Field(description="The one model that scored every article in this call.")
    model_fallback: bool = Field(
        description="True when the preferred model could not be used; see ``disclosures``."
    )
    low_sample: bool = Field(
        description="True when too few articles survived for the statistics to mean much."
    )
    min_articles: int = Field(description="The threshold ``low_sample`` was judged against.")
    articles: tuple[ArticleSentiment, ...]
    aggregate: SentimentAggregate
    retrieval_providers: tuple[str, ...] = Field(
        description="Search providers that answered, as reported by web_search."
    )
    lookback_enforced: bool = Field(
        description="False when only undated results could be had and the window could not be "
        "checked; those articles are then excluded from the trend."
    )
    dropped: dict[str, int] = Field(
        default_factory=dict,
        description="Articles removed and why: 'duplicate', 'non_english', 'unscorable'.",
    )
    disclosures: tuple[str, ...] = Field(
        default=(), description="Reduced capability a report must repeat."
    )
    rights_note: str = Field(
        default=RIGHTS_NOTE, description="What article text this result keeps, and why that is all."
    )
