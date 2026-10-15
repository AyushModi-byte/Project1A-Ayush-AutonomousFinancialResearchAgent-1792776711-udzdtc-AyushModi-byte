"""Sentiment-fact alignment: do coverage tone and reported figures agree? (P30, PRD §40).

For each entity, two directions are compared:

* **sentiment** - the mean score of the scored coverage (news sentiment evidence), or the net tone
  of management commentary classified from the text (verified quotes only, ``classify_stances``).
  The mean is over *sentiment scores*, which are opinions; nothing here averages financial figures.
  A mean within ``sentiment_band`` of zero is neutral, and fewer than ``min_items`` items is
  inconclusive, not a direction;
* **fact** - the sign of the entity's latest year-over-year growth in the first available trend
  metric, taken from a calculation-engine record. A growth within ``fact_band`` of zero is flat.

Opposite non-neutral directions are a **divergence**: an INTERPRETATION insight naming both sides'
evidence and calculation as premises. Agreement is recorded as an alignment, and a neutral or
inconclusive side makes no claim in either direction. A divergence is an observation that two
sources point different ways, never a verdict on which is right and never a prediction.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Literal

from ara.models.base import AraModel
from ara.models.enums import EvidenceKind, InsightKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Insight, InsightPremise
from synthesis.conflict_config import StanceConfig
from synthesis.conflict_stance import StanceClassifier, classify_stances
from synthesis.derived import GrowthFact
from synthesis.insight_support import cite, make_insight
from synthesis.synth_config import AlignmentConfig

__all__ = ["Alignment", "Direction", "SentimentGroup", "align"]

Direction = Literal["positive", "negative", "neutral", "inconclusive"]
Verdict = Literal["aligned", "divergent", "inconclusive"]


class SentimentGroup(AraModel):
    """The tone of one source group about one entity."""

    entity_id: str
    group: Literal["news_sentiment", "management_tone"]
    n: int
    mean: float | None
    direction: Direction
    evidence_ids: tuple[str, ...]


class Alignment(AraModel):
    """The comparison of one sentiment group with the entity's factual trend."""

    entity_id: str
    group: str
    sentiment_direction: Direction
    sentiment_mean: float | None
    n_items: int
    fact_direction: Direction
    fact_metric: str | None
    growth: Decimal | None
    verdict: Verdict
    evidence_ids: tuple[str, ...]
    calc_ids: tuple[str, ...]
    note: str


def _direction(value: float, band: float) -> Direction:
    if abs(value) <= band:
        return "neutral"
    return "positive" if value > 0 else "negative"


def _news_groups(evidence: Sequence[Evidence], cfg: AlignmentConfig) -> list[SentimentGroup]:
    scores: dict[str, list[tuple[str, float]]] = defaultdict(list)
    for item in evidence:
        if item.kind is EvidenceKind.SENTIMENT and item.entity_id and item.quantity is not None:
            scores[item.entity_id].append((item.evidence_id, float(item.quantity.value)))
    out: list[SentimentGroup] = []
    for entity in sorted(scores):
        rows = sorted(scores[entity])
        mean = sum(v for _, v in rows) / len(rows)
        direction: Direction = (
            _direction(mean, cfg.sentiment_band) if len(rows) >= cfg.min_items else "inconclusive"
        )
        out.append(
            SentimentGroup(
                entity_id=entity,
                group="news_sentiment",
                n=len(rows),
                mean=round(mean, 4),
                direction=direction,
                evidence_ids=tuple(i for i, _ in rows),
            )
        )
    return out


async def _tone_groups(
    evidence: Sequence[Evidence],
    cfg: AlignmentConfig,
    stance_cfg: StanceConfig,
    classifier: StanceClassifier | None,
    notes: list[str],
) -> list[SentimentGroup]:
    texts: dict[str, list[Evidence]] = defaultdict(list)
    for item in evidence:
        if (
            item.kind is EvidenceKind.TEXTUAL
            and item.entity_id
            and item.text
            and item.source.doc_type.value in cfg.tone_doc_types
        ):
            texts[item.entity_id].append(item)
    if not texts:
        return []
    if classifier is None:
        notes.append(
            f"management tone was not scored for {', '.join(sorted(texts))}: "
            "no stance classifier is configured"
        )
        return []
    out: list[SentimentGroup] = []
    for entity in sorted(texts):
        stances = await classify_stances(
            classifier, entity, "overall", texts[entity], stance_cfg, notes
        )
        if not stances:
            continue
        net = (
            sum(s == "positive" for _, s in stances) - sum(s == "negative" for _, s in stances)
        ) / len(stances)
        direction: Direction = (
            _direction(net, cfg.sentiment_band) if len(stances) >= cfg.min_items else "inconclusive"
        )
        out.append(
            SentimentGroup(
                entity_id=entity,
                group="management_tone",
                n=len(stances),
                mean=round(net, 4),
                direction=direction,
                evidence_ids=tuple(sorted(e.evidence_id for e, _ in stances)),
            )
        )
    return out


