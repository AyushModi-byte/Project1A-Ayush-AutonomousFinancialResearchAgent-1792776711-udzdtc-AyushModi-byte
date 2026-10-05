"""Aggregation maths for ``news_sentiment``: every expected figure is worked out by hand (P11)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from tools.sentiment_aggregate import TREND_FLAT_BAND, aggregate, source_mix, trend
from tools.sentiment_models import ArticleSentiment, SentimentLabel

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


def art(
    score: float,
    *,
    days_ago: float | None = 1.0,
    publisher: str = "a.com",
    tier: int = 4,
) -> ArticleSentiment:
    label: SentimentLabel = (
        "positive" if score > 0.05 else "negative" if score < -0.05 else "neutral"
    )
    return ArticleSentiment(
        title="t",
        url=f"https://{publisher}/x",
        canonical_url=f"https://{publisher}/x",
        publisher=publisher,
        tier=tier,
        tier_basis="mapped",
        published_at=None if days_ago is None else NOW - timedelta(days=days_ago),
        label=label,
        score=score,
        model="vader+fin-lexicon",
        scored_text="title",
    )


# ================================================================================ mean, spread
def test_mean_median_and_sample_dispersion_of_a_known_set() -> None:
    # scores 0.2, 0.4, 0.9: mean 0.5; median 0.4; deviations -0.3, -0.1, 0.4 -> sum sq 0.26;
    # sample variance 0.26 / 2 = 0.13; stdev = 0.360555...
    stats = aggregate([art(0.2), art(0.4), art(0.9)], now=NOW, lookback_days=7)
    assert stats.n == 3
    assert stats.mean == pytest.approx(0.5)
    assert stats.median == pytest.approx(0.4)
    assert stats.dispersion == pytest.approx(0.1300**0.5, rel=1e-9)
    assert stats.label == "positive"
    assert (stats.positive, stats.negative, stats.neutral) == (3, 0, 0)


def test_the_median_of_an_even_count_is_the_midpoint_of_the_middle_pair() -> None:
    stats = aggregate([art(-0.8), art(-0.2), art(0.2), art(0.6)], now=NOW, lookback_days=7)
    assert stats.median == pytest.approx(0.0)
    assert stats.mean == pytest.approx(-0.05)
    assert stats.label == "neutral"  # |-0.05| is inside the band, inclusive


def test_a_single_article_has_no_dispersion_not_zero() -> None:
    stats = aggregate([art(0.5)], now=NOW, lookback_days=7)
    assert stats.n == 1
    assert stats.mean == 0.5
    assert stats.dispersion is None


def test_no_articles_gives_no_statistics_at_all() -> None:
    stats = aggregate([], now=NOW, lookback_days=7)
    assert (stats.n, stats.mean, stats.median, stats.dispersion, stats.label) == (
        0,
        None,
        None,
        None,
        None,
    )
    assert stats.source_mix.publishers == 0
    assert stats.source_mix.top_publisher_share == 0.0
    assert stats.trend.direction == "insufficient"


def test_identical_scores_have_zero_dispersion() -> None:
    stats = aggregate([art(0.3), art(0.3), art(0.3)], now=NOW, lookback_days=7)
    assert stats.dispersion == 0.0


def test_label_counts_use_each_articles_own_label() -> None:
    stats = aggregate(
        [art(0.9), art(0.1), art(-0.7), art(0.0), art(0.04)], now=NOW, lookback_days=7
    )
    assert (stats.positive, stats.negative, stats.neutral) == (2, 1, 2)


@pytest.mark.parametrize(
    ("mean", "label"), [(0.06, "positive"), (0.05, "neutral"), (-0.06, "negative")]
)
def test_the_aggregate_label_follows_the_neutral_band(mean: float, label: str) -> None:
    assert aggregate([art(mean)], now=NOW, lookback_days=7).label == label


# ================================================================================= source mix
def test_source_mix_counts_tiers_publishers_and_the_top_share() -> None:
    mix = source_mix(
        [
            art(0.1, publisher="reuters.com", tier=4),
            art(0.1, publisher="reuters.com", tier=4),
            art(0.1, publisher="blog.example", tier=5),
            art(0.1, publisher="sec.gov", tier=1),
        ]
    )
    assert mix.by_tier == {"1": 1, "4": 2, "5": 1}
    assert mix.by_publisher == {"reuters.com": 2, "blog.example": 1, "sec.gov": 1}
    assert mix.publishers == 3
    assert mix.top_publisher_share == pytest.approx(0.5)


# ======================================================================================= trend
def test_an_improving_trend_compares_the_second_half_with_the_first() -> None:
    # 10-day window, midpoint 5 days ago. Older half: 6 and 8 days ago (-0.6, -0.2: mean -0.4);
    # newer half: 2 and 1 days ago (0.2, 0.6: mean 0.4). Delta = +0.8.
    articles = [
        art(-0.6, days_ago=8),
        art(-0.2, days_ago=6),
        art(0.2, days_ago=2),
        art(0.6, days_ago=1),
    ]
    result = trend(articles, now=NOW, lookback_days=10)
    assert result.direction == "improving"
    assert result.first_half_mean == pytest.approx(-0.4)
    assert result.second_half_mean == pytest.approx(0.4)
    assert result.delta == pytest.approx(0.8)
    assert result.dated_articles == 4
    assert result.window_start == (NOW - timedelta(days=10)).date()
    assert result.window_end == NOW.date()


def test_the_least_squares_slope_is_exact_on_a_straight_line() -> None:
    # score = 0.1 * day-index: a perfect line of slope +0.1 per day.
    articles = [art(0.1 * i, days_ago=10 - i) for i in range(1, 10)]  # i = 1..9 days from start
    result = trend(articles, now=NOW, lookback_days=10)
    assert result.slope_per_day == pytest.approx(0.1)


def test_a_deteriorating_trend() -> None:
    articles = [
        art(0.5, days_ago=9),
        art(0.3, days_ago=7),
        art(-0.3, days_ago=3),
        art(-0.5, days_ago=1),
    ]
    result = trend(articles, now=NOW, lookback_days=10)
    assert result.direction == "deteriorating"
    assert result.delta == pytest.approx(-0.8)
    assert result.slope_per_day is not None
    assert result.slope_per_day < 0


def test_a_change_inside_the_flat_band_is_flat() -> None:
    small = TREND_FLAT_BAND - 0.01
    articles = [
        art(0.1, days_ago=9),
        art(0.1, days_ago=7),
        art(0.1 + small, days_ago=3),
        art(0.1 + small, days_ago=1),
    ]
    assert trend(articles, now=NOW, lookback_days=10).direction == "flat"


def test_a_change_exactly_at_the_flat_band_is_not_flat() -> None:
    articles = [
        art(0.0, days_ago=9),
        art(0.0, days_ago=7),
        art(TREND_FLAT_BAND, days_ago=3),
        art(TREND_FLAT_BAND, days_ago=1),
    ]
    assert trend(articles, now=NOW, lookback_days=10).direction == "improving"


def test_one_article_in_a_half_is_insufficient_not_a_guess() -> None:
    articles = [art(-0.9, days_ago=9), art(0.9, days_ago=2), art(0.8, days_ago=1)]
    result = trend(articles, now=NOW, lookback_days=10)
    assert result.direction == "insufficient"
    assert result.delta is None
    assert result.slope_per_day is None
    assert "got 1 and 2" in (result.note or "")


def test_undated_articles_take_no_part_in_the_trend_but_stay_in_the_mean() -> None:
    articles = [
        art(0.9, days_ago=None),
        art(0.9, days_ago=None),
        art(-0.1, days_ago=2),
        art(-0.1, days_ago=1),
    ]
    stats = aggregate(articles, now=NOW, lookback_days=10)
    assert stats.n == 4
    assert stats.mean == pytest.approx(0.4)
    assert stats.trend.dated_articles == 2
    assert stats.trend.direction == "insufficient"


def test_articles_outside_the_window_are_not_dated_evidence_for_the_trend() -> None:
    articles = [
        art(0.9, days_ago=30),
        art(0.9, days_ago=20),
        art(-0.1, days_ago=2),
        art(-0.1, days_ago=1),
    ]
    assert trend(articles, now=NOW, lookback_days=10).dated_articles == 2
