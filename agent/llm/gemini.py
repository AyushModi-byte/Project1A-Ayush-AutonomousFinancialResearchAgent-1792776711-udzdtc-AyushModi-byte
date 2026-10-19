"""Google Gemini adapter (docs/API_VIABILITY.md §3).

Uses the REST `generateContent` endpoint directly rather than a provider SDK: the request is three
JSON fields, and keeping httpx as the only transport means one retry policy, one timeout model and
one cassette mechanism across every external call in ARA-1 (ADR-010 declined extra provider SDKs).

Two behaviours observed live on 2026-10-01 shape this adapter:

* A model listed by ``GET /v1beta/models`` can still answer ``404 … no longer available to new
  users``. That is a permanent fact about the model, not about the request, so it is raised as a
  non-transient error and the router moves to the next candidate rather than retrying.
* The flagship Flash models answered ``503 … experiencing high demand`` on every free-tier probe.
  503 is transient, so the retry policy may retry it, but the router must be able to fall through
  to another model — which is why model selection lives in ``config/models.yaml``.
"""

from __future__ import annotations

from typing import Any, TypeVar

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
from ara.errors import LLMError, LLMResponseError

__all__ = ["GeminiClient"]

_ModelT = TypeVar("_ModelT", bound=BaseModel)

#: Size-limit keywords Gemini's schema validator counts towards a "too complex" 400 (measured on the
#: planner's schema: the nested ``maxItems`` alone is rejected, every other bound is accepted).
#: They are dropped from the request only; ``parse_json_payload`` still enforces them on the reply.
_UNSUPPORTED_BOUNDS = frozenset({"maxItems"})


def _without_bounds(node: Any) -> Any:
    """Return ``node`` (a JSON schema) without the keywords Gemini rejects as too complex."""
    if isinstance(node, dict):
        return {k: _without_bounds(v) for k, v in node.items() if k not in _UNSUPPORTED_BOUNDS}
    if isinstance(node, list):
        return [_without_bounds(v) for v in node]
    return node


