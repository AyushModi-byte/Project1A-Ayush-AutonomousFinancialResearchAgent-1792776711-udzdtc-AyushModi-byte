"""Rate-of-change / temporal-sensitivity detector (P21; FR-010)."""

from __future__ import annotations

from datetime import date

import pytest

from agent.temporal_sensitivity import TemporalReading, detect_temporal_sensitivity
from tests.unit.query_support import config

TODAY = date(2026, 10, 9)
CFG = config().temporal


def read(query: str) -> TemporalReading:
    return detect_temporal_sensitivity(query, CFG, today=TODAY)


@pytest.mark.parametrize(
    ("query", "signal"),
    [
        ("What's the status of the pending merger?", "pending_ma"),
        ("Is the takeover still on", "pending_ma"),
        ("Did they raise guidance", "guidance_change"),
        ("Breaking: recall", "breaking_news"),
        ("What's happening with the banks?", "whats_happening"),
        (f"What{chr(0x2019)}s happening with the banks?", "whats_happening"),
        ("How did it trade today", "intraday"),
    ],
)
def test_one_strong_cue_is_enough(query: str, signal: str) -> None:
    result = read(query)
    assert result.sensitive
    assert signal in result.signals
    assert result.as_of == TODAY


def test_one_weak_cue_alone_is_not_enough() -> None:
    result = read("A profile including recent developments")
    assert not result.sensitive
    assert result.signals == ()
    assert result.as_of is None
    assert result.as_of_requirement is None
    assert result.score == 0.5


def test_two_weak_cues_together_are_enough() -> None:
    result = read("Recent news about the company")
    assert result.sensitive
    assert set(result.signals) == {"recency", "news"}


def test_the_requirement_names_the_cues_and_the_as_of_date() -> None:
    result = read("What is happening with the banks")
    assert result.as_of_requirement is not None
    assert "whats_happening" in result.as_of_requirement
    assert "2026-10-09" in result.as_of_requirement


def test_matching_is_on_word_boundaries() -> None:
    assert not read("Revenue from acquired subsidiaries").sensitive  # 'acquired' is not 'acquire'
    assert not read("Describe the livestock business").sensitive


def test_hyphen_is_a_word_boundary() -> None:
    assert read("merger-related charges").sensitive


def test_a_plain_request_is_not_sensitive() -> None:
    result = read("Describe Coca-Cola's business model.")
    assert not result.sensitive
    assert result.score == 0.0


def test_case_does_not_matter() -> None:
    assert read("PENDING MERGER").sensitive


def test_a_phrase_inside_a_longer_word_does_not_fire() -> None:
    """'reacquisition' of shares is not a pending acquisition: the left boundary matters too."""
    assert not read("Revenue effects of share reacquisition").sensitive
    assert read("An acquisition of a rival").sensitive
