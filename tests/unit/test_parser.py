"""The strict turn parser (P24): what a schema cannot check, checked against the real registry."""

from __future__ import annotations

import json
from typing import Any

import pytest

from agent.llm.base import strict_json_schema
from agent.parser import ParsedTurn, ReActTurn, parse_turn
from ara.models.planning import PlanStep
from tests.unit.exec_support import call, finish, make_registry, turn
from tests.unit.plan_support import step

STEP = step("s1", ("financial_data_api", "web_search"))
REGISTRY = make_registry(disabled=("news_sentiment",))


def parse(raw: dict[str, Any], *, for_step: PlanStep = STEP) -> ParsedTurn:
    return parse_turn(ReActTurn.model_validate(raw), step=for_step, tools=REGISTRY)


def test_a_valid_call_becomes_an_intent_with_decoded_arguments() -> None:
    parsed = parse(
        call(
            "financial_data_api",
            "revenue",
            repeat=2,
            alternatives_rejected=["web_search: not structured", "  "],
        )
    )
    assert parsed.ok
    assert parsed.action == "call_tool"
    intent = parsed.intent
    assert intent is not None
    assert intent.tool == "financial_data_api"
    assert intent.args == {
        "message": "revenue",
        "repeat": 2,
    }
    assert intent.alternatives_rejected == ("web_search: not structured",)  # blanks dropped
    assert intent.need == "get the figures"


def test_a_finish_needs_a_finding_and_an_abandon_needs_a_reason() -> None:
    assert parse(finish("Revenue [E1].")).finding == "Revenue [E1]."
    assert parse(turn(action="finish", finding="   ")).issues == (
        "a finish turn needs a finding that cites evidence ids",
    )
    assert parse(turn(action="abandon", reason="gone")).reason == "gone"
    assert parse(turn(action="abandon")).issues == ("an abandon turn needs a reason",)


def test_a_call_without_a_tool_is_refused() -> None:
    parsed = parse(turn(action="call_tool", tool=None, tool_args_json="{}"))
    assert not parsed.ok
    assert "needs a tool" in parsed.issues[0]


def test_a_tool_outside_the_steps_candidates_is_refused_and_the_candidates_are_named() -> None:
    parsed = parse(call("sec_filing_search"))
    assert parsed.issues
    assert "not a candidate of this step" in parsed.issues[0]
    assert "financial_data_api, web_search" in parsed.issues[0]


def test_a_candidate_that_is_disabled_is_refused() -> None:
    parsed = parse(call("news_sentiment"), for_step=step("s1", ("news_sentiment", "web_search")))
    assert "cannot be called right now" in parsed.issues[0]


@pytest.mark.parametrize(
    ("args", "expect"),
    [
        (None, "tool_args_json is missing"),
        ("   ", "tool_args_json is missing"),
        ("{oops", "not valid JSON"),
        ('"just a string"', "must be a JSON object, not str"),
        ("[1]", "must be a JSON object, not list"),
        ("{}", "arguments for financial_data_api are invalid"),
        ('{"message": "x", "repeat": 99}', "arguments for financial_data_api are invalid"),
    ],
)
def test_bad_arguments_are_described_for_the_model(args: str | None, expect: str) -> None:
    parsed = parse(turn(action="call_tool", tool="financial_data_api", tool_args_json=args))
    assert not parsed.ok
    assert any(expect in issue for issue in parsed.issues)


def test_the_argument_error_never_echoes_the_offending_value() -> None:
    parsed = parse(
        turn(
            action="call_tool",
            tool="financial_data_api",
            tool_args_json=json.dumps({"message": "x", "repeat": "SECRET-VALUE-123"}),
        )
    )
    assert not parsed.ok
    assert "SECRET-VALUE-123" not in " ".join(parsed.issues)


def test_several_problems_are_reported_together() -> None:
    parsed = parse(turn(action="call_tool", tool="sec_filing_search", tool_args_json="{oops"))
    assert len(parsed.issues) == 2


def test_the_turn_schema_satisfies_the_providers_strict_mode() -> None:
    schema = strict_json_schema(ReActTurn)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    assert schema["properties"]["tool_args_json"]  # arguments travel as a string, not a free object


def test_an_unknown_field_or_action_is_a_schema_violation() -> None:
    with pytest.raises(ValueError, match="validation error"):
        ReActTurn.model_validate(turn(action="think_harder"))
    with pytest.raises(ValueError, match="validation error"):
        ReActTurn.model_validate(turn() | {"memory_checked": True})
