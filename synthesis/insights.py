"""Insight rules: non-obvious implications across sources, each an INTERPRETATION (P30, PRD §40).

Every rule is deterministic and checkable. It fires on facts in the evidence, quotes the words it
relied on verbatim, lists its premises (each resolvable to evidence or a calculation) and is
labelled INTERPRETATION. None predicts anything or recommends anything; each says what two sources
report side by side and that the records do not say whether one explains the other.

* ``growth_vs_risk_text`` - a company whose growth rate is positive while a source (a filing's risk
  disclosure, news, a web page) names a risk topic such as customer loss or supply constraints;
* ``guidance_vs_risk`` - management commentary using forward-looking language on a topic that the
  same company's filing also lists as a risk;
* ``trend_inflection`` - a year-over-year growth rate that changed sign, or moved by more than the
  configured number of points, between consecutive years (calculation records only).

The sentiment-fact divergence rule lives in :mod:`synthesis.sentiment_fact`. The topics and the
guidance phrases are word lists in ``config/synthesis.yaml`` (TD-168): a list is a recall limit, so
the absence of an insight is never evidence that there is nothing to see.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise

from ara.models.enums import EvidenceKind, InsightKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Insight, InsightPremise
from synthesis.derived import GrowthFact
from synthesis.insight_support import cite, make_insight
from synthesis.synth_config import InsightConfig

__all__ = ["Hit", "find_hits", "generate", "latest_growth"]

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True, slots=True)
class Hit:
    """A topic phrase found in a text record, with the sentence it appeared in."""

    evidence: Evidence
    topic: str
    phrase: str
    quote: str


def _sentence_around(text: str, start: int, limit: int) -> str:
    """Return the sentence containing ``start``, clipped to ``limit`` characters."""
    begin = 0
    for match in _SENTENCE_END.finditer(text):
        if match.end() > start:
            break
        begin = match.end()
    end_match = _SENTENCE_END.search(text, start)
    end = end_match.start() if end_match else len(text)
    sentence = " ".join(text[begin:end].split())
    if len(sentence) <= limit:
        return sentence
    cut = max(len(" ".join(text[begin:start].split())) - limit // 2, 0)
    return sentence[cut : cut + limit].strip()


def find_hits(
    evidence: Sequence[Evidence], cfg: InsightConfig, doc_types: Sequence[str]
) -> list[Hit]:
    """Return every topic phrase found in the text of records of ``doc_types`` (first per topic)."""
    hits: list[Hit] = []
    for item in sorted(evidence, key=lambda e: e.evidence_id):
        if (
            item.kind is not EvidenceKind.TEXTUAL
            or not item.text
            or not item.entity_id
            or item.source.doc_type.value not in doc_types
        ):
            continue
        lowered = item.text.lower()
        for topic, phrases in cfg.topics.items():
            for phrase in phrases:
                at = lowered.find(phrase.lower())
                if at >= 0:
                    quote = _sentence_around(item.text, at, cfg.quote_max_chars)
                    if quote:
                        hits.append(Hit(item, topic, phrase, quote))
                    break
    return hits


def latest_growth(growth: Sequence[GrowthFact], entity: str) -> GrowthFact | None:
    """Return the entity latest growth fact, preferring Revenue when periods tie."""
    mine = [g for g in growth if g.entity_id == entity]
    return max(mine, key=lambda g: (g.period.end, g.metric == "Revenue"), default=None)


def _growth_premise(g: GrowthFact) -> InsightPremise:
    return InsightPremise(
        text=f"{g.metric} growth {g.period.fiscal_label} vs {g.prior.fiscal_label} is "
        f"{float(g.growth) * 100:+.1f}%",
        evidence_ids=g.evidence_ids,
        calc_ids=(g.calc_id,),
    )


def _label(item: Evidence) -> str:
    return item.source.doc_type.value.replace("_", " ")


def _growth_vs_risk(
    growth: Sequence[GrowthFact],
    hits: Sequence[Hit],
    cfg: InsightConfig,
    confidence: Mapping[str, float],
) -> list[Insight]:
    out: list[Insight] = []
    per_entity: dict[str, int] = defaultdict(int)
    seen: set[tuple[str, str]] = set()
    for hit in hits:
        entity = hit.evidence.entity_id or ""
        trend = latest_growth(growth, entity)
        if trend is None or trend.growth <= 0 or per_entity[entity] >= cfg.max_per_entity:
            continue
        if (entity, hit.topic) in seen:
            continue  # one insight per entity and topic: the first record that names it
        seen.add((entity, hit.topic))
        per_entity[entity] += 1
        ev = hit.evidence.evidence_id
        tags = cite(trend.calc_id, *trend.evidence_ids[:2], ev)
        statement = (
            f"{entity}: {trend.metric} rose {float(trend.growth) * 100:.1f}% in "
            f"{trend.period.fiscal_label} against {trend.prior.fiscal_label}, yet a "
            f'{_label(hit.evidence)} source raises {hit.topic} as a risk: "{hit.quote}" {tags} '
            "Both are reported; the records do not say whether the risk explains or offsets the "
            f"growth, so this is an interpretation. {tags}"
        )
        out.append(
            make_insight(
                rule="growth_vs_risk_text",
                kind=InsightKind.CROSS_SOURCE_SYNTHESIS,
                statement=statement,
                premises=(
                    _growth_premise(trend),
                    InsightPremise(
                        text=f"a {_label(hit.evidence)} record names {hit.topic} "
                        f'("{hit.phrase}") as a risk',
                        evidence_ids=(ev,),
                    ),
                ),
                entity_ids=(entity,),
                confidence=confidence,
            )
        )
    return out


def _guidance_vs_risk(
    evidence: Sequence[Evidence],
    cfg: InsightConfig,
    confidence: Mapping[str, float],
) -> list[Insight]:
    management = find_hits(evidence, cfg, cfg.management_doc_types)
    filings = find_hits(evidence, cfg, ("10-K", "10-Q"))
    out: list[Insight] = []
    seen: set[tuple[str, str]] = set()
    for m in management:
        entity = m.evidence.entity_id or ""
        if not any(t in (m.evidence.text or "").lower() for t in cfg.guidance_terms):
            continue
        for f in filings:
            key = (entity, m.topic)
            if f.evidence.entity_id != entity or f.topic != m.topic or key in seen:
                continue
            seen.add(key)
            ids = (m.evidence.evidence_id, f.evidence.evidence_id)
            tags = cite(*ids)
            statement = (
                f"{entity}: management commentary uses forward-looking language and addresses "
                f'{m.topic}: "{m.quote}" {cite(ids[0])} The company\'s filing also lists '
                f'{f.topic} among its risks: "{f.quote}" {cite(ids[1])} Guidance and risk '
                "disclosure coexist on the same topic; the records do not connect them, so this "
                f"is an interpretation. {tags}"
            )
            out.append(
                make_insight(
                    rule="guidance_vs_risk",
                    kind=InsightKind.CROSS_SOURCE_SYNTHESIS,
                    statement=statement,
                    premises=(
                        InsightPremise(
                            text=f"management commentary is forward-looking and mentions "
                            f'{m.topic} ("{m.phrase}")',
                            evidence_ids=(ids[0],),
                        ),
                        InsightPremise(
                            text=f'the filing names {f.topic} ("{f.phrase}") as a risk',
                            evidence_ids=(ids[1],),
                        ),
                    ),
                    entity_ids=(entity,),
                    confidence=confidence,
                )
            )
    return out


def _inflections(
    growth: Sequence[GrowthFact], cfg: InsightConfig, confidence: Mapping[str, float]
) -> list[Insight]:
    series: dict[tuple[str, str], list[GrowthFact]] = defaultdict(list)
    for g in growth:
        series[(g.entity_id, g.metric)].append(g)
    out: list[Insight] = []
    for (entity, metric), rows in sorted(series.items()):
        rows.sort(key=lambda g: g.period.end)
        for earlier, later in pairwise(rows):
            if later.prior.end != earlier.period.end:
                continue  # not consecutive years
            change = float(later.growth - earlier.growth)
            flipped = (earlier.growth > 0) != (later.growth > 0)
            if not flipped and abs(change) < cfg.inflection_points:
                continue
            word = "accelerated" if change > 0 else "slowed"
            tags = cite(earlier.calc_id, later.calc_id)
            out.append(
                make_insight(
                    rule="trend_inflection",
                    kind=InsightKind.TREND_INFLECTION,
                    statement=(
                        f"{entity}: {metric} growth {word} from "
                        f"{float(earlier.growth) * 100:+.1f}% ({earlier.period.fiscal_label}) to "
                        f"{float(later.growth) * 100:+.1f}% ({later.period.fiscal_label})"
                        f"{', changing direction' if flipped else ''}. {tags} "
                        f"Comparing the two rates is an interpretation of two calculations, not a "
                        f"forecast, and states no figure the calculation engine did not compute. "
                        f"{tags}"
                    ),
                    premises=(_growth_premise(earlier), _growth_premise(later)),
                    entity_ids=(entity,),
                    confidence=confidence,
                )
            )
    return out


def generate(
    evidence: Sequence[Evidence],
    growth: Sequence[GrowthFact],
    cfg: InsightConfig,
    confidence: Mapping[str, float],
) -> list[Insight]:
    """Return the insights the rules find, in a stable order, up to ``max_insights``."""
    risk_hits = find_hits(evidence, cfg, cfg.risk_doc_types)
    found = (
        _growth_vs_risk(growth, risk_hits, cfg, confidence)
        + _guidance_vs_risk(evidence, cfg, confidence)
        + _inflections(growth, cfg, confidence)
    )
    unique = {i.insight_id: i for i in found}
    return sorted(unique.values(), key=lambda i: i.insight_id)[: cfg.max_insights]
