"""Tests for the tool contract and its schemas (:mod:`tools.base`, :mod:`ara.schema`).

The theme is that a tool's contract is checked at *class-definition* time where possible, so a
missing schema is an import error with a useful message rather than an ``AttributeError`` halfway
through a research run.
"""

from __future__ import annotations

from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import BaseModel, Field

from ara.errors import ConfigError, SchemaValidationError
from ara.models.evidence import ToolResult
from ara.schema import (
    META_SCHEMA_URI,
    json_schema,
    schema_validator,
    strict_json_schema,
    validate_payload,
)
from tests.fixtures.tools import EchoArgs, EchoData, EchoTool, echo_class
from tools.base import BaseTool, RunMode, ToolSpec


class Nested(BaseModel):
    """A nested model, so the strict rewrite can be checked recursively."""

    inner: str = "x"


class Outer(BaseModel):
    """A model with a default, an optional field and a nested object."""

    required_field: str
    with_default: int = 3
    nullable: str | None = None
    nested: Nested = Field(default_factory=Nested)


# --------------------------------------------------------------------------- declaration
def test_a_tool_missing_its_name_cannot_be_defined() -> None:
    """Caught at class definition, so the failure names the class rather than a later call."""
    with pytest.raises(ConfigError, match="does not declare name"):

        class Nameless(BaseTool):
            """A tool without a name."""

            description = "A tool that forgot to declare its registry id."
            input_model = EchoArgs
            output_model = EchoData

            async def run(self, args: BaseModel) -> ToolResult:
                """Never called."""
                raise NotImplementedError


def test_a_tool_missing_its_schemas_cannot_be_defined() -> None:
    """A tool with no schema cannot be published to a model or validated against."""
    with pytest.raises(ConfigError, match="input_model"):

        class Schemaless(BaseTool):
            """A tool without schemas."""

            name = "schemaless"
            description = "A tool that forgot to declare its argument contract."

            async def run(self, args: BaseModel) -> ToolResult:
                """Never called."""
                raise NotImplementedError


def test_a_schema_that_is_not_a_pydantic_model_is_rejected() -> None:
    """A dict here would make the generated schema and the validator two different contracts."""
    with pytest.raises(ConfigError, match="must be a Pydantic model"):

        class Wrong(BaseTool):
            """A tool whose input model is a dict."""

            name = "wrong"
            description = "A tool that declared a dict where a model belongs."
            input_model = dict  # type: ignore[assignment]
            output_model = EchoData

            async def run(self, args: BaseModel) -> ToolResult:
                """Never called."""
                raise NotImplementedError


def test_an_intermediate_abstract_base_skips_the_declaration_check() -> None:
    """Shared behaviour between related tools should not require inventing a fake name."""

    class Partial(BaseTool, abstract=True):
        """An intermediate base that declares nothing."""

        async def run(self, args: BaseModel) -> ToolResult:
            """Never called."""
            raise NotImplementedError

    assert issubclass(Partial, BaseTool)


def test_a_concrete_tool_is_usable() -> None:
    """The positive control for all of the above."""
    assert EchoTool.name == "echo"
    assert EchoTool().fallback_chain() == ()


# --------------------------------------------------------------------------- default spec
def test_the_default_spec_reflects_the_class_attributes() -> None:
    """The registry resolves manifest overrides onto this, so it has to be faithful."""
    cls = echo_class(name="paid", provider="fmp", cache_class="company_profile", timeout_s=20.0)
    spec = cls.default_spec()
    assert spec.name == "paid"
    assert spec.provider == "fmp"
    assert spec.cache_class == "company_profile"
    assert spec.timeout_s == 20.0


def test_a_tool_with_no_provider_is_local() -> None:
    """A local tool spends no external quota, which the governor must not be asked to meter."""
    assert EchoTool.default_spec().is_local is True


def test_a_tool_with_a_provider_is_not_local() -> None:
    """And one that does spend quota reports so."""
    assert echo_class(provider="fmp").default_spec().is_local is False


