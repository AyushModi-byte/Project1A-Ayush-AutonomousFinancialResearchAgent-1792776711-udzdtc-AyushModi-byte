"""Aggregation for ``news_sentiment`` (T05): mean, dispersion, source mix, trend.

All arithmetic is here and is plain, checkable maths - the point of putting it in one pure module
is that the golden tests can state the expected figure by hand.

* **mean / median** - of the article scores, unweighted. Source tier is *reported* (``source_mix``),
  not used as a weight: a weight would be an unvalidated policy hidden inside the headline number.
* **dispersion** - the *sample* standard deviation (n - 1); ``None`` for a single article, where a
  spread is undefined and ``0`` would claim unanimity.
* **trend** - the lookback window is split at its midpoint; the trend is the second-half mean minus
  the first-half mean, plus the least-squares slope per day. Only *dated* articles take part, and
  each half needs at least two, else the direction is ``insufficient`` rather than a guess from one
  article. ``|delta| < 0.10`` is called ``flat`` - a policy default, not a measured noise floor.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

from tools.sentiment_models import (
    ArticleSentiment,
    SentimentAggregate,
    SourceMix,
    TrendSummary,
)
from tools.sentiment_scorers import label_for

__all__ = ["TREND_FLAT_BAND", "aggregate", "source_mix", "trend"]

TREND_FLAT_BAND: Final[float] = 0.10
_MIN_PER_HALF: Final[int] = 2
_SECONDS_PER_DAY: Final[float] = 86_400.0


def aggregate(
    articles: Sequence[ArticleSentiment], *, now: datetime, lookback_days: int
) -> SentimentAggregate:
    """Summarise the scored articles."""
    scores = [a.score for a in articles]
    counts = Counter(a.label for a in articles)
    mean = statistics.fmean(scores) if scores else None
    label = label_for(mean) if mean is not None else None
    return SentimentAggregate(
        n=len(scores),
        mean=mean,
        median=statistics.median(scores) if scores else None,
        dispersion=statistics.stdev(scores) if len(scores) >= 2 else None,
        label=label,
        positive=counts["positive"],
        negative=counts["negative"],
        neutral=counts["neutral"],
        source_mix=source_mix(articles),
        trend=trend(articles, now=now, lookback_days=lookback_days),
    )


def source_mix(articles: Sequence[ArticleSentiment]) -> SourceMix:
    """Count the sample by tier and publisher."""
    publishers = Counter(a.publisher for a in articles)
    tiers = Counter(str(a.tier) for a in articles)
    top = max(publishers.values()) / len(articles) if articles else 0.0
    return SourceMix(
        by_tier=dict(sorted(tiers.items())),
        by_publisher=dict(publishers.most_common()),
        publishers=len(publishers),
        top_publisher_share=top,
    )


def trend(
    articles: Sequence[ArticleSentiment], *, now: datetime, lookback_days: int
) -> TrendSummary:
    """Compare the second half of the lookback window with the first."""
    window_start = now - timedelta(days=lookback_days)
    dated = [
        (a.published_at, a.score)
        for a in articles
        if a.published_at is not None and window_start <= a.published_at <= now
    ]
    span = {"start": window_start.date(), "end": now.date()}
    midpoint = window_start + timedelta(days=lookback_days / 2)
    first = [s for t, s in dated if t < midpoint]
    second = [s for t, s in dated if t >= midpoint]
    if len(first) < _MIN_PER_HALF or len(second) < _MIN_PER_HALF:
        return TrendSummary(
            direction="insufficient",
            note=f"needs {_MIN_PER_HALF}+ dated articles in each half of the window; "
            f"got {len(first)} and {len(second)}",
            dated_articles=len(dated),
            window_start=span["start"],
            window_end=span["end"],
        )
    delta = statistics.fmean(second) - statistics.fmean(first)
    xs = [(t - window_start).total_seconds() / _SECONDS_PER_DAY for t, _ in dated]
    ys = [s for _, s in dated]
    return TrendSummary(
        direction="flat"
        if abs(delta) < TREND_FLAT_BAND
        else "improving"
        if delta > 0
        else "deteriorating",
        first_half_mean=statistics.fmean(first),
        second_half_mean=statistics.fmean(second),
        delta=delta,
        slope_per_day=_slope(xs, ys),
        dated_articles=len(dated),
        window_start=span["start"],
        window_end=span["end"],
    )


def _slope(xs: list[float], ys: list[float]) -> float:
    """Ordinary least-squares slope. The caller guarantees two distinct times (one per half)."""
    mean_x, mean_y = statistics.fmean(xs), statistics.fmean(ys)
    denominator = sum((x - mean_x) ** 2 for x in xs)
    return sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / denominator