def _fact_trend(
    entity: str, growth: Sequence[GrowthFact], cfg: AlignmentConfig
) -> GrowthFact | None:
    """Return the latest growth fact of the entity first-preferred trend metric."""
    mine = [g for g in growth if g.entity_id == entity]
    for metric in cfg.trend_metrics:
        rows = sorted((g for g in mine if g.metric == metric), key=lambda g: g.period.end)
        if rows:
            return rows[-1]
    return None


def _verdict(sentiment: Direction, fact: Direction) -> Verdict:
    if "inconclusive" in (sentiment, fact):
        return "inconclusive"
    polar = {"positive", "negative"}
    if sentiment in polar and fact in polar:
        return "aligned" if sentiment == fact else "divergent"
    return "aligned" if sentiment == fact else "inconclusive"


def _statement(group: SentimentGroup, trend: GrowthFact, fact: Direction) -> str:
    """Two sentences, each followed by the handles of what it rests on."""
    label = "news sentiment" if group.group == "news_sentiment" else "management tone"
    pct = float(trend.growth) * 100
    verb = "rose" if trend.growth > 0 else "fell"
    tags = cite(*group.evidence_ids[:3], trend.calc_id)
    return (
        f"{trend.entity_id}: {label} is {group.direction} (mean score {group.mean:+.2f} over "
        f"{group.n} items), while {trend.metric} {verb} {abs(pct):.1f}% in "
        f"{trend.period.fiscal_label} against {trend.prior.fiscal_label} ({fact}). {tags} "
        "The two sources point in opposite directions; this is an interpretation of two signals, "
        f"not a finding about which is right. {tags}"
    )


async def align(
    evidence: Sequence[Evidence],
    growth: Sequence[GrowthFact],
    cfg: AlignmentConfig,
    stance_cfg: StanceConfig,
    classifier: StanceClassifier | None,
    confidence: Mapping[str, float],
) -> tuple[list[Alignment], list[Insight], list[str]]:
    """Return the alignments, the divergence insights, and notes about what was not compared."""
    notes: list[str] = []
    groups = _news_groups(evidence, cfg) + await _tone_groups(
        evidence, cfg, stance_cfg, classifier, notes
    )
    alignments: list[Alignment] = []
    insights: list[Insight] = []
    for group in groups:
        trend = _fact_trend(group.entity_id, growth, cfg)
        if trend is None:
            notes.append(
                f"{group.entity_id}: {group.group} was scored but no factual trend is available "
                "to compare it with"
            )
            continue
        fact: Direction = _direction(float(trend.growth), cfg.fact_band)
        verdict = _verdict(group.direction, fact)
        alignments.append(
            Alignment(
                entity_id=group.entity_id,
                group=group.group,
                sentiment_direction=group.direction,
                sentiment_mean=group.mean,
                n_items=group.n,
                fact_direction=fact,
                fact_metric=trend.metric,
                growth=trend.growth,
                verdict=verdict,
                evidence_ids=(*group.evidence_ids, *trend.evidence_ids),
                calc_ids=(trend.calc_id,),
                note=f"{trend.metric} {trend.period.fiscal_label} vs {trend.prior.fiscal_label}",
            )
        )
        if verdict != "divergent":
            continue
        opposing = tuple(
            e.evidence_id for e in evidence
            if e.evidence_id in group.evidence_ids and e.quantity is not None
            and (float(e.quantity.value) > 0) != (group.direction == "positive")
        )  # fmt: skip
        insights.append(
            make_insight(
                rule="sentiment_fact_divergence",
                kind=InsightKind.SENTIMENT_FACT_DIVERGENCE,
                statement=_statement(group, trend, fact),
                premises=(
                    InsightPremise(
                        text=f"{group.group.replace('_', ' ')} for {group.entity_id} is "
                        f"{group.direction} (mean {group.mean:+.2f}, {group.n} items)",
                        evidence_ids=group.evidence_ids,
                    ),
                    InsightPremise(
                        text=f"{trend.metric} growth {trend.period.fiscal_label} vs "
                        f"{trend.prior.fiscal_label} is {float(trend.growth) * 100:+.1f}%",
                        evidence_ids=trend.evidence_ids,
                        calc_ids=(trend.calc_id,),
                    ),
                ),
                entity_ids=(group.entity_id,),
                confidence=confidence,
                counter_evidence_ids=opposing,
            )
        )
    return alignments, insights, notes