# --------------------------------------------------------------------------- spec validation
def test_a_spec_may_not_list_itself_as_a_fallback() -> None:
    """A chain that loops back on itself cannot terminate."""
    with pytest.raises(ValueError, match="lists itself in its fallback chain"):
        ToolSpec(name="echo", description="A tool for tests only.", fallbacks=("echo",))


def test_a_spec_may_not_repeat_a_fallback() -> None:
    """A repeated link spends an attempt on a source already tried."""
    with pytest.raises(ValueError, match="repeats"):
        ToolSpec(name="echo", description="A tool for tests only.", fallbacks=("a", "b", "a"))


def test_a_spec_name_must_be_a_registry_id() -> None:
    """Upper case or a leading digit would not match the names in Blueprint §6."""
    with pytest.raises(ValueError, match="String should match pattern"):
        ToolSpec(name="EchoTool", description="A tool for tests only.")


def test_a_spec_rejects_a_non_positive_timeout() -> None:
    """An unbounded call can stall a whole research run."""
    with pytest.raises(ValueError, match="greater than 0"):
        ToolSpec(name="echo", description="A tool for tests only.", timeout_s=0.0)


def test_a_spec_is_frozen() -> None:
    """Specs are resolved once per manifest load; mutating one would desynchronise the registry."""
    spec = ToolSpec(name="echo", description="A tool for tests only.")
    with pytest.raises(ValueError, match="frozen"):
        spec.timeout_s = 5.0


# --------------------------------------------------------------------------- unlock rules
def test_all_enabled_mode_ignores_the_unlock_rule() -> None:
    """ADR-012: the default mode keeps every challenge satisfiable as the source specifies."""
    spec = ToolSpec(name="echo", description="A tool for tests only.", unlock_after_challenge=6)
    assert spec.unlocked_at(0, RunMode.ALL_ENABLED) is True


def test_progression_mode_enforces_the_unlock_rule() -> None:
    """Which is what demonstrates the dynamic-registry requirement (FR-008)."""
    spec = ToolSpec(name="echo", description="A tool for tests only.", unlock_after_challenge=6)
    assert spec.unlocked_at(5, RunMode.PROGRESSION) is False
    assert spec.unlocked_at(6, RunMode.PROGRESSION) is True


def test_a_tool_with_no_unlock_rule_is_always_unlocked() -> None:
    """Most tools have no rule, and absence must not read as "locked"."""
    spec = ToolSpec(name="echo", description="A tool for tests only.")
    assert spec.unlocked_at(0, RunMode.PROGRESSION) is True


# --------------------------------------------------------------------------- schema generation
def test_the_validation_schema_keeps_optional_fields_optional() -> None:
    """A field with a default must stay optional, or every caller has to spell out every default."""
    document = json_schema(Outer)
    assert document["required"] == ["required_field"]


def test_the_published_schema_requires_every_property() -> None:
    """OpenAI-compatible strict mode has no notion of an optional key (TD-014)."""
    document = strict_json_schema(Outer)
    assert set(document["required"]) == {"required_field", "with_default", "nullable", "nested"}


def test_the_published_schema_forbids_extra_properties_at_every_level() -> None:
    """Groq rejects a strict request without this on *every* object (API_VIABILITY §4)."""
    document = strict_json_schema(Outer)
    assert document["additionalProperties"] is False
    assert document["$defs"]["Nested"]["additionalProperties"] is False


def test_tightening_does_not_mutate_the_validation_schema() -> None:
    """The two schemas serve different purposes; sharing a mutated dict would conflate them."""
    strict_json_schema(Outer)
    assert json_schema(Outer)["required"] == ["required_field"]


def test_every_generated_schema_is_a_valid_json_schema() -> None:
    """A malformed publication must be a test failure, not a provider 400 on the first live run."""
    for document in (json_schema(Outer), strict_json_schema(Outer)):
        Draft202012Validator.check_schema(document)


