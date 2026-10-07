"""The comparison and the verdict rule for ``fact_checker`` (P16): every branch, no I/O."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ara.models.enums import Unit
from tests.unit.fc_support import FY24_END, FY25_END, REV24, REV25, wire
from tools.fc_compare import Candidate, compare_value, judge
from tools.fc_config import ResolvedOrigin, load_fact_check_config, load_origin_map
from tools.fc_models import EvidenceItem
from tools.fc_parse import NumericClaim, validate_claim

D = Decimal
CFG = load_fact_check_config()
ORIGINS = load_origin_map()
TODAY = date(2026, 10, 7)


def claim(
    value: str = "281.7", text: str = "FY2025 revenue was $281.7 billion", **over: object
) -> NumericClaim:
    out = validate_claim(text, wire(value=D(value), **over), today=TODAY)
    assert isinstance(out, NumericClaim)
    return out


def origin(provider: str) -> ResolvedOrigin:
    found = ORIGINS.for_provider(provider)
    assert found is not None
    return found


def cand(
    provider: str = "sec_xbrl",
    value: Decimal = REV25,
    label: str = "FY2025",
    *,
    currency: str | None = "USD",
    unit: Unit = Unit.CURRENCY,
) -> Candidate:
    end = FY25_END if label == "FY2025" else FY24_END
    return Candidate(origin(provider), provider, value, unit, currency, label, end)


def compare(c: NumericClaim, target: Candidate, *others: Candidate) -> EvidenceItem:
    return compare_value(c, target, others, CFG)


# --------------------------------------------------------------------------- one value
def test_a_matching_figure_supports_with_a_small_real_gap() -> None:
    item = compare(claim(), cand())
    assert item.relation == "supports"
    assert item.diff_pct == D("0.01")  # 281.7 vs 281.724 - the gap is reported, not hidden


def test_a_rounded_claim_is_accepted_to_the_precision_it_states() -> None:
    # "$282 billion" is 0.1 % off 281.724 but precise only to +/- 0.5 billion.
    assert compare(claim("282", "revenue was $282 billion"), cand()).relation == "supports"


def test_a_vague_claim_cannot_stretch_to_a_far_figure() -> None:
    # "$2 billion" against 2.4 billion: the half-width (25 %) is capped at 5 %.
    item = compare(claim("2", "revenue was $2 billion"), cand(value=D(2_400_000_000)))
    assert item.relation == "contradicts"
    assert item.diff_pct == D("16.67")


def test_a_wrong_figure_contradicts() -> None:
    item = compare(claim("250", "revenue was $250 billion"), cand())
    assert item.relation == "contradicts"
    assert item.diff_pct == D("11.26")  # (281.724 - 250) / 281.724


def test_a_gap_inside_the_five_percent_band_still_fails_the_one_percent_tolerance() -> None:
    item = compare(claim("289.0", "revenue was $289.0 billion"), cand())  # 2.6 % off
    assert item.relation == "contradicts"
    assert item.diff_pct is not None
    assert CFG.tolerance_pct < item.diff_pct < CFG.flag_pct


@pytest.mark.parametrize(
    ("claimed", "text", "word"),
    [
        ("281700", "revenue was $281,700 billion", "1000x"),  # thousand-fold too big
        ("0.2817", "revenue was $0.2817 billion", "1/1000"),  # thousand-fold too small
    ],
)
def test_a_thousand_fold_slip_is_named_a_scale_error(claimed: str, text: str, word: str) -> None:
    item = compare(claim(claimed, text), cand())
    assert item.relation == "scale_mismatch"
    assert word in item.detail


def test_the_wrong_period_is_named_and_not_just_called_wrong() -> None:
    """The prompt's seeded error: FY2024's revenue presented as FY2025's."""
    wrong = claim("245.1", "FY2025 revenue was $245.1 billion")
    item = compare(wrong, cand(), cand(value=REV24, label="FY2024"))
    assert item.relation == "period_mismatch"
    assert "FY2024" in item.detail
    assert "FY2025" in item.detail


def test_a_wrong_figure_that_matches_no_period_is_a_plain_contradiction() -> None:
    item = compare(
        claim("250", "revenue was $250 billion"), cand(), cand(value=REV24, label="FY2024")
    )
    assert item.relation == "contradicts"


def test_a_sign_flip_is_named() -> None:
    loss = claim("281.7", "net loss of $281.7 billion", is_negative=True, metric="NetIncome")
    assert compare(loss, cand()).relation == "sign_mismatch"


def test_a_different_currency_is_not_compared() -> None:
    item = compare(claim(), cand(currency="EUR"))
    assert item.relation == "not_comparable"
    assert item.diff_pct is None


