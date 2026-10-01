"""Offline tests for the structured-output reliability harness.

The harness decides ADR-002's default model per task class, so its scoring logic is tested rather
than trusted: a bug that counted a wrong answer as correct would silently pick the wrong model.
The live measurement itself is a separate, manual step (``ARA_LIVE=1``).
"""

from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import pytest
from pydantic import BaseModel

from agent.llm.base import LLMClient, ModelResult, TextResult, TokenUsage
from ara.errors import LLMRateLimitError, LLMResponseError, LLMUnavailableError
from scripts.llm_reliability import (
    CASES,
    ConflictAssessment,
    JudgedAnswer,
    MetricExtraction,
    QueryClassification,
    ReliabilityCase,
    _values_match,
    candidates_from_config,
    main,
    render_summary,
    run_suite,
)

_ModelT = TypeVar("_ModelT", bound=BaseModel)

_SCHEMAS: dict[str, type[BaseModel]] = {
    "QueryClassification": QueryClassification,
    "MetricExtraction": MetricExtraction,
    "ConflictAssessment": ConflictAssessment,
    "JudgedAnswer": JudgedAnswer,
}


class ScriptedClient:
    """Returns a queued payload (or raises a queued error) for each call."""

    def __init__(self, provider: str, outcomes: list[object]) -> None:
        self._provider = provider
        self._outcomes = list(outcomes)

    @property
    def provider(self) -> str:
        return self._provider

    async def generate(self, prompt: str, **kwargs: object) -> TextResult:
        raise NotImplementedError

    async def generate_model(
        self, prompt: str, schema: type[_ModelT], **kwargs: object
    ) -> ModelResult[_ModelT]:
        outcome = self._outcomes.pop(0) if self._outcomes else {}
        if isinstance(outcome, Exception):
            raise outcome
        assert isinstance(outcome, dict)
        return ModelResult[_ModelT](
            value=schema.model_validate(outcome),
            provider=self._provider,
            model="scripted",
            usage=TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15),
            latency_ms=120,
        )

    async def aclose(self) -> None:
        return None


CORRECT_ANSWERS: dict[str, dict[str, object]] = {
    "classify-single": {"report_type": "single_company", "is_ambiguous": False, "entity_count": 1},
    "classify-comparison": {"report_type": "comparison", "is_ambiguous": False, "entity_count": 3},
    "classify-ambiguous": {"report_type": "thematic", "is_ambiguous": True, "entity_count": 0},
    "extract-scale-millions": {
        "metric": "Revenue",
        "fiscal_period": "FY2024Q3",
        "scale": "millions",
        "basis": "GAAP",
    },
    "extract-non-gaap": {
        "metric": "OperatingIncome",
        "fiscal_period": "FY2023",
        "scale": "billions",
        "basis": "non-GAAP",
    },
    "extract-unstated-basis": {
        "metric": "NetIncome",
        "fiscal_period": "FY2022Q4",
        "scale": "thousands",
        "basis": "unstated",
    },
    "reason-restatement": {
        "cause": "restatement",
        "reconcilable": True,
        "rationale": "The later filing restates the prior year.",
    },
    "reason-scale": {
        "cause": "unit_or_scale",
        "reconcilable": True,
        "rationale": "One table is in millions, the other in units.",
    },
    "reason-definition": {
        "cause": "definition",
        "reconcilable": False,
        "rationale": "Consolidated and segment scopes differ.",
    },
    "judge-supported": {"verdict": "supported", "confidence": "high", "missing": []},
    "judge-unsupported": {
        "verdict": "unsupported",
        "confidence": "high",
        "missing": ["anything about dividends"],
    },
    "judge-partial": {
        "verdict": "partially_supported",
        "confidence": "medium",
        "missing": ["the factories"],
    },
}


# --------------------------------------------------------------------------- the case set
def test_every_task_class_is_covered() -> None:
    tasks = {case.task for case in CASES}
    assert tasks == {"classify", "extract", "reason", "judge"}


def test_case_ids_are_unique() -> None:
    ids = [case.case_id for case in CASES]
    assert len(ids) == len(set(ids))


def test_every_case_names_a_known_schema() -> None:
    assert all(case.schema_name in _SCHEMAS for case in CASES)


def test_expected_values_are_valid_for_their_schema() -> None:
    """A typo in an expectation would silently mark every model wrong."""
    for case in CASES:
        answer = CORRECT_ANSWERS[case.case_id]
        model = _SCHEMAS[case.schema_name].model_validate(answer)
        payload = model.model_dump()
        for field, expected in case.expected.items():
            assert field in payload, f"{case.case_id}: unknown field {field}"
            assert _values_match(expected, payload[field]), f"{case.case_id}: {field}"


def test_cases_assert_no_financial_figures() -> None:
    """CLAUDE.md §0.2: an expectation must never encode a real financial value."""
    for case in CASES:
        for value in case.expected.values():
            assert not isinstance(value, float)
            if isinstance(value, int):
                assert abs(value) <= 10, f"{case.case_id}: suspiciously large expected number"


# --------------------------------------------------------------------------- comparison helper
@pytest.mark.parametrize(
    ("expected", "actual", "match"),
    [
        ("GAAP", "gaap", True),
        ("non-GAAP", " non-gaap ", True),
        ("Revenue", "revenues", False),
        (True, True, True),
        (True, False, False),
        (3, 3, True),
        (3, 4, False),
        ("supported", "unsupported", False),
    ],
)
def test_value_matching_is_lenient_for_strings_only(
    expected: object, actual: object, match: bool
) -> None:
    assert _values_match(expected, actual) is match


