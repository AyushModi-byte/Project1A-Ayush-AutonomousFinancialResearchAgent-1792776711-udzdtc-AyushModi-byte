"""Tests for the provider envelopes (:mod:`tools.adapters`).

These tests encode the correction to ERROR_LOG R4. Source A2.4 calls the OpenAI function-calling
specification "also used by Anthropic's Claude tool use"; re-verified on 2026-10-02 against the
providers' own documentation, there are three envelopes, and the differences below are asserted
rather than described:

* OpenAI **Chat Completions** (and therefore Groq) nests the definition under ``function``;
* OpenAI **Responses** flattens the same fields;
* Anthropic uses ``input_schema``, not ``parameters``, and no ``type``.

Every envelope's schema is checked against the JSON-Schema meta-schema, so a malformed publication
fails here rather than as a provider ``400`` on the first live run.
"""

from __future__ import annotations

from typing import Any

import pytest
from jsonschema import Draft202012Validator

from ara.errors import ConfigError
from tests.fixtures.tools import EchoArgs, EchoTool
from tools.adapters import (
    ANTHROPIC_FORMAT,
    OPENAI_CHAT_FORMAT,
    OPENAI_RESPONSES_FORMAT,
    anthropic_tool,
    langchain_structured_tool,
    openai_chat_tool,
    openai_responses_tool,
    publish,
)

ALL_FORMATS = (OPENAI_CHAT_FORMAT, OPENAI_RESPONSES_FORMAT, ANTHROPIC_FORMAT)


def schema_of(envelope: dict[str, Any], fmt: str) -> dict[str, Any]:
    """Return the JSON Schema out of ``envelope``, wherever that envelope puts it."""
    if fmt == OPENAI_CHAT_FORMAT:
        function = envelope["function"]
        assert isinstance(function, dict)
        parameters = function["parameters"]
    elif fmt == OPENAI_RESPONSES_FORMAT:
        parameters = envelope["parameters"]
    else:
        parameters = envelope["input_schema"]
    assert isinstance(parameters, dict)
    return parameters


# --------------------------------------------------------------------------- OpenAI Chat
def test_the_chat_completions_envelope_nests_the_definition() -> None:
    """Groq is OpenAI-compatible and requires the nested shape; the flat one is a 400."""
    envelope = openai_chat_tool(EchoTool)
    assert envelope["type"] == "function"
    function = envelope["function"]
    assert isinstance(function, dict)
    assert function["name"] == "echo"
    assert "parameters" in function
    assert "input_schema" not in function


def test_the_chat_completions_envelope_requests_strict_by_default() -> None:
    """Strict mode is what makes the published contract enforceable rather than advisory."""
    function = openai_chat_tool(EchoTool)["function"]
    assert isinstance(function, dict)
    assert function["strict"] is True


def test_strict_can_be_switched_off_for_a_provider_that_rejects_the_key() -> None:
    """A provider without strict mode rejects the *key*, not the value."""
    function = openai_chat_tool(EchoTool, strict=False)["function"]
    assert isinstance(function, dict)
    assert "strict" not in function


# --------------------------------------------------------------------------- OpenAI Responses
def test_the_responses_envelope_flattens_the_same_fields() -> None:
    """The nesting is the commonest cause of a 400 when porting between the two OpenAI APIs."""
    envelope = openai_responses_tool(EchoTool)
    assert envelope["type"] == "function"
    assert envelope["name"] == "echo"
    assert "parameters" in envelope
    assert "function" not in envelope


def test_the_two_openai_envelopes_carry_an_identical_schema() -> None:
    """Only the envelope differs; a schema that differed too would be two contracts."""
    nested = openai_chat_tool(EchoTool)["function"]
    assert isinstance(nested, dict)
    assert nested["parameters"] == openai_responses_tool(EchoTool)["parameters"]


# --------------------------------------------------------------------------- Anthropic
def test_the_anthropic_envelope_uses_input_schema_not_parameters() -> None:
    """The precise distinction source A2.4 collapses (ERROR_LOG R4)."""
    envelope = anthropic_tool(EchoTool)
    assert "input_schema" in envelope
    assert "parameters" not in envelope


def test_the_anthropic_envelope_declares_no_type_for_a_custom_tool() -> None:
    """``type`` identifies an Anthropic-defined tool; a custom one carries none."""
    assert "type" not in anthropic_tool(EchoTool)