def test_the_dialect_is_the_one_both_verified_providers_accept() -> None:
    """Asserted rather than assumed: Pydantic v2 emits 2020-12 and both providers resolve it."""
    assert Draft202012Validator.META_SCHEMA["$id"] == META_SCHEMA_URI


def test_a_tools_three_schemas_come_from_its_models() -> None:
    """One source of truth: the published schema and the validator cannot drift."""
    assert EchoTool.argument_schema()["properties"].keys() == {"message", "repeat"}
    assert EchoTool.published_schema()["additionalProperties"] is False
    assert EchoTool.result_schema()["properties"].keys() == {"echoed", "length"}


def test_the_validator_is_cached_per_model() -> None:
    """The registry validates on every call, and compiling a schema each time would show."""
    assert schema_validator(Outer) is schema_validator(Outer)


# --------------------------------------------------------------------------- payload validation
def test_a_valid_payload_returns_the_model() -> None:
    """What the tool's ``run`` actually receives."""
    model = validate_payload({"message": "hi"}, EchoArgs, tool="echo", direction="input")
    assert isinstance(model, EchoArgs)
    assert model.repeat == 1


def test_a_missing_required_field_is_reported_by_name() -> None:
    """ "'message' is a required property" is far more useful than a generic type complaint."""
    with pytest.raises(SchemaValidationError, match="required property"):
        validate_payload({}, EchoArgs, tool="echo", direction="input")


def test_a_wrong_type_is_rejected() -> None:
    """The first line of defence against a model returning a plausible-looking wrong shape."""
    with pytest.raises(SchemaValidationError, match="echo input does not match its schema"):
        validate_payload({"message": 5}, EchoArgs, tool="echo", direction="input")


def test_a_constraint_violation_is_rejected() -> None:
    """``repeat`` is bounded, and a bound that is not enforced is documentation."""
    with pytest.raises(SchemaValidationError):
        validate_payload({"message": "hi", "repeat": 99}, EchoArgs, tool="echo", direction="input")


def test_the_failure_message_never_echoes_the_offending_value() -> None:
    """A tool argument can carry a key, and jsonschema's own message interpolates it (SEC-001)."""
    canary = "sk-live-must-not-appear-7f3a9c"
    with pytest.raises(SchemaValidationError) as caught:
        validate_payload({"message": [canary]}, EchoArgs, tool="echo", direction="input")
    assert canary not in str(caught.value)
    assert canary not in repr(caught.value.context)


def test_the_direction_is_reported_so_a_failure_says_which_side_broke() -> None:
    """Input and output failures have different causes and different fixes."""
    with pytest.raises(SchemaValidationError, match="echo output"):
        validate_payload({"echoed": "x"}, EchoData, tool="echo", direction="output")


def test_many_violations_are_reported_but_bounded() -> None:
    """A model returning the wrong shape entirely can produce hundreds; a handful is enough."""

    class Wide(BaseModel):
        """A model with more required fields than the report limit."""

        a: int
        b: int
        c: int
        d: int
        e: int
        f: int
        g: int
        h: int
        i: int
        j: int
        k: int

    with pytest.raises(SchemaValidationError) as caught:
        validate_payload({}, Wide, tool="wide", direction="input")
    assert "further violation(s)" in str(caught.value)


def test_a_payload_valid_against_the_schema_but_not_the_model_is_rejected() -> None:
    """Pydantic expresses cross-field rules JSON Schema cannot, so it runs as a second pass."""

    class CrossChecked(BaseModel):
        """A model whose rule spans two fields."""

        low: int
        high: int

        def model_post_init(self, context: Any) -> None:
            """Reject an inverted range."""
            del context
            if self.high < self.low:
                raise ValueError("high must not be below low")

    with pytest.raises(SchemaValidationError, match="satisfies the published schema but not"):
        validate_payload({"low": 5, "high": 1}, CrossChecked, tool="range", direction="input")
