"""Groq adapter (docs/API_VIABILITY.md §4).

Groq exposes an OpenAI-compatible ``/openai/v1/chat/completions`` endpoint. Three verified facts
drive this adapter:

* Strict ``json_schema`` requests are rejected unless every object in the schema sets
  ``additionalProperties: false``, so schemas go through
  :func:`~agent.llm.base.strict_json_schema` first.
* Rate-limit headers are present on **every** response, not only on a 429, so each call yields a
  free quota snapshot the budget governor (P05) can use instead of spending a probe request.
* The gpt-oss models bill ``completion_tokens_details.reasoning_tokens`` that never appear in the
  completion text. On a free plan capped at 8000 tokens per minute those tokens matter, so they
  are accounted separately.
"""

from __future__ import annotations

from typing import Any, Final, TypeVar

import httpx
from pydantic import BaseModel, SecretStr

from agent.llm.base import (
    ModelResult,
    RetryPolicy,
    TextResult,
    TokenUsage,
    parse_json_payload,
    strict_json_schema,
)
from agent.llm.http_client import HTTPLLMClient
from ara.errors import LLMResponseError

__all__ = ["GroqClient"]

_ModelT = TypeVar("_ModelT", bound=BaseModel)

#: Header prefixes Groq uses for its quota snapshot.
_RATE_LIMIT_PREFIXES: Final[tuple[str, ...]] = ("x-ratelimit", "retry-after")


class GroqClient(HTTPLLMClient):
    """:class:`~agent.llm.base.LLMClient` implementation for Groq Cloud.

    Args:
        api_key: Groq API key, held as :class:`~pydantic.SecretStr`.
        http_client: Injected async HTTP client.
        retry_policy: ERR-001 policy hook (TD-001 until P33).
        base_url: Override for tests.
    """

    def __init__(
        self,
        *,
        api_key: SecretStr,
        http_client: httpx.AsyncClient,
        retry_policy: RetryPolicy | None = None,
        base_url: str = "https://api.groq.com/openai/v1",
    ) -> None:
        super().__init__(
            provider="groq",
            base_url=base_url,
            http_client=http_client,
            retry_policy=retry_policy,
        )
        self._api_key = api_key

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
        """Return a free-text completion from ``model``."""
        body = self._build_body(
            prompt,
            model=model,
            system=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        payload, headers, latency_ms = await self._chat(
            body, model=model, timeout_s=timeout_s, operation="groq.generate"
        )
        text, finish_reason = self._extract_text(payload, model=model)
        return TextResult(
            text=text,
            provider=self.provider,
            model=self._served_model(payload, model),
            usage=self._extract_usage(payload),
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            rate_limit=self._rate_limit_snapshot(headers, _RATE_LIMIT_PREFIXES),
        )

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
        """Return a completion validated against ``schema``, using strict ``json_schema`` mode."""
        body = self._build_body(
            prompt,
            model=model,
            system=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        body["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": _schema_name(schema),
                "strict": True,
                "schema": strict_json_schema(schema),
            },
        }
        payload, headers, latency_ms = await self._chat(
            body, model=model, timeout_s=timeout_s, operation="groq.generate_model"
        )
        text, _ = self._extract_text(payload, model=model)
        value = parse_json_payload(text, schema, provider=self.provider, model=model)
        return ModelResult[_ModelT](
            value=value,
            provider=self.provider,
            model=self._served_model(payload, model),
            usage=self._extract_usage(payload),
            latency_ms=latency_ms,
            raw_text=text,
            rate_limit=self._rate_limit_snapshot(headers, _RATE_LIMIT_PREFIXES),
        )

    # ------------------------------------------------------------------ internals
    async def _chat(
        self,
        body: dict[str, Any],
        *,
        model: str,
        timeout_s: float,
        operation: str,
    ) -> tuple[dict[str, Any], httpx.Headers, int]:
        """POST to ``/chat/completions`` with bearer auth."""
        return await self._post_json(
            "/chat/completions",
            body=body,
            model=model,
            timeout_s=timeout_s,
            headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
            operation=operation,
        )

    @staticmethod
    def _build_body(
        prompt: str,
        *,
        model: str,
        system: str | None,
        temperature: float,
        max_output_tokens: int,
    ) -> dict[str, Any]:
        """Build the chat-completions request body."""
        messages: list[dict[str, str]] = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        return {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            # Groq follows the current OpenAI spelling; `max_tokens` is deprecated upstream.
            "max_completion_tokens": max_output_tokens,
            "stream": False,
        }

    def _extract_text(self, payload: dict[str, Any], *, model: str) -> tuple[str, str | None]:
        """Pull the message content and finish reason out of a chat-completions response.

        Raises:
            LLMResponseError: If no choice carries content, or the model refused.
        """
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMResponseError("Groq returned no choices.", provider=self.provider, model=model)
        first = choices[0]
        if not isinstance(first, dict):
            raise LLMResponseError(
                "Groq returned a malformed choice.", provider=self.provider, model=model
            )
        finish_reason = first.get("finish_reason")
        finish = finish_reason if isinstance(finish_reason, str) else None
        message = first.get("message")
        if not isinstance(message, dict):
            raise LLMResponseError(
                f"Groq choice carries no message (finish_reason={finish}).",
                provider=self.provider,
                model=model,
            )
        refusal = message.get("refusal")
        if isinstance(refusal, str) and refusal.strip():
            raise LLMResponseError(
                "Groq model refused the request.",
                provider=self.provider,
                model=model,
                context={"finish_reason": finish or "unknown"},
            )
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMResponseError(
                f"Groq returned empty content (finish_reason={finish}).",
                provider=self.provider,
                model=model,
                context={"finish_reason": finish or "unknown"},
            )
        return content, finish

    @staticmethod
    def _extract_usage(payload: dict[str, Any]) -> TokenUsage:
        """Convert the ``usage`` object into :class:`TokenUsage`, including reasoning tokens."""
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            return TokenUsage()
        details = usage.get("completion_tokens_details")
        reasoning = 0
        if isinstance(details, dict):
            reasoning = _as_int(details.get("reasoning_tokens"))
        return TokenUsage(
            input_tokens=_as_int(usage.get("prompt_tokens")),
            output_tokens=_as_int(usage.get("completion_tokens")),
            reasoning_tokens=reasoning,
            total_tokens=_as_int(usage.get("total_tokens")),
        )

    @staticmethod
    def _served_model(payload: dict[str, Any], requested: str) -> str:
        """Return the model id Groq reports having served."""
        served = payload.get("model")
        return served if isinstance(served, str) and served else requested


def _schema_name(schema: type[BaseModel]) -> str:
    """Return a schema name acceptable to the OpenAI-compatible API.

    The spec allows letters, digits, underscores and dashes, which every Python class name
    already satisfies; the length cap is applied defensively.
    """
    return schema.__name__[:64]


def _as_int(value: object) -> int:
    """Coerce a provider-reported count to a non-negative int, defaulting to 0."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return max(int(value), 0)
