"""Table-driven query analysis (P21): 8 challenge queries verbatim plus edge cases.

``cases.yaml`` is run through the deterministic path (no model) and, where a scripted model reply
exists, through the model path. Both must satisfy the same expectations unless the case's
``expect`` says otherwise - the acceptance criterion is that the *challenge* queries classify
identically either way.
"""

from __future__ import annotations

from typing import Any

import pytest

from agent.query_models import AnalysisResult
from ara.models.enums import EntityKind, QueryType
from tests.unit.query_support import (
    ScriptedLLM,
    analyzer,
    load_cases,
    load_llm_outputs,
    request,
    tickers_of,
)

CASES = load_cases()
OUTPUTS = load_llm_outputs()
CHALLENGE_IDS = [c["id"] for c in CASES if c["id"].startswith("c")]


def check(result: AnalysisResult, case: dict[str, Any], expect: dict[str, Any]) -> None:
    """Assert a result against a case's expectations."""
    profile = result.profile
    assert profile.query_type is QueryType(expect["type"]), result.flags
    assert profile.complexity == expect["complexity"]
    assert tickers_of(profile.entities) == set(expect["companies"])
    low, high = expect["amb"]
    assert low <= profile.ambiguity <= high, (profile.ambiguity, profile.missing_dimensions)
    assert profile.temporal_sensitivity is expect["temporal"], profile.temporal_signals
    segments = {e.name for e in profile.entities if e.kind is EntityKind.SEGMENT}
    assert segments == set(expect.get("segments", []))
    sectors = {e.name for e in profile.entities if e.kind is EntityKind.SECTOR}
    assert sectors == set(expect.get("sectors", []))
    assert set(expect.get("metrics", [])) <= set(profile.metric_focus)
    assert set(expect.get("missing", [])) <= set(profile.missing_dimensions)
    assert set(profile.unresolved_entities) == set(expect.get("unresolved", []))
    if profile.temporal_sensitivity:
        assert profile.as_of_date is not None
        assert profile.temporal_signals
    if profile.ambiguity >= 0.5:
        assert profile.missing_dimensions


def test_the_table_has_at_least_thirty_queries_including_all_eight_challenges() -> None:
    assert len(CASES) >= 30
    assert len(CHALLENGE_IDS) == 8
    assert len({c["id"] for c in CASES}) == len(CASES)


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
async def test_deterministic_path(case: dict[str, Any]) -> None:
    result = await analyzer(None).analyze(request(case["query"]))
    assert result.method == "heuristic"
    check(result, case, case)


@pytest.mark.parametrize("case_id", sorted(OUTPUTS))
async def test_model_path(case_id: str) -> None:
    case = next(c for c in CASES if c["id"] == case_id)
    scripted = ScriptedLLM(OUTPUTS[case_id]["draft"])
    result = await analyzer(scripted).analyze(request(case["query"]))
    assert result.method == "llm"
    assert result.prompt_version == "query_analysis/v1"
    check(result, case, {**case, **OUTPUTS[case_id].get("expect", {})})


async def test_every_challenge_has_a_scripted_model_reply() -> None:
    assert set(CHALLENGE_IDS) <= set(OUTPUTS)


@pytest.mark.parametrize("case_id", CHALLENGE_IDS)
async def test_challenge_queries_classify_identically_with_or_without_a_model(case_id: str) -> None:
    case = next(c for c in CASES if c["id"] == case_id)
    without = await analyzer(None).analyze(request(case["query"]))
    with_model = await analyzer(ScriptedLLM(OUTPUTS[case_id]["draft"])).analyze(
        request(case["query"])
    )
    assert without.profile.query_type is with_model.profile.query_type is QueryType(case["type"])
    assert tickers_of(without.profile.entities) == tickers_of(with_model.profile.entities)


async def test_the_ambiguous_challenge_is_scored_at_or_above_the_ask_threshold() -> None:
    """PRD §15 asks only at >= 0.75; the banks query must reach it before P22 weighs the plans."""
    result = await analyzer(None).analyze(request(CASES[5]["query"]))
    assert result.profile.ambiguity >= 0.75
    assert {"entity_set", "geography"} <= set(result.profile.missing_dimensions)


async def test_unambiguous_challenges_stay_well_below_the_threshold() -> None:
    for case in CASES[:5] + CASES[7:8]:
        result = await analyzer(None).analyze(request(case["query"]))
        assert result.profile.ambiguity < 0.5, case["id"]