# --------------------------------------------------------------------------- scoring
async def test_all_correct_scores_full_marks() -> None:
    client = ScriptedClient("groq", [CORRECT_ANSWERS[case.case_id] for case in CASES])
    scores = await run_suite({"groq": client}, [("groq", "m", 0.0)], pause_s=0.0)
    assert len(scores) == 1
    score = scores[0]
    assert score.cases == len(CASES)
    assert score.correct == len(CASES)
    assert score.schema_valid == len(CASES)
    assert score.api_errors == 0
    assert score.correct_rate == pytest.approx(1.0)
    assert score.total_billed_tokens == 15 * len(CASES)
    assert score.median_latency_ms == 120


async def test_schema_valid_but_wrong_value_is_not_counted_correct() -> None:
    case = CASES[0]
    wrong = dict(CORRECT_ANSWERS[case.case_id])
    wrong["entity_count"] = 7
    client = ScriptedClient("groq", [wrong])
    scores = await run_suite({"groq": client}, [("groq", "m", 0.0)], cases=[case], pause_s=0.0)
    score = scores[0]
    assert score.schema_valid == 1
    assert score.correct == 0
    assert score.outcomes[0].outcome == "wrong_value"
    assert "entity_count" in score.outcomes[0].mismatches[0]


async def test_schema_violation_is_recorded_as_schema_error() -> None:
    client = ScriptedClient("groq", [LLMResponseError("not JSON", provider="groq", model="m")])
    scores = await run_suite({"groq": client}, [("groq", "m", 0.0)], cases=[CASES[0]], pause_s=0.0)
    assert scores[0].outcomes[0].outcome == "schema_error"
    assert scores[0].schema_valid == 0
    assert scores[0].api_errors == 0


@pytest.mark.parametrize(
    "error",
    [
        LLMUnavailableError("503 high demand", provider="gemini", model="m"),
        LLMRateLimitError("429 quota", provider="gemini", model="m"),
    ],
)
async def test_api_failures_are_recorded_not_hidden(error: Exception) -> None:
    """Gemini's 503 is a real free-tier outcome and must show up in the record."""
    client = ScriptedClient("gemini", [error])
    scores = await run_suite(
        {"gemini": client}, [("gemini", "m", 0.0)], cases=[CASES[0]], pause_s=0.0
    )
    outcome = scores[0].outcomes[0]
    assert outcome.outcome == "api_error"
    assert scores[0].api_errors == 1
    assert outcome.error is not None


async def test_candidate_without_a_client_is_skipped() -> None:
    scores = await run_suite({}, [("mistral", "m", 0.0)], cases=[CASES[0]], pause_s=0.0)
    assert scores == []


async def test_scores_are_returned_in_candidate_order() -> None:
    clients: dict[str, LLMClient] = {
        "groq": ScriptedClient("groq", [CORRECT_ANSWERS[CASES[0].case_id]]),
        "gemini": ScriptedClient("gemini", [CORRECT_ANSWERS[CASES[0].case_id]]),
    }
    scores = await run_suite(
        clients, [("gemini", "a", 0.0), ("groq", "b", 0.0)], cases=[CASES[0]], pause_s=0.0
    )
    assert [score.provider for score in scores] == ["gemini", "groq"]


async def test_empty_score_has_zero_rates() -> None:
    client = ScriptedClient("groq", [])
    scores = await run_suite({"groq": client}, [("groq", "m", 0.0)], cases=[], pause_s=0.0)
    assert scores[0].correct_rate == 0.0
    assert scores[0].schema_rate == 0.0


# --------------------------------------------------------------------------- config & CLI
def test_candidates_come_from_the_shipped_models_yaml(repo_config_dir: Path) -> None:
    candidates = candidates_from_config(repo_config_dir)
    assert len(candidates) == len({(provider, model) for provider, model, _ in candidates})
    assert ("groq", "openai/gpt-oss-120b", 0.0) in candidates
    assert any(provider == "gemini" for provider, _, _ in candidates)


def test_summary_table_lists_every_model(repo_config_dir: Path) -> None:
    from scripts.llm_reliability import ModelScore

    scores = [
        ModelScore(
            provider="groq",
            model="openai/gpt-oss-120b",
            cases=12,
            schema_valid=12,
            correct=11,
            api_errors=0,
            median_latency_ms=400,
            total_billed_tokens=3000,
            outcomes=[],
        )
    ]
    rendered = render_summary(scores)
    assert "openai/gpt-oss-120b" in rendered
    assert "12/12" in rendered
    assert "11/12" in rendered


def test_cli_refuses_to_run_without_ara_live(capsys: pytest.CaptureFixture[str]) -> None:
    """Default is offline: the harness must not spend quota by accident."""
    assert main([]) == 0
    assert "ARA_LIVE=1" in capsys.readouterr().out


def test_cli_reports_missing_keys_instead_of_crashing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setenv("ARA_LIVE", "1")
    assert main(["--out", str(tmp_path / "out.json")]) == 2
    assert "No LLM provider is configured" in capsys.readouterr().out


def test_case_model_rejects_an_unknown_task_class() -> None:
    with pytest.raises(ValueError, match="task"):
        ReliabilityCase.model_validate(
            {
                "case_id": "x",
                "task": "summarise",
                "schema_name": "JudgedAnswer",
                "prompt": "p",
                "expected": {},
            }
        )


def test_scripted_client_satisfies_the_protocol() -> None:
    client: LLMClient = ScriptedClient("groq", [])
    assert client.provider == "groq"


def test_make_settings_fixture_is_available(make_settings: Callable[..., object]) -> None:
    """Guards that this module runs under the isolated-environment conftest."""
    assert make_settings() is not None
