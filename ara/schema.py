"""JSON Schema generation and validation shared by the LLM layer and the tool registry.

Two consumers need the same schemas, and they must not drift apart:

* the **LLM layer** publishes a tool's input schema to a provider, inside whatever envelope that
  provider uses (``tools/adapters.py``);
* the **tool registry** validates incoming arguments before a tool runs (PRD §21 step 1).

If those two used different schemas, the contract shown to the model and the contract enforced at
execution would diverge silently — the exact failure mode that produces a model politely obeying a
schema nobody checks. So both read from here.

Why validate against JSON Schema at all when Pydantic would also reject a bad payload: the JSON
Schema is *what the model was shown*. Validating against it reports every violation at once, in the
vocabulary of the published contract, which is what goes back to the model as a repair prompt.
Pydantic then runs as the second pass, because it expresses cross-field rules that JSON Schema
cannot (``ara/models`` is full of them) and because it is what the tool's ``run`` actually receives.

``strict_json_schema`` lives here rather than in the LLM layer because ``tools`` may not import
``agent`` (Blueprint §13 layering), and one definition beats two — the same reasoning that moved
``TokenUsage`` into ``ara`` (ADR-020).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Final

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError as JsonSchemaValidationError
from pydantic import BaseModel

from ara.errors import SchemaValidationError

__all__ = [
    "META_SCHEMA_URI",
    "json_schema",
    "schema_validator",
    "strict_json_schema",
    "validate_payload",
]

#: Dialect every schema this project publishes is written in. Pydantic v2 emits 2020-12, and both
#: verified providers accept it. Named here so the adapter tests can assert the dialect rather than
#: assume it.
META_SCHEMA_URI = "https://json-schema.org/draft/2020-12/schema"

#: How many violations are reported before the message is truncated. A model that returns the wrong
#: shape entirely can produce hundreds; a handful is enough to repair from, and an unbounded list
#: would be the one log line that blows the trace file.
_MAX_REPORTED_ERRORS = 8

#: JSON Schema keywords whose failure message quotes property names only, never data values.
_VALUE_FREE_KEYWORDS: Final[frozenset[str]] = frozenset({"required", "additionalProperties"})


def json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the plain JSON Schema for ``model``.

    This is the validation schema: it keeps Pydantic's own notion of which properties are required,
    so a field with a default stays optional. :func:`strict_json_schema` is the *publication*
    schema, which is deliberately tighter.
    """
    return model.model_json_schema()


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return a provider-safe JSON Schema for ``model``.

    Two rewrites are applied to Pydantic's output, both driven by verified provider behaviour
    (docs/API_VIABILITY.md §4):

    * ``additionalProperties: false`` on every object. Groq returns
      ``400 … 'additionalProperties:false' must be set on every object`` without it.
    * every declared property listed in ``required``. OpenAI-compatible strict mode has no notion
      of an optional key, so a field the model may legitimately omit must be typed as nullable
      (``X | None``) rather than given a default (TD-014).

    ``$defs`` and ``$ref`` are left intact: both verified providers resolve them.
    """
    document = model.model_json_schema()
    _tighten(document)
    return document


def _tighten(node: object) -> None:
    """Recursively enforce the strict-mode invariants on a JSON Schema node, in place."""
    if isinstance(node, list):
        for item in node:
            _tighten(item)
        return
    if not isinstance(node, dict):
        return
    properties = node.get("properties")
    if isinstance(properties, dict):
        node["additionalProperties"] = False
        node["required"] = list(properties.keys())
    for value in node.values():
        _tighten(value)


@lru_cache(maxsize=128)
def schema_validator(model: type[BaseModel]) -> Draft202012Validator:
    """Return a cached Draft 2020-12 validator for ``model``'s plain schema.

    Cached because building a validator compiles the schema, and the registry validates on every
    single tool call. The cache is keyed on the model class, which is a process-lifetime object, so
    it cannot grow without bound.
    """
    return Draft202012Validator(json_schema(model))


def validate_payload(
    payload: Mapping[str, Any],
    model: type[BaseModel],
    *,
    tool: str,
    direction: str,
) -> BaseModel:
    """Validate ``payload`` against ``model``, JSON Schema first, then Pydantic.

    Args:
        payload: The candidate arguments or output.
        model: Pydantic model describing the contract.
        tool: Tool identifier, for the error message and context.
        direction: ``"input"`` or ``"output"``, so a failure says which side broke.

    Returns:
        The validated model instance.

    Raises:
        ara.errors.SchemaValidationError: With every JSON Schema violation listed, or with the
            Pydantic failure when the payload satisfies the schema but not the model's own rules.
    """
    violations = _schema_violations(payload, model)
    if violations:
        raise SchemaValidationError(
            f"{tool} {direction} does not match its schema: {'; '.join(violations)}",
            context={"tool": tool, "direction": direction, "violations": violations},
        )
    try:
        return model.model_validate(dict(payload))
    except ValueError as exc:
        raise SchemaValidationError(
            f"{tool} {direction} satisfies the published schema but not {model.__name__}: {exc}",
            context={"tool": tool, "direction": direction, "model": model.__name__},
        ) from exc


def _schema_violations(payload: Mapping[str, Any], model: type[BaseModel]) -> list[str]:
    """Return human-readable JSON Schema violations, pointer first, bounded in length."""
    validator = schema_validator(model)
    errors = sorted(validator.iter_errors(dict(payload)), key=_error_sort_key)
    reported = [_describe(error) for error in errors[:_MAX_REPORTED_ERRORS]]
    overflow = len(errors) - len(reported)
    if overflow > 0:
        reported.append(f"and {overflow} further violation(s)")
    return reported


def _error_sort_key(error: JsonSchemaValidationError) -> tuple[int, str]:
    """Order violations by depth then path, so the message is stable across runs."""
    path = "/".join(str(part) for part in error.absolute_path)
    return len(error.absolute_path), path


def _describe(error: JsonSchemaValidationError) -> str:
    """Render one violation as ``<pointer>: <reason>``, without echoing the offending value.

    ``jsonschema``'s own message interpolates the failing value — ``'sk-live-…' is not of type
    'integer'`` — and a tool argument can carry a secret, so the message is rebuilt from the
    *schema* side of the failure instead (SEC-001, mirroring Pydantic's ``hide_input_in_errors``).
    The two keywords whose messages name only property names are safe and keep their wording,
    because "'ticker' is a required property" is far more useful than the generic form.
    """
    pointer = "/".join(str(part) for part in error.absolute_path) or "<root>"
    if error.validator in _VALUE_FREE_KEYWORDS:
        return f"{pointer}: {error.message}"
    constraint = json.dumps(error.validator_value, sort_keys=True, default=str)
    return f"{pointer}: violates {error.validator}={constraint}"
