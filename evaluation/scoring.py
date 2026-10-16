"""Per-challenge scoring: the 700-point matrix and the Research Quality Board's weights (P38).

A metric's value becomes 0-1 **attainment** by the rule in its specification
(:func:`attainment_of`); the attainments of the metrics feeding a matrix dimension are averaged
(weights in ``scoring.yaml``) and multiplied by that dimension's points for the challenge. The
same attainments, pooled by board member, give the weighted research-quality score (40 / 35 / 25).

**No silent zero.** A metric with no value (pending, not available, not computable) is left out of
the average and named in the dimension's ``missing``; a dimension, a total or a quality score
computed without it is marked provisional and is never presented as final. A dimension with no
value at all has no score, not zero points.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from ara.models.base import AraModel
from ara.models.enums import MetricID
from ara.models.runtime import MetricResult
from evaluation.scoring_config import DIMENSIONS, ScoringConfig
from evaluation.specs import MetricSpec, MetricSpecs

__all__ = [
    "ChallengeScore",
    "DimensionScore",
    "attainment_of",
    "score_challenge",
]

_NO_RESULT = "no result was supplied for this metric"


class DimensionScore(AraModel):
    """One matrix dimension for one challenge."""

    dimension: str
    max_points: int
    attainment: float | None
    points: float | None
    provisional: bool
    used: tuple[MetricID, ...]
    missing: dict[MetricID, str]


class ChallengeScore(AraModel):
    """One challenge's score: matrix points and board-weighted quality."""

    challenge: int
    title: str
    max_points: int
    points: float | None
    complete: bool
    dimensions: tuple[DimensionScore, ...]
    panels: dict[str, float | None]
    quality: float | None
    quality_provisional: bool

    def dimension(self, name: str) -> DimensionScore:
        """Return the score of dimension ``name``."""
        return next(d for d in self.dimensions if d.dimension == name)


def attainment_of(spec: MetricSpec, value: float) -> float:
    """Return the 0-1 credit ``value`` earns under the spec's attainment rule (TD-201)."""
    rule = spec.attainment
    if rule.kind == "at_least":
        return min(1.0, max(0.0, value / rule.target))
    if rule.kind == "at_most_zero":
        return min(1.0, max(0.0, 1.0 - value / rule.limit))
    if rule.kind == "at_most":
        if value <= rule.target:
            return 1.0
        return max(0.0, rule.target / value)
    return min(1.0, max(0.0, (value - rule.minimum) / (rule.maximum - rule.minimum)))


def _mean(
    config: ScoringConfig,
    specs: MetricSpecs,
    metrics: Iterable[MetricID],
    results: Mapping[MetricID, MetricResult],
) -> tuple[float | None, tuple[MetricID, ...], dict[MetricID, str]]:
    """Return (weighted mean attainment, metrics used, metrics missing with reasons)."""
    total = weight = 0.0
    used: list[MetricID] = []
    missing: dict[MetricID, str] = {}
    for metric in metrics:
        result = results.get(metric)
        if result is None or result.value is None:
            missing[metric] = (result.reason_if_none if result else None) or _NO_RESULT
            continue
        w = config.weight_of(metric)
        total += w * attainment_of(specs.get(metric), result.value)
        weight += w
        used.append(metric)
    return (total / weight if weight else None), tuple(used), missing


def score_challenge(
    config: ScoringConfig,
    specs: MetricSpecs,
    challenge: int,
    results: Mapping[MetricID, MetricResult],
) -> ChallengeScore:
    """Score one challenge from its metric results.

    Raises:
        KeyError: ``challenge`` is not in the matrix.
    """
    offered = config.matrix[challenge]
    dimensions: list[DimensionScore] = []
    for name in DIMENSIONS:
        mean, used, missing = _mean(config, specs, config.metrics_of(name), results)
        points = None if mean is None else round(offered.points(name) * mean, 4)
        dimensions.append(
            DimensionScore(
                dimension=name,
                max_points=offered.points(name),
                attainment=None if mean is None else round(mean, 6),
                points=points,
                provisional=bool(missing),
                used=used,
                missing=missing,
            )
        )
    scored = [d.points for d in dimensions if d.points is not None]
    panels: dict[str, float | None] = {}
    for name, panel in config.rqb.items():
        metrics = [m for d in panel.dimensions for m in config.metrics_of(d)]
        mean, _, _ = _mean(config, specs, metrics, results)
        panels[name] = None if mean is None else round(mean, 6)
    present = {n: v for n, v in panels.items() if v is not None}
    weight = sum(config.rqb[n].weight for n in present)
    quality = (
        round(sum(config.rqb[n].weight * v for n, v in present.items()) / weight, 6)
        if weight
        else None
    )
    incomplete = any(d.provisional or d.points is None for d in dimensions)
    return ChallengeScore(
        challenge=challenge,
        title=offered.title,
        max_points=offered.total,
        points=round(sum(scored), 4) if scored else None,
        complete=not incomplete,
        dimensions=tuple(dimensions),
        panels=panels,
        quality=quality,
        quality_provisional=incomplete,
    )
