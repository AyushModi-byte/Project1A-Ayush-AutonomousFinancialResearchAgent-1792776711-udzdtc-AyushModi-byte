"""Provider-agnostic LLM contracts (ADR-002, Blueprint §4).

Everything that talks to a language model in ARA-1 goes through :class:`LLMClient`. The interface
is deliberately narrow:

* :meth:`LLMClient.generate` — free text, with token accounting.
* :meth:`LLMClient.generate_model` — a validated Pydantic instance, which is how the rest of the
  system consumes model output. A model that cannot produce schema-valid JSON is useless to us,
  so this is the method the reliability harness measures.

Provider adapters translate HTTP reality into this contract and into :mod:`ara.errors`, flagging
each failure transient or permanent so the retry policy (ERR-001, P33) can act on it.

Three names are re-exported rather than defined here, so that one definition serves every
layer: :class:`~ara.usage.TokenUsage` (ADR-020), the :class:`~ara.resilience.RetryPolicy` hook
and :func:`~ara.schema.strict_json_schema`. The budget governor, the evaluator and the tool
executor all need them, and ``tools`` may not import ``agent`` (Blueprint §13), so they live in
``ara`` and this module imports them. ``strict_json_schema`` in particular exists because of a
verified provider quirk — Groq rejects a strict ``json_schema`` request unless **every** object
sets ``additionalProperties: false`` (docs/API_VIABILITY.md §4) — and the tool registry publishes
its schemas through the same function.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ara.config import TaskClass
from ara.errors import LLMResponseError
from ara.resilience import NoRetryPolicy, RetryPolicy
from ara.schema import strict_json_schema
from ara.usage import TokenUsage

__all__ = [
    "LLMClient",
    "ModelResult",
    "NoRetryPolicy",
    "RetryPolicy",
    "TaskClass",
    "TextResult",
    "TokenUsage",
    "parse_json_payload",
    "strict_json_schema",
]

_ModelT = TypeVar("_ModelT", bound=BaseModel)


class TextResult(BaseModel):
    """A free-text completion plus everything needed to audit and bill it."""

    model_config = ConfigDict(frozen=True)

    text: str
    provider: str
    model: str
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: int = Field(default=0, ge=0)
    finish_reason: str | None = None
    #: Rate-limit snapshot the provider volunteered, if any (Groq always sends one).
    rate_limit: Mapping[str, str] = Field(default_factory=dict)


class ModelResult(BaseModel, Generic[_ModelT]):
    """A validated structured completion."""

    model_config = ConfigDict(frozen=True)

    value: _ModelT
    provider: str
    model: str
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: int = Field(default=0, ge=0)
    #: Raw JSON text the provider returned, kept for tracing and for citation of extractions.
    raw_text: str = ""
    rate_limit: Mapping[str, str] = Field(default_factory=dict)


class LLMClient(Protocol):
    """The single interface every LLM provider adapter implements."""

    @property
    def provider(self) -> str:
        """Return the provider identifier, e.g. ``"gemini"``."""
        ...

    async def generate(
        self,
        prompt: str,
        *,
        model: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 1024,
        timeout_s: float = 60.0,
    ) -> TextResult:
        """Return a free-text completion.

        Raises:
            ara.errors.LLMError: On any provider failure, with ``transient`` set.
        """
        ...

    async def generate_model(
        self,
        prompt: str,
        schema: type[_ModelT],
        *,
        model: str,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int = 1024,
        timeout_s: float = 60.0,
    ) -> ModelResult[_ModelT]:
        """Return a completion validated against ``schema``.

        Raises:
            ara.errors.LLMResponseError: If the payload is not valid JSON or violates the schema.
            ara.errors.LLMError: On any other provider failure.
        """
        ...

    async def aclose(self) -> None:
        """Release the underlying HTTP resources."""
        ...


def parse_json_payload(
    text: str,
    schema: type[_ModelT],
    *,
    provider: str,
    model: str,
) -> _ModelT:
    """Validate a provider's JSON text against ``schema``.

    Args:
        text: Raw response body the provider produced.
        schema: Target Pydantic model.
        provider: Provider identifier, for the error context.
        model: Model identifier, for the error context.

    Raises:
        LLMResponseError: If ``text`` is empty, is not JSON, or does not satisfy ``schema``.
            The excerpt included in the message is truncated and carries no credentials.
    """
    stripped = text.strip()
    if not stripped:
        raise LLMResponseError(
            "Provider returned an empty completion where structured output was requested.",
            provider=provider,
            model=model,
        )
    try:
        payload = json.loads(stripped)
    except json.JSONDecodeError as exc:
        raise LLMResponseError(
            f"Provider returned text that is not valid JSON: {exc.msg} at position {exc.pos}.",
            provider=provider,
            model=model,
            context={"excerpt": _excerpt(stripped)},
        ) from exc
    try:
        return schema.model_validate(payload)
    except ValidationError as exc:
        raise LLMResponseError(
            f"Provider output violates {schema.__name__}: {exc.error_count()} validation error(s).",
            provider=provider,
            model=model,
            context={"errors": _validation_summary(exc), "excerpt": _excerpt(stripped)},
        ) from exc


def _excerpt(text: str, limit: int = 200) -> str:
    """Return a short, log-safe excerpt of a provider payload."""
    collapsed = " ".join(text.split())
    return collapsed if len(collapsed) <= limit else f"{collapsed[:limit]}…"


def _validation_summary(error: ValidationError) -> Sequence[str]:
    """Summarise a validation failure as field paths plus messages, without echoing values."""
    return [
        f"{'.'.join(str(part) for part in item['loc']) or '<root>'}: {item['msg']}"
        for item in error.errors()
    ]
