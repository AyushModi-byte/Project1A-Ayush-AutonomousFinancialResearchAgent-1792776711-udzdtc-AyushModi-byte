"""The achievement badges (P38; source B3.2 p.34).

Each rule is the source's sentence made measurable (the choice is recorded in ``scoring.yaml``
``basis``). A badge is **awarded**, **not awarded**, or **not evaluable**: when the data a rule
needs is missing, partial or provisional the answer is "not evaluable" with the reason, never an
award and never a silent no. A failure that is already certain (a hallucination in one challenge)
is decisive even when other challenges are missing.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from ara.models.base import AraModel
from ara.models.enums import MetricID
from ara.models.runtime import MetricResult
from evaluation.scoring import ChallengeScore
from evaluation.scoring_config import ScoringConfig
from evaluation.specs import MetricSpecs

__all__ = ["BadgeOutcome", "BadgeStatus", "ChallengeData", "evaluate_badges"]

_EPS = 1e-9


class BadgeStatus(StrEnum):
    """What can be said about a badge."""

    AWARDED = "awarded"
    NOT_AWARDED = "not_awarded"
    NOT_EVALUABLE = "not_evaluable"


@dataclass(frozen=True, slots=True)
class ChallengeData:
    """What the badge rules read about one challenge."""

    results: Mapping[MetricID, MetricResult]
    score: ChallengeScore
    tools_succeeded: Collection[str] = field(default_factory=frozenset)


class BadgeOutcome(AraModel):
    """One badge's outcome and the reason for it."""

    badge: str
    title: str
    status: BadgeStatus
    reason: str


def _value(data: ChallengeData | None, metric: MetricID) -> float | None:
    if data is None:
        return None
    result = data.results.get(metric)
    return None if result is None else result.value


def _zero_hallucination(
    config: ScoringConfig, challenges: Mapping[int, ChallengeData]
) -> tuple[BadgeStatus, str]:
    rule = config.badges.zero_hallucination
    over: list[str] = []
    unknown: list[int] = []
    for number in rule.challenges:
        value = _value(challenges.get(number), rule.metric)
        if value is None:
            unknown.append(number)
        elif value > rule.maximum:
            over.append(f"challenge {number} ({value:g})")
    if over:
        return (
            BadgeStatus.NOT_AWARDED,
            f"{rule.metric.value} above {rule.maximum:g} in " + ", ".join(over),
        )
    if unknown:
        return (
            BadgeStatus.NOT_EVALUABLE,
            f"{rule.metric.value} is not known for challenge(s) {', '.join(map(str, unknown))}",
        )
    return (
        BadgeStatus.AWARDED,
        f"{rule.metric.value} was {rule.maximum:g} or less in every challenge",
    )


def _memory_master(
    config: ScoringConfig, specs: MetricSpecs, challenges: Mapping[int, ChallengeData]
) -> tuple[BadgeStatus, str]:
    rule = config.badges.memory_master
    data = challenges.get(rule.challenge)
    unmet: list[str] = []
    unknown: list[str] = []
    for metric in rule.metrics:
        value = _value(data, metric)
        if value is None:
            unknown.append(metric.value)
        elif not specs.get(metric).target.met(value):
            unmet.append(f"{metric.value}={value:g}")
    if unmet:
        return (
            BadgeStatus.NOT_AWARDED,
            f"challenge {rule.challenge}: target not met for " + ", ".join(unmet),
        )
    if unknown:
        return (
            BadgeStatus.NOT_EVALUABLE,
            f"challenge {rule.challenge}: {', '.join(unknown)} not known",
        )
    names = ", ".join(m.value for m in rule.metrics)
    return BadgeStatus.AWARDED, f"challenge {rule.challenge}: targets met for {names}"


