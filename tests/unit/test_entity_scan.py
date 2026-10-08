"""The deterministic mention scan (P21): conservative, exact, and never claims text twice."""

from __future__ import annotations

from agent.entity_scan import Mention, find_mentions
from ara.models.enums import EntityKind
from tests.unit.query_support import config, table


def scan(text: str) -> list[Mention]:
    return find_mentions(text, config(), table())


def companies(text: str) -> list[str]:
    return [m.surface for m in scan(text) if m.kind is EntityKind.COMPANY]


def test_exact_names_are_found_with_their_suffixes_and_possessives() -> None:
    assert companies("Analyze Apple Inc.'s earnings") == ["Apple Inc"]
    assert companies("Broadcom's pending acquisition") == ["Broadcom's"]


def test_a_multi_word_name_is_one_mention() -> None:
    assert companies("Look at Bank of America and Wells Fargo") == [
        "Bank of America",
        "Wells Fargo",
    ]


def test_sentence_verbs_that_happen_to_be_registrants_are_not_companies() -> None:
    assert companies("Compare Create Produce Research Investigate") == []


def test_a_punctuation_barrier_stops_a_name_spanning_two_sentences() -> None:
    assert companies("I like Apple. Microsoft too") == ["Apple", "Microsoft"]


def test_a_segment_phrase_is_not_also_read_as_a_company() -> None:
    mentions = scan("Google Cloud against AWS")
    assert [(m.kind, m.name) for m in mentions] == [
        (EntityKind.SEGMENT, "Google Cloud"),
        (EntityKind.SEGMENT, "AWS"),
    ]
    assert mentions[0].parent == "alphabet"


def test_a_parenthesised_acronym_that_is_a_segment_is_not_a_ticker() -> None:
    kinds = [m.kind for m in scan("Amazon (AWS)")]
    assert kinds.count(EntityKind.COMPANY) == 1
    assert kinds.count(EntityKind.SEGMENT) == 1


def test_cashtags_and_parenthesised_tickers_need_to_be_real_tickers() -> None:
    assert [m.ticker for m in scan("$NVDA and (AAPL) and $ZZZZ and (QQQQQ)")] == ["NVDA", "AAPL"]


def test_stopword_acronyms_are_not_tickers() -> None:
    assert scan("the (SEC) said") == []


def test_sectors_and_indices_are_catalogue_entries() -> None:
    mentions = scan("the banks and the S&P 500 and the technology sector")
    assert [(m.kind, m.name) for m in mentions] == [
        (EntityKind.SECTOR, "Banks"),
        (EntityKind.INDEX, "S&P 500"),
        (EntityKind.SECTOR, "Technology"),
    ]


def test_an_all_lowercase_query_is_scanned_case_insensitively() -> None:
    assert companies("analyze tesla") == ["tesla"]
    assert companies("Analyze tesla") == []  # mixed case: lower-case names are not trusted


def test_a_bare_prefix_is_not_a_mention() -> None:
    """'Palantir' alone is the start of 'Palantir Technologies'; the scan wants the whole name."""
    assert companies("Analyze Palantir") == []


def test_curly_apostrophes_are_normalised() -> None:
    curly = f"Analyze Apple Inc.{chr(0x2019)}s earnings"
    assert companies(curly) == ["Apple Inc"]


def test_mentions_come_back_in_order_of_appearance() -> None:
    starts = [m.start for m in scan("Microsoft then Apple then the banks")]
    assert starts == sorted(starts)
    assert len(starts) == 3
