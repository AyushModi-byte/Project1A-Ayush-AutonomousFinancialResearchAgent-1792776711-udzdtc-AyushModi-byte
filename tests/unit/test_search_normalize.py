"""Result normalisation, de-duplication, the date filter and query broadening (P09)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from tools.search_models import DateRange, SearchProvider
from tools.search_normalize import SYNONYMS, NormalizedResults, broaden_query, normalize_hits
from tools.search_providers import RawHit
from tools.search_tiers import load_publisher_tiering

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
TIERING = load_publisher_tiering()


def hit(url: str, *, title: str = "t", snippet: str = "s", published: str | None = None) -> RawHit:
    return RawHit(url=url, title=title, snippet=snippet, published=published)


def norm(
    *batches: tuple[SearchProvider, list[RawHit]],
    date_range: DateRange | None = None,
    limit: int = 10,
) -> NormalizedResults:
    return normalize_hits(
        list(batches),
        tiering=TIERING,
        retrieved_at=NOW,
        date_range=date_range,
        limit=limit,
    )


# =========================================================================== shape of a result
def test_every_result_carries_retrieved_at_url_and_tier() -> None:
    """The acceptance criterion, stated directly."""
    out = norm(("tavily", [hit("https://www.reuters.com/markets/x?utm_source=a")]))
    (result,) = out.results
    assert result.retrieved_at == NOW
    assert result.url == "https://www.reuters.com/markets/x?utm_source=a"
    assert result.canonical_url == "https://reuters.com/markets/x"
    assert result.publisher == "reuters.com"
    assert (result.tier, result.tier_basis) == (4, "mapped")
    assert result.rank == 1


def test_an_unlisted_publisher_is_tier_five_and_labelled_unclassified() -> None:
    (result,) = norm(("tavily", [hit("https://some-blog.example/post")])).results
    assert (result.tier, result.tier_basis) == (5, "unclassified")


def test_a_title_is_whitespace_collapsed_and_falls_back_to_the_host() -> None:
    out = norm(
        (
            "tavily",
            [
                hit("https://a.example/1", title="  Two\n lines  "),
                hit("https://b.example/2", title=""),
            ],
        )
    )
    assert [r.title for r in out.results] == ["Two lines", "b.example"]


def test_a_snippet_is_trimmed_and_a_score_is_kept() -> None:
    raw = RawHit(url="https://a.example/1", title="t", snippet="<b>x</b> " * 400, score=0.5)
    (result,) = norm(("tavily", [raw])).results
    assert len(result.snippet) <= 500
    assert "<b>" not in result.snippet
    assert result.score == 0.5


# =========================================================================== de-duplication
def test_the_same_page_spelled_three_ways_is_one_result() -> None:
    out = norm(
        (
            "tavily",
            [
                hit("https://www.example.com/story?utm_source=x#c"),
                hit("http://example.com/story/"),
                hit("https://m.example.com/story/amp"),
            ],
        )
    )
    assert len(out.results) == 1
    assert (
        out.results[0].url == "https://www.example.com/story?utm_source=x#c"
    )  # first spelling kept
    assert out.dropped == {"duplicate": 2}


def test_distinct_pages_that_differ_only_by_a_content_parameter_both_survive() -> None:
    out = norm(("tavily", [hit("https://a.example/s?id=7"), hit("https://a.example/s?id=8")]))
    assert len(out.results) == 2
    assert out.dropped == {}


def test_a_duplicate_across_providers_credits_the_later_one_as_also_from() -> None:
    out = norm(
        ("tavily", [hit("https://example.com/a")]),
        ("duckduckgo", [hit("http://www.example.com/a/"), hit("https://example.com/b")]),
    )
    first, second = out.results
    assert (first.provider, first.also_from) == ("tavily", ("duckduckgo",))
    assert (second.provider, second.also_from) == ("duckduckgo", ())
    assert out.dropped == {"duplicate": 1}


def test_a_repeat_from_the_same_provider_is_not_listed_as_also_from() -> None:
    out = norm(("tavily", [hit("https://example.com/a"), hit("https://example.com/a?utm_x=1")]))
    assert out.results[0].also_from == ()


def test_provider_order_decides_rank_and_the_limit_cuts_surplus_without_counting_it_dropped() -> (
    None
):
    out = norm(
        ("tavily", [hit(f"https://a.example/{i}") for i in range(3)]),
        ("duckduckgo", [hit(f"https://b.example/{i}") for i in range(3)]),
        limit=4,
    )
    assert [r.rank for r in out.results] == [1, 2, 3, 4]
    assert [r.provider for r in out.results] == ["tavily"] * 3 + ["duckduckgo"]
    assert out.dropped == {}


def test_a_result_with_no_citable_address_is_dropped_and_counted() -> None:
    out = norm(
        ("tavily", [hit("not a url"), hit("ftp://x.example/f"), hit("https://ok.example/1")])
    )
    assert len(out.results) == 1
    assert out.dropped == {"no_usable_url": 2}


# =========================================================================== dates and the filter
def test_published_at_is_parsed_from_the_providers_string() -> None:
    (result,) = norm(
        ("tavily", [hit("https://a.example/1", published="Thu, 01 Oct 2026 08:55:42 GMT")])
    ).results
    assert result.published_at == datetime(2026, 10, 1, 8, 55, 42, tzinfo=UTC)


def test_without_a_range_an_undated_or_unparseable_result_is_kept_with_no_date() -> None:
    out = norm(
        ("tavily", [hit("https://a.example/1"), hit("https://a.example/2", published="soonish")])
    )
    assert [r.published_at for r in out.results] == [None, None]
    assert out.dropped == {}


def test_a_date_range_keeps_only_results_inside_it() -> None:
    window = DateRange(start=date(2026, 9, 28), end=date(2026, 10, 3))
    out = norm(
        (
            "tavily",
            [
                hit("https://a.example/in-start", published="2026-09-28T00:00:00Z"),
                hit("https://a.example/in-end", published="2026-10-03T23:59:59Z"),
                hit("https://a.example/before", published="2026-09-27T23:59:59Z"),
                hit("https://a.example/after", published="2026-10-04T00:00:00Z"),
            ],
        ),
        date_range=window,
    )
    assert [r.canonical_url for r in out.results] == [
        "https://a.example/in-start",
        "https://a.example/in-end",
    ]
    assert out.dropped == {"out_of_range": 2}


def test_a_date_range_drops_undated_and_unparseable_results_rather_than_letting_them_through() -> (
    None
):
    window = DateRange(start=date(2026, 9, 1), end=None)
    out = norm(
        (
            "duckduckgo",
            [
                hit("https://a.example/undated"),
                hit("https://a.example/garbled", published="whenever"),
                hit("https://a.example/future", published="2027-01-01T00:00:00Z"),
                hit("https://a.example/ok", published="2026-10-01T00:00:00Z"),
            ],
        ),
        date_range=window,
    )
    assert [r.canonical_url for r in out.results] == ["https://a.example/ok"]
    assert out.dropped == {"undated": 3}


def test_an_open_ended_range_has_no_upper_bound() -> None:
    out = norm(
        ("tavily", [hit("https://a.example/1", published="2026-10-04T00:00:00Z")]),
        date_range=DateRange(start=date(2026, 10, 1), end=None),
    )
    assert len(out.results) == 1


def test_the_date_range_model_refuses_an_empty_or_reversed_window() -> None:
    with pytest.raises(ValueError, match="start, an end, or both"):
        DateRange()
    with pytest.raises(ValueError, match="after its end"):
        DateRange(start=date(2026, 10, 5), end=date(2026, 10, 1))


# =========================================================================== broadening
@pytest.mark.parametrize(
    ("query", "broader"),
    [
        ("Tesla recalls", "Tesla safety recalls"),
        ("MSFT earnings", "MSFT quarterly results"),
        ("Nvidia revenue guidance", "Nvidia sales outlook"),
        ("Apple CEO", "Apple chief executive"),
        ("Apple Buyback", "Apple share repurchase"),
    ],
)
def test_a_known_finance_term_is_replaced_by_its_synonym(query: str, broader: str) -> None:
    assert broaden_query(query) == broader


def test_only_the_term_is_replaced_not_a_substring_of_another_word() -> None:
    assert broaden_query("recalled by ceoship") is None  # neither is a whole listed word


def test_quotes_operators_and_site_filters_are_stripped_when_no_synonym_applies() -> None:
    assert broaden_query('"unlikely phrase here"') == "unlikely phrase here"
    assert broaden_query("tesla AND battery NOT lithium") == "tesla battery lithium"
    assert broaden_query("margins site:sec.gov") == "margins"


def test_a_synonym_is_preferred_over_stripping() -> None:
    assert broaden_query('"Tesla" earnings') == '"Tesla" quarterly results'


def test_there_is_no_broadening_when_no_rule_applies() -> None:
    assert broaden_query("Microsoft Azure growth") is None


def test_broadening_an_all_operator_query_yields_none_not_an_empty_query() -> None:
    assert broaden_query('"" OR AND') is None


def test_the_synonym_table_has_no_identity_entries_and_lower_case_keys() -> None:
    """An entry mapping a word to itself would make broadening a no-op that reports success."""
    for word, synonym in SYNONYMS.items():
        assert word != synonym.lower()
        assert word == word.lower()


def test_broadening_is_idempotent_enough_not_to_loop() -> None:
    """Applying the table to its own output must reach a fixed point within two steps."""
    for word in SYNONYMS:
        once = broaden_query(word)
        assert once is not None
        twice = broaden_query(once)
        assert twice is None or broaden_query(twice) is None
