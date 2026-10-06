"""Peer scoring and selection: SIC match, size proximity, overrides, rationale (P13).

Scores are computed by hand from ``config/peer_selection.yaml`` (weights 0.6 SIC / 0.4 size; SIC
scores 1.0 / 0.75 / 0.4 / 0; size span 2 decades) - the shipped policy, loaded, not restated.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from tools.peer_config import load_peer_policy
from tools.peer_models import PeerCandidate, SubjectInfo
from tools.peer_score import Evidence, market_cap_score, select_peers, sic_level
from tools.profile_models import Origin, SicInfo, Sourced

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
POLICY = load_peer_policy()


def origin(source: str = "fmp") -> Origin:
    return Origin(source=source, as_of=date(2026, 10, 6), url="https://x.example", retrieved_at=NOW)  # type: ignore[arg-type]


def subject(sic: str | None = "7372", cap: float | None = 1.0e12) -> SubjectInfo:
    return SubjectInfo(
        ticker="SUBJ",
        name="Subject Corp",
        cik="0000000001",
        sic=SicInfo(code=sic) if sic else None,
        market_cap=Sourced[float](value=cap, origin=origin()) if cap else None,
    )


def ev(
    ticker: str,
    sic: str | None = "7372",
    cap: float | None = 1.0e12,
    sources: tuple[str, ...] = ("fmp_peers",),
    rejection: str | None = None,
) -> Evidence:
    return Evidence(
        ticker=ticker,
        sources=sources,
        name=f"{ticker} Inc",
        cik="0000000009",
        sic=Sourced[SicInfo](value=SicInfo(code=sic), origin=origin("sec_submissions"))
        if sic
        else None,
        market_cap=Sourced[float](value=cap, origin=origin()) if cap else None,
        rejection=rejection,
    )


def choose(
    evidence: list[Evidence], *, n: int = 3, user: bool = False, subj: SubjectInfo | None = None
) -> tuple[tuple[PeerCandidate, ...], tuple[str, ...]]:
    return select_peers(subj or subject(), evidence, num_peers=n, policy=POLICY, user_supplied=user)


# ====================================================================================== SIC
@pytest.mark.parametrize(
    ("subject_sic", "candidate", "level"),
    [
        ("7372", "7372", "exact"),
        ("7372", "7370", "industry_group"),  # first three digits 737
        ("7372", "7389", "major_group"),  # first two digits 73
        ("7372", "7011", "different"),  # same first digit only: 70 is another major group
        ("7372", "3011", "different"),
        ("7372", "3571", "different"),
        ("7372", None, "unknown"),
        (None, "7372", "unknown"),
        (None, None, "unknown"),
    ],
)
def test_sic_levels_follow_the_codes_hierarchy(
    subject_sic: str | None, candidate: str | None, level: str
) -> None:
    assert sic_level(subject_sic, candidate) == level


# ==================================================================================== market cap
@pytest.mark.parametrize(
    ("candidate", "score", "ratio"),
    [
        (1.0e12, 1.0, 1.0),  # equal size
        (1.0e11, 0.5, 0.1),  # 10x smaller: one decade of a two-decade span
        (1.0e13, 0.5, 10.0),  # 10x larger scores the same
        (1.0e10, 0.0, 0.01),  # 100x smaller: the span is exhausted
        (1.0e9, 0.0, 0.001),  # beyond the span stays 0, never negative
    ],
)
def test_size_proximity_falls_linearly_over_two_decades(
    candidate: float, score: float, ratio: float
) -> None:
    got, got_ratio = market_cap_score(1.0e12, candidate, 2.0)
    assert got == pytest.approx(score)
    assert got_ratio == pytest.approx(ratio)


@pytest.mark.parametrize(
    ("subject_cap", "candidate"), [(None, 1.0), (1.0, None), (0.0, 1.0), (1.0, 0.0), (-1.0, 1.0)]
)
def test_no_usable_size_is_no_score_not_a_zero_ratio(
    subject_cap: float | None, candidate: float | None
) -> None:
    assert market_cap_score(subject_cap, candidate, 2.0) == (None, None)


# =================================================================================== selection
def test_the_score_is_sixty_percent_sic_plus_forty_percent_size() -> None:
    # exact SIC (1.0) and 10x smaller (0.5): 0.6 * 1.0 + 0.4 * 0.5 = 0.80
    candidates, _ = choose([ev("AAA", "7372", 1.0e11)])
    assert candidates[0].score == pytest.approx(0.8)
    assert candidates[0].sic_score == 1.0
    assert candidates[0].market_cap_score == pytest.approx(0.5)


def test_an_industry_group_match_scores_three_quarters_on_sic() -> None:
    candidates, _ = choose([ev("AAA", "7370", 1.0e12)])
    assert candidates[0].score == pytest.approx(0.6 * 0.75 + 0.4 * 1.0)


def test_unknown_size_counts_as_zero_proximity_so_it_cannot_beat_a_known_close_size() -> None:
    """Found live: three SIC matches with no market cap (score 1.0) beat a sized one (0.84)."""
    candidates, _ = choose([ev("UNSIZED", "7372", None), ev("SIZED", "7370", 1.0e12)], n=1)
    unsized = next(c for c in candidates if c.ticker == "UNSIZED")
    assert unsized.score == pytest.approx(0.6)
    assert unsized.market_cap_score is None
    assert [c.ticker for c in candidates if c.status == "selected"] == ["SIZED"]


def test_when_the_subjects_own_size_is_unknown_the_ordering_is_by_sic_alone() -> None:
    candidates, _ = choose(
        [ev("B", "7389", 5.0), ev("A", "7372", 1.0)], subj=subject(cap=None), n=1
    )
    assert [c.ticker for c in candidates if c.status == "selected"] == ["A"]


def test_the_best_scores_are_selected_and_listed_first() -> None:
    candidates, _ = choose(
        [ev("FAR", "7372", 1.0e9), ev("NEAR", "7372", 9.0e11), ev("MID", "7372", 1.0e11)], n=2
    )
    assert [c.ticker for c in candidates][:2] == ["NEAR", "MID"]
    assert [c.status for c in candidates] == ["selected", "selected", "rejected"]


def test_a_ranked_out_candidate_is_rejected_with_its_score_and_the_count_selected() -> None:
    candidates, _ = choose([ev("A", "7372", 9.0e11), ev("B", "7372", 1.0e9)], n=1)
    loser = next(c for c in candidates if c.ticker == "B")
    assert loser.status == "rejected"
    assert "ranked below the 1 selected" in loser.reason
    assert f"{loser.score:.2f}" in loser.reason


def test_equal_scores_are_broken_by_the_closer_market_cap_then_by_ticker() -> None:
    # 0.8x and 1.25x are the same distance in log terms (|log10| equal): ticker decides
    candidates, _ = choose([ev("ZZZ", "7372", 1.25e12), ev("AAA", "7372", 0.8e12)], n=1)
    assert [c.ticker for c in candidates if c.status == "selected"] == ["AAA"]


def test_a_candidate_in_a_different_major_group_is_rejected_for_being_a_different_industry() -> (
    None
):
    candidates, _ = choose([ev("AAPL", "3571", 1.0e12)])
    assert candidates[0].status == "rejected"
    assert (
        candidates[0].reason
        == "different industry: SIC 3571 is outside the subject's major group (7372)"
    )


def test_a_candidate_whose_sic_sec_does_not_give_cannot_be_matched() -> None:
    candidates, _ = choose([ev("NOSIC", None, 1.0e12)])
    assert candidates[0].status == "rejected"
    assert candidates[0].sic_level == "unknown"
    assert "SEC gives no SIC code for NOSIC" in candidates[0].reason


def test_a_pre_rejected_candidate_keeps_its_own_reason_and_is_never_selected() -> None:
    candidates, _ = choose([ev("GHOST", rejection="not in SEC's registry"), ev("REAL")], n=3)
    assert {c.ticker: c.status for c in candidates} == {"GHOST": "rejected", "REAL": "selected"}
    assert next(c for c in candidates if c.ticker == "GHOST").reason == "not in SEC's registry"


def test_the_rationale_names_each_selected_peer_with_its_evidence() -> None:
    _, rationale = choose([ev("OTHER", "7370", 1.0e11)], n=1)
    [line] = rationale
    assert line.startswith("OTHER: proposed by fmp_peers; SIC 7370 (industry group match to 7372)")
    assert "market cap 0.1x the subject's" in line
    assert "score 0.6" in line


def test_the_candidate_keeps_the_sources_that_proposed_it() -> None:
    candidates, _ = choose([ev("A", sources=("fmp_peers", "llm"))])
    assert candidates[0].sources == ("fmp_peers", "llm")


def test_fewer_qualifying_candidates_than_requested_selects_only_those() -> None:
    candidates, rationale = choose([ev("A"), ev("B", "3571")], n=3)
    assert [c.ticker for c in candidates if c.status == "selected"] == ["A"]
    assert len(rationale) == 1


# =================================================================================== user peers
def test_caller_named_peers_are_never_filtered_by_industry_or_size() -> None:
    candidates, _ = choose([ev("AAPL", "3571", 1.0e9), ev("NOSIC", None, None)], user=True)
    assert [c.status for c in candidates] == ["selected", "selected"]


def test_caller_named_peers_keep_the_callers_order_not_the_score_order() -> None:
    candidates, rationale = choose(
        [ev("LOW", "3571", 1.0e9), ev("HIGH", "7372", 1.0e12)], user=True
    )
    assert [c.ticker for c in candidates] == ["LOW", "HIGH"]
    assert [r.split(":")[0] for r in rationale] == ["LOW", "HIGH"]


def test_a_caller_named_peer_in_another_industry_is_selected_with_a_visible_note() -> None:
    candidates, rationale = choose([ev("AAPL", "3571")], user=True)
    assert "named by the caller (not filtered)" in rationale[0]
    assert "NOTE: its industry differs from the subject's" in rationale[0]
    assert candidates[0].sic_level == "different"


def test_a_caller_named_peer_in_the_same_industry_has_no_difference_note() -> None:
    _, rationale = choose([ev("SAME", "7372")], user=True)
    assert "NOTE" not in rationale[0]


def test_a_caller_named_peer_not_in_sec_is_still_rejected() -> None:
    candidates, _ = choose([ev("PRIV", rejection="not in SEC's registry: private")], user=True)
    assert candidates[0].status == "rejected"
    assert "not in SEC" in candidates[0].reason


def test_user_peers_are_capped_at_num_peers() -> None:
    candidates, _ = choose([ev("A"), ev("B"), ev("C")], user=True, n=2)
    assert [c.status for c in candidates].count("selected") == 2


def test_beyond_the_size_span_equal_scores_are_broken_by_the_closer_market_cap() -> None:
    """Both are over 100x smaller (size score 0, equal totals); the nearer wins over ticker."""
    candidates, _ = choose([ev("AAA", "7372", 1.0e9), ev("ZZZ", "7372", 5.0e9)], n=1)
    assert candidates[0].score == candidates[1].score
    assert [c.ticker for c in candidates if c.status == "selected"] == ["ZZZ"]
