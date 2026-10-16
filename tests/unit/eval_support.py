"""Builders for the P38 evaluation tests: metric results and challenge scores with known answers."""

from __future__ import annotations

from collections.abc import Mapping

from ara.models.enums import MetricID
from ara.models.runtime import MetricResult
from evaluation.badges import ChallengeData
from evaluation.scoring import ChallengeScore, score_challenge
from evaluation.scoring_config import ScoringConfig, load_scoring_config
from evaluation.specs import MetricSpecs, load_specs

CONFIG: ScoringConfig = load_scoring_config()
SPECS: MetricSpecs = load_specs()

#: A value that earns full credit under each metric's attainment rule.
FULL: dict[str, float | None] = {
    "FA-1": 0.99,
    "FA-2": 1.0,
    "FA-3": 1.0,
    "FA-4": 1.0,
    "FA-5": 0,
    "CO-1": 1.0,
    "CO-2": 4,
    "CO-3": 3,
    "CO-4": 0.85,
    "AD-1": 3,
    "AD-2": 5,
    "AD-3": 10,
    "AD-4": 2,
    "CS-1": 5,
    "CS-2": 0,
    "CS-3": 5,
    "CS-4": 1.0,
    "AB-1": 0.8,
    "AB-2": 0.95,
    "AB-3": 5,
    "AB-4": 0.4,
    "AB-5": 120,
}


def result(metric: MetricID, value: float | None, reason: str = "not measured") -> MetricResult:
    """A metric result for ``metric``; a judged metric names a judge so it validates."""
    spec = SPECS.get(metric)
    judged = spec.kind != "auto" and value is not None
    return MetricResult(
        metric_id=metric,
        value=value,
        reason_if_none=None if value is not None else reason,
        unit=spec.unit,
        method=spec.kind,
        judge_model="test-judge" if judged else None,
    )


def results(values: Mapping[str, float | None]) -> dict[MetricID, MetricResult]:
    """Results for the metrics named in ``values`` (a key absent from it is not supplied)."""
    return {MetricID(k): result(MetricID(k), v) for k, v in values.items()}


def full_results() -> dict[MetricID, MetricResult]:
    """Every metric at a value that earns full credit."""
    return results(FULL)


def score(challenge: int, values: Mapping[str, float | None] | None = None) -> ChallengeScore:
    """The score of ``challenge`` from ``values`` (all full when omitted)."""
    held = full_results() if values is None else results(values)
    return score_challenge(CONFIG, SPECS, challenge, held)


def data(
    challenge: int,
    values: Mapping[str, float | None] | None = None,
    tools: set[str] | None = None,
) -> ChallengeData:
    """Badge input for one challenge."""
    held = full_results() if values is None else results(values)
    return ChallengeData(held, score_challenge(CONFIG, SPECS, challenge, held), tools or set())
