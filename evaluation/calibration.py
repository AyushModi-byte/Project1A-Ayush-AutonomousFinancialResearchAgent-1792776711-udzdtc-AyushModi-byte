"""Calibration of the judge against human labels (P40; the gold reports arrive in P41).

A case is a text with the score (or count) a person gave it under the same rubric. :func:`calibrate`
runs the judge on every case and reports, per metric, how closely it agrees: the share of exact
matches, the share within one point, the mean absolute error, the mean signed error (the judge's
bias: positive means more generous than the person) and the rank correlation. The result carries
its own limit: with few cases the numbers show a direction, not a measurement.
"""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Final

import yaml
from pydantic import Field, ValidationError

from ara.errors import ConfigError
from ara.models.base import AraModel
from ara.models.enums import MetricID
from evaluation.judge import Judge
from evaluation.rubric import Rubric

__all__ = [
    "CalibrationCase",
    "CalibrationReport",
    "MetricAgreement",
    "calibrate",
    "load_cases",
    "rank_correlation",
]

MIN_RELIABLE_CASES: Final[int] = 20
"""Fewer cases than this and the agreement figures are labelled indicative."""


class CalibrationCase(AraModel):
    """A text and the value a person gave it."""

    case_id: str = Field(min_length=1)
    metric: MetricID
    review: bool = False
    text: str = Field(min_length=20)
    human: float = Field(ge=0)
    source: str = Field(min_length=3)
    """Where the label comes from (who labelled it, or that it is a fixture)."""


class MetricAgreement(AraModel):
    """How the judge agreed with the labels for one rubric."""

    metric: MetricID
    rubric: str
    cases: int
    scored: int
    """Cases the judge produced a value for."""
    exact: float | None
    within_one: float | None
    mean_abs_error: float | None
    bias: float | None
    rank_correlation: float | None
    indicative_only: bool


class CalibrationReport(AraModel):
    """Agreement per rubric with the limits stated."""

    agreements: tuple[MetricAgreement, ...]
    notes: tuple[str, ...]


def load_cases(path: Path) -> tuple[CalibrationCase, ...]:
    """Load labelled cases from a YAML file (a list under ``cases``).

    Raises:
        ara.errors.ConfigError: The file is unreadable or a case is invalid.
    """
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return tuple(CalibrationCase.model_validate(c) for c in raw["cases"])
    except (OSError, yaml.YAMLError, KeyError, TypeError, ValidationError) as exc:
        raise ConfigError(
            f"cannot load calibration cases from {path.name}: {str(exc)[:300]}"
        ) from exc


def _ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def rank_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rank correlation, or ``None`` when undefined (under 3 pairs or no variance)."""
    if len(xs) != len(ys) or len(xs) < 3:
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    if len(set(rx)) < 2 or len(set(ry)) < 2:
        return None
    return statistics.correlation(rx, ry)


def _agreement(rubric: Rubric, pairs: list[tuple[float, float]], cases: int) -> MetricAgreement:
    if not pairs:
        return MetricAgreement(
            metric=rubric.metric,
            rubric=rubric.key,
            cases=cases,
            scored=0,
            exact=None,
            within_one=None,
            mean_abs_error=None,
            bias=None,
            rank_correlation=None,
            indicative_only=True,
        )
    judge_values = [j for j, _ in pairs]
    human = [h for _, h in pairs]
    errors = [j - h for j, h in pairs]
    return MetricAgreement(
        metric=rubric.metric,
        rubric=rubric.key,
        cases=cases,
        scored=len(pairs),
        exact=sum(e == 0 for e in errors) / len(pairs),
        within_one=sum(abs(e) <= 1 for e in errors) / len(pairs),
        mean_abs_error=statistics.fmean(abs(e) for e in errors),
        bias=statistics.fmean(errors),
        rank_correlation=rank_correlation(judge_values, human),
        indicative_only=len(pairs) < MIN_RELIABLE_CASES,
    )


def calibrate(judge: Judge, cases: tuple[CalibrationCase, ...]) -> CalibrationReport:
    """Run the judge on every case and compare it with the labels."""
    grouped: dict[tuple[MetricID, bool], list[CalibrationCase]] = {}
    for case in cases:
        grouped.setdefault((case.metric, case.review), []).append(case)
    agreements: list[MetricAgreement] = []
    for (metric, review), group in grouped.items():
        rubric = judge.rubrics.get(metric, review=review)
        pairs = [
            (verdict.value, case.human)
            for case in group
            if (verdict := judge.judge(rubric, case.text)).value is not None
        ]
        agreements.append(_agreement(rubric, pairs, len(group)))
    notes = [
        "Bias is judge minus person: positive means the judge is more generous.",
        "A judge model is a model's opinion; it shares blind spots with other models, favours "
        "fluent and longer text, and may favour output like its own (self-preference, R8). "
        "Agreement with a few labels does not remove these risks.",
    ]
    if any(a.indicative_only for a in agreements):
        notes.append(
            f"Rubrics with fewer than {MIN_RELIABLE_CASES} scored cases are indicative only."
        )
    return CalibrationReport(agreements=tuple(agreements), notes=tuple(notes))
