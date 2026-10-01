"""Provider-agnostic LLM contracts (ADR-002, Blueprint §4).

Everything that talks to a language model in ARA-1 goes through :class:`LLMClient`. The interface
is deliberately narrow:

* :meth:`LLMClient.generate` — free text, with token accounting.
* :meth:`LLMClient.generate_model` — a validated Pydantic instance, which is how the rest of the
  system consumes model output. A model that cannot produce schema-valid JSON is useless to us,
  so this is the method the reliability harness measures.

Provider adapters translate HTTP reality into this contract and into :mod:`ara.errors`, flagging
each failure transient or permanent so the retry policy (ERR-001, P33) can act on it.

``strict_json_schema`` exists because of a verified provider quirk: Groq rejects a strict
``json_schema`` request unless **every** object sets ``additionalProperties: false``
(docs/API_VIABILITY.md §4).
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any, Generic, Protocol, TypeVar, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ara.config import TaskClass
from ara.errors import LLMResponseError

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
_T = TypeVar("_T")


class TokenUsage(BaseModel):
    """Token accounting for one provider call (OBS-004).

    ``reasoning_tokens`` is reported separately because Groq's gpt-oss models bill thinking
    tokens that never appear in the completion text, and they count against the free-tier
    tokens-per-minute budget (docs/API_VIABILITY.md §4).
    """

    model_config = ConfigDict(frozen=True)

    input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    reasoning_tokens: int = Field(default=0, ge=0)
    #: Provider-reported total. Providers disagree on whether it includes reasoning tokens, so it
    #: is stored as given rather than recomputed.
    total_tokens: int = Field(default=0, ge=0)

    @property
    def billed_tokens(self) -> int:
        """Return the token count to charge against a tokens-per-minute budget."""
        return self.total_tokens or (self.input_tokens + self.output_tokens + self.reasoning_tokens)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        """Return the element-wise sum, for aggregating usage across a node or a run."""
        return TokenUsage(
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            reasoning_tokens=self.reasoning_tokens + other.reasoning_tokens,
            total_tokens=self.total_tokens + other.total_tokens,
        )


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


@runtime_checkable
class RetryPolicy(Protocol):
    """Retry behaviour injected into adapters (ERR-001).

    P02 ships only :class:`NoRetryPolicy`. The real exponential-backoff-with-jitter policy lands
    in P33 (TD-001); adapters depend on this protocol so that swap needs no adapter change.
    """

    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call``, applying this policy's retry behaviour.

        Args:
            operation: Short label used in logs and traces, e.g. ``"gemini.generate"``.
            call: Zero-argument coroutine function performing one attempt.
        """
        ...


class NoRetryPolicy:
    """Placeholder policy: one attempt, no retry, no sleep.

    Deliberately inert so that P02 cannot accidentally claim retry behaviour it does not have
    (CLAUDE.md §0.2 forbids faking recovery). Registered as TD-001; replaced in P33.
    """

    async def run(self, operation: str, call: Callable[[], Awaitable[_T]]) -> _T:
        """Execute ``call`` exactly once and return its result."""
        del operation  # kept for interface compatibility with the P33 policy
        return await call()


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


def strict_json_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """Return a provider-safe JSON Schema for ``schema``.

    Two rewrites are applied to Pydantic's output, both driven by verified provider behaviour
    (docs/API_VIABILITY.md §4):

    * ``additionalProperties: false`` on every object. Groq returns
      ``400 … 'additionalProperties:false' must be set on every object`` without it.
    * every declared property listed in ``required``. OpenAI-compatible strict mode has no notion
      of an optional key, so a field the model may legitimately omit must be typed as nullable
      (``X | None``) rather than given a default.

    ``$defs`` and ``$ref`` are left intact: both verified providers resolve them.
    """
    document = schema.model_json_schema()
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
