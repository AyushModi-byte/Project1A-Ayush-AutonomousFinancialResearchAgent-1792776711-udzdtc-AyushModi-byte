"""Sentiment-fact alignment: direction comparison, neutral bands, divergence insights (P30)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import pytest
import yaml

from agent.synth_calc import ToolCalculationProvider
from ara.ids import IdFactory
from ara.models.enums import ClaimKind, InsightKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Insight
from synthesis.conflict_config import load_conflict_config
from synthesis.conflict_stance import StanceClassifier, StanceProposal
from synthesis.derived import DerivedAnalyzer, GrowthFact, settle_values
from synthesis.engine import ConflictEngine
from synthesis.sentiment_fact import Alignment, align
from synthesis.synth_config import load_synthesis_config
from tests.unit.resolution_support import NOW, ROOT, Rig
from tests.unit.synth_support import news, passage, statement
from tools.calculation_engine import CalculationEngineTool

CFG = load_synthesis_config()
STANCE = load_conflict_config().stance
RIG = Rig.build()


async def _growth(prior: str, current: str, entity: str = "XYZ") -> list[GrowthFact]:
    """Real growth facts from the real engine for two years of revenue from two origins."""
    evidence = [
        statement("S1", entity, "Revenue", "FY2023", prior, "sec"),
        statement("S2", entity, "Revenue", "FY2023", prior, "fmp"),
        statement("S3", entity, "Revenue", "FY2024", current, "sec"),
        statement("S4", entity, "Revenue", "FY2024", current, "fmp"),
    ]
    conflicts = ConflictEngine().detect_numeric(evidence).conflicts
    resolutions = RIG.resolver.resolve_all(conflicts, evidence, now=NOW)
    settled = settle_values(evidence, conflicts, resolutions)
    provider = ToolCalculationProvider(CalculationEngineTool(ids=IdFactory()))
    return list((await DerivedAnalyzer(CFG.derived, provider).run(settled)).growth)


def _coverage(entity: str, *scores: str) -> list[Evidence]:
    return [news(f"N{i}", entity, s, day=i + 1) for i, s in enumerate(scores)]


async def _align(
    coverage: list[Evidence], growth: list[GrowthFact], classifier: StanceClassifier | None = None
) -> tuple[list[Alignment], list[Insight], list[str]]:
    return await align(coverage, growth, CFG.alignment, STANCE, classifier, {})


# ============================================================================== the comparison
async def test_positive_coverage_against_falling_revenue_is_a_divergence_insight() -> None:
    growth = await _growth("100000000000", "80000000000")
    alignments, insights, _ = await _align(_coverage("XYZ", "0.6", "0.7", "0.5"), growth)
    (a,) = alignments
    assert (a.sentiment_direction, a.fact_direction, a.verdict) == (
        "positive",
        "negative",
        "divergent",
    )
    (insight,) = insights
    assert insight.kind is InsightKind.SENTIMENT_FACT_DIVERGENCE
    assert insight.label is ClaimKind.INTERPRETATION
    assert insight.rule == "sentiment_fact_divergence"
    assert "fell 20.0%" in insight.statement
    assert "mean score +0.60 over 3 items" in insight.statement
    assert "not a finding about which is right" in insight.statement


async def test_negative_coverage_against_rising_revenue_is_a_divergence_too() -> None:
    growth = await _growth("100000000000", "130000000000")
    alignments, insights, _ = await _align(_coverage("XYZ", "-0.6", "-0.7"), growth)
    assert alignments[0].verdict == "divergent"
    assert len(insights) == 1


async def test_the_insight_lists_premises_and_counter_evidence() -> None:
    growth = await _growth("100000000000", "80000000000")
    coverage = _coverage("XYZ", "0.6", "0.7", "-0.4")  # N2 points the other way
    _, (insight,), _ = await _align(coverage, growth)
    assert len(insight.premises) == 2
    assert set(insight.evidence_ids) >= {"N0", "N1", "N2", "S3", "S1"}
    assert insight.calc_ids == (growth[0].calc_id,)
    assert insight.counter_evidence_ids == ("N2",)
    assert all(p.evidence_ids or p.calc_ids for p in insight.premises)


async def test_agreement_is_recorded_but_makes_no_insight() -> None:
    growth = await _growth("100000000000", "130000000000")
    alignments, insights, _ = await _align(_coverage("XYZ", "0.6", "0.7"), growth)
    assert alignments[0].verdict == "aligned"
    assert insights == []


# ================================================================================ neutral bands
async def test_a_mean_exactly_at_the_band_is_neutral_and_claims_nothing() -> None:
    growth = await _growth("100000000000", "80000000000")
    band = CFG.alignment.sentiment_band
    alignments, insights, _ = await _align(_coverage("XYZ", str(band), str(band)), growth)
    assert alignments[0].sentiment_direction == "neutral"
    assert alignments[0].verdict == "inconclusive"
    assert insights == []


async def test_a_mean_just_outside_the_band_is_a_direction() -> None:
    growth = await _growth("100000000000", "80000000000")
    alignments, _, _ = await _align(_coverage("XYZ", "0.26", "0.26"), growth)
    assert alignments[0].sentiment_direction == "positive"


async def test_growth_exactly_at_the_fact_band_is_flat() -> None:
    growth = await _growth("100000000000", "102000000000")  # exactly +2%
    assert growth[0].growth == Decimal("0.02")
    alignments, insights, _ = await _align(_coverage("XYZ", "0.7", "0.7"), growth)
    assert alignments[0].fact_direction == "neutral"
    assert insights == []


async def test_too_few_items_is_inconclusive_not_a_direction() -> None:
    growth = await _growth("100000000000", "80000000000")
    alignments, insights, _ = await _align(_coverage("XYZ", "0.9"), growth)
    assert alignments[0].sentiment_direction == "inconclusive"
    assert insights == []


async def test_scores_that_cancel_out_are_neutral_not_divergent() -> None:
    growth = await _growth("100000000000", "80000000000")
    alignments, insights, _ = await _align(_coverage("XYZ", "0.9", "-0.9"), growth)
    assert alignments[0].sentiment_mean == 0.0
    assert insights == []


async def test_sentiment_with_no_factual_trend_is_noted_not_compared() -> None:
    alignments, insights, notes = await _align(_coverage("XYZ", "0.7", "0.8"), [])
    assert alignments == []
    assert insights == []
    assert any("no factual trend" in n for n in notes)


async def test_coverage_of_one_company_is_not_compared_with_another_companys_figures() -> None:
    growth = await _growth("100000000000", "80000000000", entity="OTHER")
    alignments, _, notes = await _align(_coverage("XYZ", "0.7", "0.8"), growth)
    assert alignments == []
    assert any("XYZ" in n for n in notes)


async def test_the_trend_metric_preference_follows_the_configuration() -> None:
    assert CFG.alignment.trend_metrics[0] == "Revenue"


# ============================================================================== management tone
class _Tone:
    def __init__(self, answers: list[StanceProposal]) -> None:
        self.answers = answers

    async def classify(
        self, entity: str, topic: str, passages: Sequence[tuple[str, str]]
    ) -> Sequence[StanceProposal]:
        return self.answers


GOOD = "record revenue and a strong outlook"
BAD = "revenue fell and margins weakened"


def _calls(growth_prior: str = "100000000000") -> list[Evidence]:
    return [
        passage("T1", "XYZ", f"Management said {GOOD} this quarter.", "earnings_transcript", 3),
        passage("T2", "XYZ", f"Management said {GOOD} for next year.", "earnings_release", 3),
    ]


async def test_management_tone_is_scored_from_verified_quotes() -> None:
    growth = await _growth("100000000000", "80000000000")
    tone = _Tone(
        [
            StanceProposal(evidence_id="T1", stance="positive", quote=GOOD),
            StanceProposal(evidence_id="T2", stance="positive", quote=GOOD),
        ]
    )
    alignments, insights, _ = await align(_calls(), growth, CFG.alignment, STANCE, tone, {})
    (a,) = alignments
    assert a.group == "management_tone"
    assert a.verdict == "divergent"
    assert insights[0].premises[0].text.startswith("management tone for XYZ is positive")


async def test_a_tone_whose_quote_is_not_in_the_text_is_refused() -> None:
    growth = await _growth("100000000000", "80000000000")
    tone = _Tone(
        [
            StanceProposal(evidence_id="T1", stance="positive", quote="invented words"),
            StanceProposal(evidence_id="T2", stance="positive", quote=GOOD),
        ]
    )
    alignments, _, notes = await align(_calls(), growth, CFG.alignment, STANCE, tone, {})
    assert alignments == [] or alignments[0].n_items == 1
    assert any("refused" in n for n in notes)


async def test_without_a_classifier_management_tone_is_skipped_and_said_so() -> None:
    growth = await _growth("100000000000", "80000000000")
    alignments, _, notes = await align(_calls(), growth, CFG.alignment, STANCE, None, {})
    assert alignments == []
    assert any("management tone was not scored for XYZ" in n for n in notes)


# ===================================================================================== config
def test_the_sentiment_band_equals_the_stance_neutral_band_of_conflict_detection() -> None:
    """One meaning of neutral: P28 stance conflicts and P30 alignment must agree."""
    raw = yaml.safe_load((ROOT / "config" / "conflict.yaml").read_text(encoding="utf-8"))
    assert CFG.alignment.sentiment_band == raw["stance"]["neutral_band"]


@pytest.mark.parametrize("field", ["sentiment_band", "fact_band"])
def test_the_bands_are_positive_fractions(field: str) -> None:
    assert 0 <= getattr(CFG.alignment, field) < 1
