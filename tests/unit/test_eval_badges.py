"""The five achievement badges on synthetic result sets (P38; source B3.2)."""

from __future__ import annotations

from collections.abc import Mapping

import pytest
import yaml

from ara.config import project_root
from evaluation.badges import BadgeStatus, ChallengeData, evaluate_badges
from tests.unit.eval_support import CONFIG, FULL, SPECS, data

ALL_TOOLS = set(CONFIG.tools)


def badge(challenges: Mapping[int, ChallengeData], name: str) -> tuple[BadgeStatus, str]:
    found = next(b for b in evaluate_badges(CONFIG, SPECS, challenges) if b.badge == name)
    return found.status, found.reason


def run_all(**override: float | None) -> dict[int, ChallengeData]:
    values = dict(FULL)
    values.update({k.replace("_", "-"): v for k, v in override.items()})
    return {n: data(n, values, ALL_TOOLS) for n in range(1, 9)}


def test_the_tool_list_is_the_manifests_twelve() -> None:
    manifest = yaml.safe_load((project_root() / "tools" / "manifest.yaml").read_text("utf-8"))
    assert set(CONFIG.tools) == set(manifest["tools"])
    assert len(CONFIG.tools) == 12


# ------------------------------------------------------------------ Zero Hallucination
def test_zero_hallucination_needs_zero_in_every_challenge() -> None:
    assert badge(run_all(), "zero_hallucination")[0] is BadgeStatus.AWARDED


def test_one_hallucination_anywhere_denies_it_even_with_other_challenges_missing() -> None:
    challenges = {n: data(n) for n in (1, 2)}
    challenges[3] = data(3, {**FULL, "FA-5": 1})
    status, reason = badge(challenges, "zero_hallucination")
    assert status is BadgeStatus.NOT_AWARDED
    assert "challenge 3" in reason


def test_zero_hallucination_is_not_evaluable_until_all_eight_are_known() -> None:
    status, reason = badge({n: data(n) for n in range(1, 8)}, "zero_hallucination")
    assert status is BadgeStatus.NOT_EVALUABLE
    assert "8" in reason


def test_an_unmeasured_hallucination_count_is_not_a_zero() -> None:
    challenges = run_all()
    challenges[5] = data(5, {**FULL, "FA-5": None})
    assert badge(challenges, "zero_hallucination")[0] is BadgeStatus.NOT_EVALUABLE


# ------------------------------------------------------------------ Memory Master
def test_memory_master_needs_both_the_retrieval_and_the_synthesis_target() -> None:
    assert badge({7: data(7)}, "memory_master")[0] is BadgeStatus.AWARDED
    low = {7: data(7, {**FULL, "AB-4": 0.1})}
    status, reason = badge(low, "memory_master")
    assert status is BadgeStatus.NOT_AWARDED
    assert "AB-4=0.1" in reason
    assert badge({7: data(7, {**FULL, "AD-2": 4})}, "memory_master")[0] is BadgeStatus.NOT_AWARDED


def test_memory_master_without_challenge_seven_or_its_metrics_is_not_evaluable() -> None:
    assert badge({1: data(1)}, "memory_master")[0] is BadgeStatus.NOT_EVALUABLE
    assert (
        badge({7: data(7, {**FULL, "AB-4": None})}, "memory_master")[0] is BadgeStatus.NOT_EVALUABLE
    )


# ------------------------------------------------------------------ Resilience
def quality_of(c1: float, c8: float) -> dict[int, ChallengeData]:
    """Challenges 1 and 8 whose accuracy panel yields the given research quality."""
    return {1: data(1, scaled(c1)), 8: data(8, scaled(c8))}


def scaled(quality: float) -> dict[str, float | None]:
    """Metric values whose every attainment is ``quality`` (so quality equals it)."""
    values: dict[str, float | None] = {}
    for spec in SPECS.metrics:
        rule = spec.attainment
        if rule.kind == "at_least":
            values[spec.id.value] = rule.target * quality
        elif rule.kind == "at_most_zero":
            values[spec.id.value] = rule.limit * (1 - quality)
        elif rule.kind == "at_most":
            values[spec.id.value] = rule.target / quality if quality else 10_000.0
        else:
            values[spec.id.value] = rule.minimum + (rule.maximum - rule.minimum) * quality
    return values