#: Finish reasons that mean the answer is unusable even though the HTTP status was 200.
_BAD_FINISH_REASONS = frozenset({"SAFETY", "RECITATION", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII"})


class GeminiClient(HTTPLLMClient):
    """:class:`~agent.llm.base.LLMClient` implementation for the Gemini API.

    Args:
        api_key: Gemini API key. Held as :class:`~pydantic.SecretStr` so it cannot be printed by
            accident; it is unwrapped only when building the query string.
        http_client: Injected async HTTP client.
        retry_policy: ERR-001 policy hook (TD-001 until P33).
        base_url: Override for tests or a future API version.
    """

    def __init__(
        self,
        *,
        api_key: SecretStr,
        http_client: httpx.AsyncClient,
        retry_policy: RetryPolicy | None = None,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
    ) -> None:
        super().__init__(
            provider="gemini",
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
            system=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        payload, headers, latency_ms = await self._generate_content(
            body, model=model, timeout_s=timeout_s, operation="gemini.generate"
        )
        text, finish_reason = self._extract_text(payload, model=model)
        return TextResult(
            text=text,
            provider=self.provider,
            model=self._model_version(payload, model),
            usage=self._extract_usage(payload),
            latency_ms=latency_ms,
            finish_reason=finish_reason,
            rate_limit=self._rate_limit_snapshot(headers, ("x-ratelimit",)),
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
        """Return a completion validated against ``schema``.

        Uses ``responseMimeType: application/json`` together with ``responseJsonSchema``, which
        accepts a standard JSON Schema document (verified live on 2026-10-01).
        """
        body = self._build_body(
            prompt,
            system=system,
            temperature=temperature,
            max_output_tokens=max_output_tokens,
        )
        body["generationConfig"]["responseMimeType"] = "application/json"
        body["generationConfig"]["responseJsonSchema"] = _without_bounds(strict_json_schema(schema))
        payload, headers, latency_ms = await self._generate_content(
            body, model=model, timeout_s=timeout_s, operation="gemini.generate_model"
        )
        text, _ = self._extract_text(payload, model=model)
        value = parse_json_payload(text, schema, provider=self.provider, model=model)
        return ModelResult[_ModelT](
            value=value,
            provider=self.provider,
            model=self._model_version(payload, model),
            usage=self._extract_usage(payload),
            latency_ms=latency_ms,
            raw_text=text,
            rate_limit=self._rate_limit_snapshot(headers, ("x-ratelimit",)),
        )

    # ------------------------------------------------------------------ internals
    async def _generate_content(
        self,
        body: dict[str, Any],
        *,
        model: str,
        timeout_s: float,
        operation: str,
    ) -> tuple[dict[str, Any], httpx.Headers, int]:
        """POST to ``models/{model}:generateContent``."""
        return await self._post_json(
            f"/models/{model}:generateContent",
            body=body,
            model=model,
            timeout_s=timeout_s,
            params={"key": self._api_key.get_secret_value()},
            operation=operation,
        )

    @staticmethod
    def _build_body(
        prompt: str,
        *,
        system: str | None,
        temperature: float,
        max_output_tokens: int,
    ) -> dict[str, Any]:
        """Build the ``generateContent`` request body."""
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_output_tokens,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return body

    def _map_error(self, response: httpx.Response, *, model: str, operation: str) -> LLMError:
        """Treat 404 as a permanent statement about the model, then defer to the base mapping."""
        if response.status_code == 404:
            return LLMError(
                f"Gemini model {model!r} is not available to this key: "
                f"{self._error_detail(response)} Update config/models.yaml.",
                provider=self.provider,
                model=model,
                status_code=404,
                transient=False,
                context={"operation": operation},
            )
        return super()._map_error(response, model=model, operation=operation)

    def _extract_text(self, payload: dict[str, Any], *, model: str) -> tuple[str, str | None]:
        """Pull the completion text and finish reason out of a ``generateContent`` response.

        Raises:
            LLMResponseError: If the response carries no usable candidate, which happens when a
                safety filter blocked it or the output was truncated before any text was emitted.
        """
        candidates = payload.get("candidates")
        if not isinstance(candidates, list) or not candidates:
            block_reason = _nested_str(payload, "promptFeedback", "blockReason")
            raise LLMResponseError(
                "Gemini returned no candidates"
                + (f" (prompt blocked: {block_reason})." if block_reason else "."),
                provider=self.provider,
                model=model,
            )
        first = candidates[0]
        if not isinstance(first, dict):
            raise LLMResponseError(
                "Gemini returned a malformed candidate.", provider=self.provider, model=model
            )
        finish_reason = first.get("finishReason")
        finish = finish_reason if isinstance(finish_reason, str) else None
        parts = _nested(first, "content", "parts")
        texts = [
            part["text"]
            for part in parts or []
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        ]
        if not texts:
            raise LLMResponseError(
                f"Gemini produced no text (finishReason={finish}).",
                provider=self.provider,
                model=model,
                context={"finish_reason": finish or "unknown"},
            )
        if finish in _BAD_FINISH_REASONS:
            raise LLMResponseError(
                f"Gemini stopped for policy reasons (finishReason={finish}).",
                provider=self.provider,
                model=model,
                context={"finish_reason": finish},
            )
        return "".join(texts), finish

    @staticmethod
    def _extract_usage(payload: dict[str, Any]) -> TokenUsage:
        """Convert ``usageMetadata`` into :class:`TokenUsage`."""
        meta = payload.get("usageMetadata")
        if not isinstance(meta, dict):
            return TokenUsage()
        return TokenUsage(
            input_tokens=_as_int(meta.get("promptTokenCount")),
            output_tokens=_as_int(meta.get("candidatesTokenCount")),
            reasoning_tokens=_as_int(meta.get("thoughtsTokenCount")),
            total_tokens=_as_int(meta.get("totalTokenCount")),
        )

    @staticmethod
    def _model_version(payload: dict[str, Any], requested: str) -> str:
        """Return the model version the API actually served, falling back to what we asked for."""
        served = payload.get("modelVersion")
        return served if isinstance(served, str) and served else requested


def _nested(payload: dict[str, Any], *keys: str) -> Any:
    """Walk nested mappings, returning ``None`` as soon as the path breaks."""
    current: Any = payload
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _nested_str(payload: dict[str, Any], *keys: str) -> str | None:
    """Walk nested mappings and return the value only when it is a string."""
    value = _nested(payload, *keys)
    return value if isinstance(value, str) else None


def _as_int(value: object) -> int:
    """Coerce a provider-reported count to a non-negative int, defaulting to 0."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0
    return max(int(value), 0)