def test_a_zero_figure_does_not_divide_by_zero() -> None:
    item = compare(claim("5", "revenue was $5 billion"), cand(value=D(0)))
    assert item.relation == "contradicts"
    assert item.diff_pct is None


# --------------------------------------------------------------------------- the verdict
def item(
    provider: str, relation: str = "supports", diff: str | None = "0.01", value: Decimal = REV25
) -> EvidenceItem:
    o = origin(provider)
    return EvidenceItem(
        origin_id=o.id, origin_label=o.label, origin_kind=o.kind, tier=o.tier, source=provider,
        relation=relation,  # type: ignore[arg-type]
        detail="d", value=value, unit="currency", currency="USD",
        diff_pct=D(diff) if diff else None,
    )  # fmt: skip


def test_two_independent_origins_in_agreement_verify() -> None:
    result = judge([item("sec_xbrl"), item("fmp")], CFG)
    assert result.verdict == "verified"
    assert result.independent_support == 2
    assert 0.9 < result.confidence <= CFG.confidence.verified_cap
    assert not result.flag_for_review


def test_a_third_origin_adds_the_corroboration_bonus() -> None:
    two = judge([item("sec_xbrl"), item("fmp")], CFG).confidence
    three = judge([item("sec_xbrl"), item("fmp"), item("yahoo")], CFG)
    assert three.independent_support == 3
    assert three.confidence > two or three.confidence == CFG.confidence.verified_cap


def test_one_primary_origin_is_unverifiable_single_source_with_the_primary_cap() -> None:
    result = judge([item("sec_xbrl")], CFG)
    assert result.verdict == "unverifiable_single_source"
    assert result.confidence == CFG.confidence.single_primary_cap
    assert any("only one origin" in n for n in result.notes)


def test_one_non_primary_origin_is_never_verified_and_gets_the_lower_cap() -> None:
    result = judge([item("fmp")], CFG)
    assert result.verdict == "unverifiable_single_source"
    assert result.confidence == CFG.confidence.single_other_cap


def test_two_records_from_one_origin_are_one_vote() -> None:
    """A mirror cannot corroborate its source: Yahoo's API and Yahoo's site are one origin."""
    result = judge([item("yahoo"), item("yahoo")], CFG)
    assert result.verdict == "unverifiable_single_source"
    assert result.independent_support == 1


def test_a_lone_contradicting_non_primary_origin_cannot_strongly_refute() -> None:
    result = judge([item("fmp", "contradicts", "11.27")], CFG)
    assert result.verdict == "contradicted"
    assert result.confidence == CFG.confidence.single_other_cap
    assert result.discrepancy_pct == D("11.27")


def test_two_origins_contradicting_is_a_confident_contradiction() -> None:
    result = judge(
        [item("sec_xbrl", "period_mismatch", "13"), item("fmp", "period_mismatch", "13")], CFG
    )
    assert result.verdict == "contradicted"
    assert result.confidence > CFG.confidence.single_primary_cap


def test_support_and_contradiction_together_is_not_verified() -> None:
    items = [item("sec_xbrl"), item("fmp", "contradicts", "6.5", value=REV25 * D("0.935"))]
    result = judge(items, CFG)
    assert result.verdict == "sources_disagree"
    assert result.flag_for_review  # the origins differ by more than 5 %
    assert result.confidence < 0.5
    assert result.discrepancy_pct == D("6.5")


def test_a_small_disagreement_between_origins_is_not_flagged() -> None:
    items = [item("sec_xbrl"), item("fmp", "contradicts", "2", value=REV25 * D("0.98"))]
    result = judge(items, CFG)
    assert result.verdict == "sources_disagree"
    assert not result.flag_for_review


def test_no_comparable_evidence_is_no_evidence() -> None:
    result = judge([item("fmp", "not_comparable", None)], CFG)
    assert result.verdict == "unverifiable_no_evidence"
    assert result.confidence == 0.0
    assert judge([], CFG).verdict == "unverifiable_no_evidence"


def test_the_discrepancy_is_measured_against_the_highest_tier_origin() -> None:
    items = [item("fmp", "contradicts", "9.00"), item("sec_xbrl", "contradicts", "11.27")]
    assert judge(items, CFG).discrepancy_pct == D("11.27")  # SEC (tier 1), not FMP


def test_qualitative_confidence_never_exceeds_its_cap() -> None:
    result = judge([item("sec_xbrl"), item("fmp")], CFG, qualitative=True)
    assert result.verdict == "verified"
    assert result.confidence == CFG.confidence.qualitative_cap


def test_a_precisely_stated_claim_within_the_statement_tolerance_still_supports() -> None:
    """60.9 vs 61.0 (Blueprint §8 example): precision of the claim never narrows the 1 % rule."""
    item = compare(claim("283.0", "revenue was $283.0 billion"), cand())  # 0.45 % off
    assert item.relation == "supports"