def _resilience(
    config: ScoringConfig, challenges: Mapping[int, ChallengeData]
) -> tuple[BadgeStatus, str]:
    rule = config.badges.resilience
    now, base = challenges.get(rule.challenge), challenges.get(rule.baseline_challenge)
    if now is None or base is None:
        gone = [n for n, d in ((rule.challenge, now), (rule.baseline_challenge, base)) if d is None]
        return BadgeStatus.NOT_EVALUABLE, f"no score for challenge(s) {', '.join(map(str, gone))}"
    quality_now, quality_base = now.score.quality, base.score.quality
    if quality_now is None or quality_base is None:
        return BadgeStatus.NOT_EVALUABLE, "a research-quality score could not be computed"
    provisional = now.score.quality_provisional or base.score.quality_provisional
    if provisional and not config.allow_provisional_quality:
        return (
            BadgeStatus.NOT_EVALUABLE,
            "quality is provisional (metrics are missing) and provisional quality is not used to "
            "award a badge",
        )
    if quality_base <= 0:
        return BadgeStatus.NOT_EVALUABLE, f"challenge {rule.baseline_challenge} quality is zero"
    needed = rule.ratio * quality_base
    text = (
        f"challenge {rule.challenge} quality {quality_now:.3f} against {rule.ratio:.0%} of "
        f"challenge {rule.baseline_challenge} quality ({needed:.3f})"
    )
    return (BadgeStatus.AWARDED if quality_now > needed else BadgeStatus.NOT_AWARDED), text


def _insight_generator(
    config: ScoringConfig, challenges: Mapping[int, ChallengeData]
) -> tuple[BadgeStatus, str]:
    name = config.badges.insight_generator.dimension
    open_: list[int] = []
    for number in sorted(config.matrix):
        data = challenges.get(number)
        dim = data.score.dimension(name) if data else None
        if dim is None or dim.points is None or dim.provisional:
            open_.append(number)
        elif dim.points >= dim.max_points - _EPS:
            return (
                BadgeStatus.AWARDED,
                f"challenge {number} earned full {name} marks ({dim.max_points})",
            )
    if open_:
        return (
            BadgeStatus.NOT_EVALUABLE,
            f"no complete full-marks {name} score yet; challenge(s) {', '.join(map(str, open_))} "
            "are missing or provisional",
        )
    return BadgeStatus.NOT_AWARDED, f"no challenge earned full {name} marks"


def _full_stack(
    config: ScoringConfig, challenges: Mapping[int, ChallengeData]
) -> tuple[BadgeStatus, str]:
    rule = config.badges.full_stack
    used: set[str] = set()
    absent = [n for n in rule.challenges if n not in challenges]
    for number in rule.challenges:
        if number in challenges:
            used |= set(challenges[number].tools_succeeded)
    unused = [t for t in config.tools if t not in used]
    if not unused:
        return (
            BadgeStatus.AWARDED,
            f"all {len(config.tools)} tools returned data in at least one challenge",
        )
    if absent:
        return (
            BadgeStatus.NOT_EVALUABLE,
            f"challenge(s) {', '.join(map(str, absent))} not run; "
            f"unused so far: {', '.join(unused)}",
        )
    return BadgeStatus.NOT_AWARDED, "never returned data: " + ", ".join(unused)


def evaluate_badges(
    config: ScoringConfig, specs: MetricSpecs, challenges: Mapping[int, ChallengeData]
) -> tuple[BadgeOutcome, ...]:
    """Evaluate the five badges over the challenges run so far."""
    rules = {
        "zero_hallucination": _zero_hallucination(config, challenges),
        "memory_master": _memory_master(config, specs, challenges),
        "resilience": _resilience(config, challenges),
        "insight_generator": _insight_generator(config, challenges),
        "full_stack": _full_stack(config, challenges),
    }
    return tuple(
        BadgeOutcome(
            badge=key,
            title=getattr(config.badges, key).title,
            status=status,
            reason=reason,
        )
        for key, (status, reason) in rules.items()
    )
