"""Insight rules: each is an INTERPRETATION with premises that resolve to records (P30, PRD §40)."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from ara.models.enums import ClaimKind, InsightKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Insight, InsightPremise
from synthesis.bundle import SynthesisBundle, trace_problems
from synthesis.insights import find_hits
from synthesis.synth_config import load_synthesis_config
from tests.unit.synth_support import compose, passage, statement

CFG = load_synthesis_config().insights


def _news(evidence_id: str, text: str, entity: str = "XYZ") -> Evidence:
    return passage(evidence_id, entity, text, "news_article", 4)


def _call(evidence_id: str, text: str, entity: str = "XYZ") -> Evidence:
    return passage(evidence_id, entity, text, "earnings_transcript", 3)


def _filing(evidence_id: str, text: str, entity: str = "XYZ") -> Evidence:
    return passage(evidence_id, entity, text, "10-K", 1)


def _revenue(first: str, second: str, third: str | None = None) -> list[Evidence]:
    """Revenue for FY2023.. from two origins, so the figures are corroborated."""
    values = [first, second] + ([third] if third else [])
    labels = ["FY2023", "FY2024", "FY2025"]
    out: list[Evidence] = []
    for n, (label, value) in enumerate(zip(labels, values, strict=False)):
        out.append(statement(f"S{n}a", "XYZ", "Revenue", label, value, "sec"))
        out.append(statement(f"S{n}b", "XYZ", "Revenue", label, value, "fmp"))
    return out


def _rules(bundle: SynthesisBundle) -> dict[str, list[Insight]]:
    out: dict[str, list[Insight]] = {}
    for i in bundle.insights:
        out.setdefault(i.rule or "", []).append(i)
    return out


def _resolvable(bundle: SynthesisBundle, evidence: list[Evidence]) -> list[str]:
    return trace_problems(
        bundle.threads,
        bundle.insights,
        {e.evidence_id for e in evidence},
        {c.calc_id for c in bundle.calculations},
    )


# ============================================================================ growth vs risk text
async def test_growth_beside_a_named_risk_is_a_cross_source_insight_quoting_the_text() -> None:
    text = "Analysts warn of customer concentration at XYZ. Other news was calm."
    evidence = [
        *_revenue("100000000000", "120000000000"),
        _news("N1", text, "XYZ"),
    ]
    bundle = await compose(evidence)
    (insight,) = _rules(bundle)["growth_vs_risk_text"]
    assert insight.kind is InsightKind.CROSS_SOURCE_SYNTHESIS
    assert insight.label is ClaimKind.INTERPRETATION
    assert "Revenue rose 20.0% in FY2024 against FY2023" in insight.statement
    assert '"Analysts warn of customer concentration at XYZ."' in insight.statement
    assert "do not say whether the risk explains or offsets the growth" in insight.statement
    assert "N1" in insight.evidence_ids
    assert _resolvable(bundle, evidence) == []


async def test_falling_revenue_beside_a_risk_is_not_a_surprise_and_makes_no_insight() -> None:
    evidence = [
        *_revenue("100000000000", "80000000000"),
        _news("N1", "Concerns about customer concentration remain.", "XYZ"),
    ]
    assert "growth_vs_risk_text" not in _rules(await compose(evidence))


async def test_a_risk_in_a_document_type_not_read_as_risk_text_is_ignored() -> None:
    evidence = [
        *_revenue("100000000000", "120000000000"),
        _call("T1", "We saw customer concentration.", "XYZ"),
    ]
    assert "growth_vs_risk_text" not in _rules(await compose(evidence))


async def test_one_insight_per_company_and_topic_and_a_cap_per_company() -> None:
    texts = [
        _news("N1", "Reports of customer concentration.", "XYZ"),
        _news("N2", "More on customer concentration.", "XYZ"),
        _news("N3", "A lawsuit was filed.", "XYZ"),
        _news("N4", "Export controls tightened.", "XYZ"),
        _news("N5", "Supply constraints persist.", "XYZ"),
        _news("N6", "Intense competition worries.", "XYZ"),
    ]
    bundle = await compose([*_revenue("100000000000", "120000000000"), *texts])
    found = _rules(bundle)["growth_vs_risk_text"]
    assert len(found) == CFG.max_per_entity == 3
    assert len({i.premises[1].text for i in found}) == 3  # distinct topics


# ============================================================================ guidance vs risk
async def test_forward_looking_commentary_and_a_filing_risk_on_one_topic_make_an_insight() -> None:
    evidence = [
        passage(
            "T1",
            "XYZ",
            "We expect supply constraints to ease next quarter.",
            "earnings_transcript",
            3,
        ),
        _filing("K1", "Supply constraints could harm our results.", "XYZ"),
    ]
    (insight,) = _rules(await compose(evidence))["guidance_vs_risk"]
    assert "forward-looking language" in insight.statement
    assert '"We expect supply constraints to ease next quarter."' in insight.statement
    assert '"Supply constraints could harm our results."' in insight.statement
    assert set(insight.evidence_ids) == {"T1", "K1"}
    assert [p.evidence_ids for p in insight.premises] == [("T1",), ("K1",)]


async def test_commentary_without_forward_looking_language_makes_no_guidance_insight() -> None:
    evidence = [
        _call("T1", "Supply constraints eased last quarter.", "XYZ"),
        _filing("K1", "Supply constraints could harm our results.", "XYZ"),
    ]
    assert "guidance_vs_risk" not in _rules(await compose(evidence))


async def test_guidance_and_risk_about_different_companies_are_not_joined() -> None:
    evidence = [
        _call("T1", "We expect supply constraints to ease.", "XYZ"),
        _filing("K1", "Supply constraints could harm results.", "ABC"),
    ]
    assert "guidance_vs_risk" not in _rules(await compose(evidence))


# ============================================================================ trend inflection
async def test_growth_that_slows_by_enough_is_an_inflection() -> None:
    bundle = await compose(_revenue("100000000000", "120000000000", "126000000000"))
    (insight,) = _rules(bundle)["trend_inflection"]
    assert insight.kind is InsightKind.TREND_INFLECTION
    assert "slowed from +20.0% (FY2024) to +5.0% (FY2025)" in insight.statement
    assert len(insight.calc_ids) == 2


async def test_a_change_of_exactly_the_configured_points_counts() -> None:
    assert CFG.inflection_points == 0.10
    bundle = await compose(_revenue("100000000000", "110000000000", "132000000000"))  # +10%, +20%
    assert "accelerated from +10.0%" in _rules(bundle)["trend_inflection"][0].statement


async def test_a_smaller_change_is_not_an_inflection() -> None:
    bundle = await compose(_revenue("100000000000", "120000000000", "141600000000"))  # +20%, +18%
    assert "trend_inflection" not in _rules(bundle)


async def test_a_change_of_direction_is_an_inflection_even_when_small() -> None:
    bundle = await compose(_revenue("100000000000", "103000000000", "101000000000"))
    (insight,) = _rules(bundle)["trend_inflection"]
    assert "changing direction" in insight.statement


# ================================================================== every insight is checkable
async def test_every_insight_is_an_interpretation_with_premises_that_resolve() -> None:
    evidence = [
        *_revenue("100000000000", "120000000000", "126000000000"),
        _news("N1", "Analysts warn of customer concentration.", "XYZ"),
    ]
    bundle = await compose(evidence)
    assert bundle.insights
    known = {e.evidence_id for e in evidence} | {c.calc_id for c in bundle.calculations}
    for insight in bundle.insights:
        assert insight.label is ClaimKind.INTERPRETATION
        assert insight.premises
        for p in insight.premises:
            assert set(p.evidence_ids) | set(p.calc_ids) <= known
        assert set(insight.evidence_ids) <= known
    assert _resolvable(bundle, evidence) == []


async def test_the_quoted_words_are_in_the_source_text_up_to_whitespace() -> None:
    raw = "Intro sentence.\nThe company   faces\nintense competition in all markets.  Closing."
    hits = find_hits([passage("K1", "XYZ", raw, "10-K", 1)], CFG, ("10-K",))
    assert [h.topic for h in hits] == ["competition"]
    assert hits[0].quote == "The company faces intense competition in all markets."
    assert hits[0].quote in " ".join(raw.split())


def test_a_long_sentence_is_clipped_around_the_phrase_within_the_limit() -> None:
    raw = "x " * 400 + "intense competition " + "y " * 400 + "."
    (hit,) = find_hits([passage("K1", "XYZ", raw, "10-K", 1)], CFG, ("10-K",))
    assert len(hit.quote) <= CFG.quote_max_chars
    assert "intense competition" in hit.quote
    assert hit.quote in " ".join(raw.split())


# ===================================================================================== the model
def test_an_interpretation_without_premises_is_refused() -> None:
    with pytest.raises(ValidationError, match="lists no premises"):
        Insight(
            insight_id="ins1",
            kind=InsightKind.TREND_INFLECTION,
            statement="Growth slowed.",
            evidence_ids=("E1",),
            confidence=0.5,
        )


def test_a_premise_that_points_at_nothing_is_refused() -> None:
    with pytest.raises(ValidationError, match="names no evidence or calculation"):
        InsightPremise(text="trust me")


def test_an_insight_with_premises_is_accepted_and_defaults_to_interpretation() -> None:
    insight = Insight(
        insight_id="ins1",
        kind=InsightKind.TREND_INFLECTION,
        statement="Growth slowed. [E1]",
        evidence_ids=("E1",),
        confidence=0.5,
        premises=(InsightPremise(text="growth fell", evidence_ids=("E1",)),),
    )
    assert insight.label is ClaimKind.INTERPRETATION


async def test_guidance_and_a_risk_on_different_topics_are_not_joined() -> None:
    evidence = [
        _call("T1", "We expect supply constraints to ease next quarter."),
        _filing("K1", "Export controls could harm our results."),
    ]
    assert "guidance_vs_risk" not in _rules(await compose(evidence))