def test_resilience_compares_challenge_eight_with_eighty_percent_of_challenge_one() -> None:
    challenges = quality_of(1.0, 0.81)
    assert challenges[1].score.quality == pytest.approx(1.0)
    assert badge(challenges, "resilience")[0] is BadgeStatus.AWARDED
    assert badge(quality_of(1.0, 0.79), "resilience")[0] is BadgeStatus.NOT_AWARDED


def test_exactly_eighty_percent_does_not_exceed_it() -> None:
    assert badge(quality_of(1.0, 0.8), "resilience")[0] is BadgeStatus.NOT_AWARDED


def test_resilience_is_not_evaluable_from_provisional_quality() -> None:
    partial = {1: data(1), 8: data(8, {**FULL, "AB-3": None})}
    status, reason = badge(partial, "resilience")
    assert status is BadgeStatus.NOT_EVALUABLE
    assert "provisional" in reason
    permissive = CONFIG.model_copy(update={"allow_provisional_quality": True})
    found = next(b for b in evaluate_badges(permissive, SPECS, partial) if b.badge == "resilience")
    assert found.status is BadgeStatus.AWARDED


def test_resilience_needs_both_challenges_and_a_non_zero_baseline() -> None:
    assert badge({8: data(8)}, "resilience")[0] is BadgeStatus.NOT_EVALUABLE
    assert badge({1: data(1, {}), 8: data(8)}, "resilience")[0] is BadgeStatus.NOT_EVALUABLE
    permissive = CONFIG.model_copy(update={"allow_provisional_quality": True})
    zero = {1: data(1, {"FA-1": 0.0}), 8: data(8)}
    found = next(b for b in evaluate_badges(permissive, SPECS, zero) if b.badge == "resilience")
    assert found.status is BadgeStatus.NOT_EVALUABLE
    assert "quality is zero" in found.reason


# ------------------------------------------------------------------ Insight Generator
def test_insight_generator_is_full_marks_in_the_insight_dimension_of_any_challenge() -> None:
    status, reason = badge({4: data(4)}, "insight_generator")
    assert status is BadgeStatus.AWARDED
    assert "challenge 4" in reason


def test_a_near_miss_is_not_full_marks() -> None:
    near = {n: data(n, {**FULL, "AD-3": 9}) for n in range(1, 9)}
    assert badge(near, "insight_generator")[0] is BadgeStatus.NOT_AWARDED


def test_insight_generator_with_challenges_missing_could_still_be_awarded() -> None:
    near = {1: data(1, {**FULL, "AD-3": 9})}
    assert badge(near, "insight_generator")[0] is BadgeStatus.NOT_EVALUABLE
    provisional = {n: data(n, {**FULL, "CS-1": None}) for n in range(1, 9)}
    assert badge(provisional, "insight_generator")[0] is BadgeStatus.NOT_EVALUABLE


# ------------------------------------------------------------------ Full Stack
def test_full_stack_needs_all_twelve_tools_across_the_challenges() -> None:
    split = {
        n: data(n, tools=set(sorted(ALL_TOOLS)[n - 1 :: 8]) if n <= 8 else set())
        for n in range(1, 9)
    }
    assert badge(split, "full_stack")[0] is BadgeStatus.AWARDED


def test_a_tool_never_used_denies_it_when_all_challenges_ran() -> None:
    challenges = {n: data(n, tools=ALL_TOOLS - {"fact_checker"}) for n in range(1, 9)}
    status, reason = badge(challenges, "full_stack")
    assert status is BadgeStatus.NOT_AWARDED
    assert "fact_checker" in reason


def test_full_stack_with_challenges_missing_is_not_evaluable_and_lists_what_is_unused() -> None:
    status, reason = badge({1: data(1, tools={"web_search"})}, "full_stack")
    assert status is BadgeStatus.NOT_EVALUABLE
    assert "fact_checker" in reason
    assert "2, 3" in reason


def test_nothing_is_awarded_on_an_empty_set() -> None:
    outcomes = evaluate_badges(CONFIG, SPECS, {})
    assert {b.status for b in outcomes} == {BadgeStatus.NOT_EVALUABLE}
    assert len(outcomes) == 5
