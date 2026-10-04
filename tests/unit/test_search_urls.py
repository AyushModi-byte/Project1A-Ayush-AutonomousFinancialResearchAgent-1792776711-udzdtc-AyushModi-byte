"""Canonical URLs, publication-date parsing, snippet trimming and the date-range test (P09).

The canonical form is what de-duplication keys on, so each rule is pinned by an example of the
duplicate it merges *and* an example of the distinct page it must not merge.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from tools.search_urls import (
    canonicalize_url,
    host_of,
    in_range,
    parse_published_at,
    trim_snippet,
)

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


# =========================================================================== canonical URLs
@pytest.mark.parametrize(
    ("raw", "canonical"),
    [
        # the same article, spelled the ways search engines return it
        ("https://www.example.com/story?utm_source=x#comments", "https://example.com/story"),
        ("http://example.com/story/", "https://example.com/story"),
        ("https://m.example.com/story/amp", "https://example.com/story"),
        ("https://amp.example.com/story", "https://example.com/story"),
        ("HTTPS://WWW.EXAMPLE.COM/story", "https://example.com/story"),
        ("//example.com/story", "https://example.com/story"),
        ("  https://example.com/story  ", "https://example.com/story"),
        # tracking parameters go; content-selecting ones stay, sorted
        ("https://example.com/s?fbclid=1&gclid=2&id=7", "https://example.com/s?id=7"),
        ("https://example.com/s?utm_medium=a&utm_campaign=b", "https://example.com/s"),
        ("https://example.com/s?b=2&a=1", "https://example.com/s?a=1&b=2"),
        ("https://example.com/s?page=2&utm_source=x", "https://example.com/s?page=2"),
        ("https://example.com/s?q=", "https://example.com/s?q="),
        # ports, user-info, the root
        ("https://example.com:443/x", "https://example.com/x"),
        ("http://example.com:80/x", "https://example.com/x"),
        ("https://user:pw@example.com/x", "https://example.com/x"),
        ("https://example.com", "https://example.com/"),
        ("https://example.com//a//b/", "https://example.com/a/b"),
        # percent-escapes
        ("https://example.com/a%7Eb", "https://example.com/a~b"),
        ("https://example.com/caf%C3%A9", "https://example.com/caf%C3%A9"),
        ("https://example.com/café", "https://example.com/caf%C3%A9"),
        ("https://example.com/a%2fb", "https://example.com/a%2Fb"),
    ],
)
def test_the_canonical_form_merges_spellings_of_the_same_page(raw: str, canonical: str) -> None:
    assert canonicalize_url(raw) == canonical


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("https://example.com/s?id=7", "https://example.com/s?id=8"),
        ("https://example.com/s?page=1", "https://example.com/s?page=2"),
        ("https://example.com/a", "https://example.com/A"),  # paths are case-sensitive
        ("https://example.com:8443/x", "https://example.com/x"),  # another port, another server
        ("https://example.com/a%2Fb", "https://example.com/a/b"),  # an escaped slash is not one
        ("https://news.example.com/x", "https://example.com/x"),  # a real subdomain
        ("https://www.com/x", "https://com/x"),  # not a "www." prefix: no registrable domain left
    ],
)
def test_the_canonical_form_does_not_merge_distinct_pages(one: str, other: str) -> None:
    """Merging two genuinely different pages is a worse error than keeping a duplicate."""
    assert canonicalize_url(one) != canonicalize_url(other)


@pytest.mark.parametrize(
    "bad", ["", "not a url", "ftp://example.com/x", "mailto:a@b.com", "https://", "javascript:1"]
)
def test_an_address_that_cannot_be_cited_is_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="http"):
        canonicalize_url(bad)


def test_canonicalisation_is_idempotent() -> None:
    once = canonicalize_url("http://www.Example.com/a%7Eb/?utm_source=x&z=1&a=2#f")
    assert canonicalize_url(once) == once


def test_host_of_returns_the_canonical_host() -> None:
    assert host_of("https://WWW.Reuters.com/markets/?utm_source=x") == "reuters.com"
    assert host_of("https://uk.reuters.com/x") == "uk.reuters.com"


# =========================================================================== publication dates
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Thu, 01 Oct 2026 08:55:42 GMT", datetime(2026, 10, 1, 8, 55, 42, tzinfo=UTC)),
        ("2026-10-01T08:55:42Z", datetime(2026, 10, 1, 8, 55, 42, tzinfo=UTC)),
        ("2026-10-01T10:55:42+02:00", datetime(2026, 10, 1, 8, 55, 42, tzinfo=UTC)),
        ("2026-10-01T08:55:42", datetime(2026, 10, 1, 8, 55, 42, tzinfo=UTC)),
        ("20261001T085542Z", datetime(2026, 10, 1, 8, 55, 42, tzinfo=UTC)),
        ("2026-10-01", datetime(2026, 10, 1, 0, 0, tzinfo=UTC)),
    ],
)
def test_the_three_real_date_formats_parse_to_utc(raw: str, expected: datetime) -> None:
    parsed, note = parse_published_at(raw, now=NOW)
    assert parsed == expected
    assert note is None


@pytest.mark.parametrize("raw", [None, "", "   "])
def test_no_date_is_none_without_a_note(raw: str | None) -> None:
    assert parse_published_at(raw, now=NOW) == (None, None)


@pytest.mark.parametrize("raw", ["yesterday-ish", "13/45/2026", "20261345T000000Z"])
def test_an_unparseable_date_is_none_with_a_note_never_a_guess(raw: str) -> None:
    parsed, note = parse_published_at(raw, now=NOW)
    assert parsed is None
    assert note is not None
    assert "unparseable" in note


def test_a_future_date_is_rejected_rather_than_trusted() -> None:
    parsed, note = parse_published_at("2026-12-25T00:00:00Z", now=NOW)
    assert parsed is None
    assert note is not None
    assert "future" in note


def test_a_date_within_a_days_clock_skew_is_accepted() -> None:
    parsed, note = parse_published_at("2026-10-06T00:00:00Z", now=NOW)
    assert parsed is not None
    assert note is None


def test_a_non_string_date_is_reported_not_crashed_on() -> None:
    parsed, note = parse_published_at(1759660000, now=NOW)
    assert parsed is None
    assert note is not None
    assert "int" in note


# =========================================================================== date range
def test_in_range_is_inclusive_on_both_ends_in_utc() -> None:
    start, end = date(2026, 10, 1), date(2026, 10, 5)
    assert in_range(datetime(2026, 10, 1, 0, 0, tzinfo=UTC), start, end)
    assert in_range(datetime(2026, 10, 5, 23, 59, 59, tzinfo=UTC), start, end)
    assert not in_range(datetime(2026, 9, 30, 23, 59, 59, tzinfo=UTC), start, end)
    assert not in_range(datetime(2026, 10, 6, 0, 0, tzinfo=UTC), start, end)


def test_an_open_ended_range_has_no_bound_on_that_side() -> None:
    moment = datetime(2026, 10, 3, tzinfo=UTC)
    assert in_range(moment, date(2026, 10, 1), None)
    assert in_range(moment, None, date(2026, 10, 5))
    assert not in_range(moment, date(2026, 10, 4), None)


# =========================================================================== snippets
def test_a_snippet_is_tag_stripped_unescaped_and_whitespace_collapsed() -> None:
    raw = "<p>Azure  grew\n41%  &amp; more</p>\t<b>fast</b>"
    assert trim_snippet(raw) == "Azure grew 41% & more fast"


def test_a_long_snippet_is_cut_at_a_word_with_a_visible_ellipsis() -> None:
    text = "alpha beta gamma delta " * 100
    out = trim_snippet(text, 50)
    assert len(out) <= 50
    assert out.endswith("…")
    assert not out[:-1].endswith("alph")  # not mid-word
    assert out[:-1].rstrip().split()[-1] in {"alpha", "beta", "gamma", "delta"}


def test_a_short_snippet_is_returned_whole_and_none_is_empty() -> None:
    assert trim_snippet("short") == "short"
    assert trim_snippet(None) == ""
    assert trim_snippet("") == ""


def test_a_single_unbroken_token_is_still_cut_to_the_limit() -> None:
    out = trim_snippet("x" * 1000, 40)
    assert len(out) == 40
    assert out.endswith("…")
