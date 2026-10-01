"""Tests for the provider-agnostic LLM contracts in agent.llm.base."""

from typing import Literal

import pytest
from pydantic import BaseModel, Field

from agent.llm.base import (
    NoRetryPolicy,
    TokenUsage,
    parse_json_payload,
    strict_json_schema,
)
from ara.errors import LLMResponseError


class Extraction(BaseModel):
    """Flat schema, the common case."""

    ticker: str
    metric: str
    value: float


class Nested(BaseModel):
    """Nested schema, which exercises the recursive rewrite and ``$defs``."""

    headline: str
    primary: Extraction
    others: list[Extraction] = Field(default_factory=list)
    kind: Literal["fact", "estimate"] = "fact"


# --------------------------------------------------------------------------- schema rewriting
def test_strict_schema_forbids_additional_properties() -> None:
    """Groq rejects a strict schema without this on every object (API_VIABILITY.md §4)."""
    schema = strict_json_schema(Extraction)
    assert schema["additionalProperties"] is False


def test_strict_schema_requires_every_property() -> None:
    schema = strict_json_schema(Nested)
    assert set(schema["required"]) == {"headline", "primary", "others", "kind"}


def test_strict_schema_rewrites_nested_definitions() -> None:
    schema = strict_json_schema(Nested)
    for name, definition in schema["$defs"].items():
        assert definition["additionalProperties"] is False, name
        assert set(definition["required"]) == set(definition["properties"]), name


def test_strict_schema_keeps_refs_intact() -> None:
    """Both verified providers resolve $ref, so references are preserved rather than inlined."""
    schema = strict_json_schema(Nested)
    assert "$defs" in schema
    assert "$ref" in schema["properties"]["primary"]


def test_strict_schema_leaves_scalars_untouched() -> None:
    schema = strict_json_schema(Extraction)
    assert schema["properties"]["value"] == {"title": "Value", "type": "number"}


# --------------------------------------------------------------------------- payload parsing
def test_parse_json_payload_accepts_valid_json() -> None:
    value = parse_json_payload(
        '{"ticker": "MSFT", "metric": "Revenue", "value": 1.5}',
        Extraction,
        provider="groq",
        model="m",
    )
    assert value.ticker == "MSFT"
    assert value.value == pytest.approx(1.5)


def test_parse_json_payload_tolerates_surrounding_whitespace() -> None:
    value = parse_json_payload(
        '\n  {"ticker": "A", "metric": "B", "value": 0}\n',
        Extraction,
        provider="gemini",
        model="m",
    )
    assert value.metric == "B"


def test_empty_completion_is_a_response_error() -> None:
    with pytest.raises(LLMResponseError) as excinfo:
        parse_json_payload("   ", Extraction, provider="groq", model="m")
    assert "empty completion" in str(excinfo.value)
    assert excinfo.value.transient is False


def test_non_json_text_is_a_response_error_with_an_excerpt() -> None:
    with pytest.raises(LLMResponseError) as excinfo:
        parse_json_payload(
            "Sure! Here is the JSON you asked for:", Extraction, provider="groq", model="m"
        )
    assert "not valid JSON" in excinfo.value.message
    assert "Sure!" in str(excinfo.value.context["excerpt"])


def test_schema_violation_names_the_offending_fields() -> None:
    with pytest.raises(LLMResponseError) as excinfo:
        parse_json_payload(
            '{"ticker": "MSFT", "value": "not-a-number"}',
            Extraction,
            provider="gemini",
            model="m",
        )
    errors = excinfo.value.context["errors"]
    assert isinstance(errors, list)
    joined = " ".join(str(item) for item in errors)
    assert "metric" in joined
    assert "value" in joined
    assert "Extraction" in excinfo.value.message


def test_excerpt_is_truncated_so_logs_stay_bounded() -> None:
    with pytest.raises(LLMResponseError) as excinfo:
        parse_json_payload("x" * 5000, Extraction, provider="groq", model="m")
    assert len(str(excinfo.value.context["excerpt"])) <= 201


def test_json_array_at_the_top_level_is_rejected() -> None:
    with pytest.raises(LLMResponseError):
        parse_json_payload('[{"ticker": "A"}]', Extraction, provider="groq", model="m")


# --------------------------------------------------------------------------- token accounting
def test_billed_tokens_prefers_the_provider_total() -> None:
    usage = TokenUsage(input_tokens=10, output_tokens=5, reasoning_tokens=3, total_tokens=18)
    assert usage.billed_tokens == 18


def test_billed_tokens_falls_back_to_the_sum_including_reasoning() -> None:
    """Groq's gpt-oss reasoning tokens count against the 8000 TPM free-tier budget."""
    usage = TokenUsage(input_tokens=10, output_tokens=5, reasoning_tokens=3)
    assert usage.billed_tokens == 18


def test_usage_adds_elementwise() -> None:
    total = TokenUsage(input_tokens=1, output_tokens=2, total_tokens=3) + TokenUsage(
        input_tokens=10, output_tokens=20, reasoning_tokens=5, total_tokens=35
    )
    assert (
        total.input_tokens,
        total.output_tokens,
        total.reasoning_tokens,
        total.total_tokens,
    ) == (
        11,
        22,
        5,
        38,
    )


def test_usage_is_immutable() -> None:
    usage = TokenUsage(input_tokens=1)
    with pytest.raises(ValueError, match="frozen"):
        usage.input_tokens = 99


def test_negative_token_counts_are_rejected() -> None:
    with pytest.raises(ValueError, match="greater than or equal to 0"):
        TokenUsage(input_tokens=-1)


# --------------------------------------------------------------------------- retry placeholder
async def test_no_retry_policy_calls_once() -> None:
    """TD-001: the placeholder must not pretend to retry (CLAUDE.md §0.2)."""
    calls = 0

    async def attempt() -> str:
        nonlocal calls
        calls += 1
        return "done"

    assert await NoRetryPolicy().run("test.op", attempt) == "done"
    assert calls == 1


async def test_no_retry_policy_propagates_the_first_failure() -> None:
    calls = 0

    async def attempt() -> str:
        nonlocal calls
        calls += 1
        raise LLMResponseError("boom", provider="groq", model="m")

    with pytest.raises(LLMResponseError):
        await NoRetryPolicy().run("test.op", attempt)
    assert calls == 1