def test_the_anthropic_envelope_omits_strict_by_default() -> None:
    """Strict tool use is opt-in there, and sending the key to an older endpoint is an error."""
    assert "strict" not in anthropic_tool(EchoTool)


def test_the_anthropic_envelope_can_opt_into_strict() -> None:
    """Available when the caller knows the endpoint supports it."""
    assert anthropic_tool(EchoTool, strict=True)["strict"] is True


def test_the_inner_schema_is_shared_across_all_three_envelopes() -> None:
    """The source's underlying advice is sound: it is the envelope claim that is wrong."""
    schemas = [schema_of(publish(EchoTool, fmt), fmt) for fmt in ALL_FORMATS]
    assert schemas[0] == schemas[1] == schemas[2]


# --------------------------------------------------------------------------- schema validity
@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_every_published_schema_is_a_valid_json_schema(fmt: str) -> None:
    """Validated against the meta-schema, so a malformed publication is caught here."""
    Draft202012Validator.check_schema(schema_of(publish(EchoTool, fmt), fmt))


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_every_published_schema_is_tightened_for_strict_mode(fmt: str) -> None:
    """``additionalProperties: false`` on every object, every property required (TD-014)."""
    schema = schema_of(publish(EchoTool, fmt), fmt)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"message", "repeat"}


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_every_envelope_carries_the_name_and_description_the_model_reads(fmt: str) -> None:
    """Descriptions are prompt engineering (Blueprint §6), so they must actually be published."""
    envelope = publish(EchoTool, fmt)
    flat = envelope.get("function", envelope)
    assert isinstance(flat, dict)
    assert flat["name"] == "echo"
    assert flat["description"] == EchoTool.description


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_a_published_schema_accepts_valid_arguments(fmt: str) -> None:
    """The contract shown to the model must admit the calls the tool can actually serve."""
    schema = schema_of(publish(EchoTool, fmt), fmt)
    Draft202012Validator(schema).validate({"message": "hi", "repeat": 2})


@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_a_published_schema_rejects_an_unknown_property(fmt: str) -> None:
    """Which is the whole point of ``additionalProperties: false``."""
    schema = schema_of(publish(EchoTool, fmt), fmt)
    validator = Draft202012Validator(schema)
    assert list(validator.iter_errors({"message": "hi", "repeat": 1, "extra": True}))


# --------------------------------------------------------------------------- dispatch
@pytest.mark.parametrize("fmt", ALL_FORMATS)
def test_publish_dispatches_to_the_named_builder(fmt: str) -> None:
    """One dispatch table, so a new envelope cannot be added without these tests seeing it."""
    builders = {
        OPENAI_CHAT_FORMAT: openai_chat_tool,
        OPENAI_RESPONSES_FORMAT: openai_responses_tool,
        ANTHROPIC_FORMAT: anthropic_tool,
    }
    assert publish(EchoTool, fmt) == builders[fmt](EchoTool)


def test_an_unknown_format_is_a_config_error_listing_the_known_ones() -> None:
    """Guessing would publish a definition the provider rejects at the first live call."""
    with pytest.raises(ConfigError, match="unknown tool definition format"):
        publish(EchoTool, "bedrock")


def test_publish_passes_a_strict_override_through() -> None:
    """The override has to reach the builder, not be swallowed by the dispatcher."""
    envelope = publish(EchoTool, ANTHROPIC_FORMAT, strict=True)
    assert envelope["strict"] is True


# --------------------------------------------------------------------------- LangChain
def test_a_langchain_structured_tool_is_built_from_the_instance() -> None:
    """LangChain binds a callable, which must be the bound ``run`` of the wired instance."""
    tool = EchoTool()
    wrapped = langchain_structured_tool(tool)
    assert wrapped.name == "echo"
    assert wrapped.description == EchoTool.description
    assert wrapped.args_schema is EchoArgs


def test_the_langchain_tool_publishes_the_model_derived_schema() -> None:
    """Inference would read ``args: BaseModel`` and publish an empty object."""
    wrapped = langchain_structured_tool(EchoTool())
    assert set(wrapped.args) == {"message", "repeat"}


async def test_the_langchain_tool_reaches_the_underlying_run() -> None:
    """A wrapper that did not actually call the tool would pass every schema test and do nothing."""
    tool = EchoTool()
    wrapped = langchain_structured_tool(tool)
    await wrapped.ainvoke({"message": "hi", "repeat": 2})
    assert len(tool.calls) == 1
    assert tool.calls[0].repeat == 2
