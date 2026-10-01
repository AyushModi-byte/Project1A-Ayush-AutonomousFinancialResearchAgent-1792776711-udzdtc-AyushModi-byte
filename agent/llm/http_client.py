"""Shared HTTP plumbing for LLM provider adapters.

Both verified providers are plain JSON-over-HTTPS APIs, so the transport, the timing, the
exception translation and the retry-policy hook live here once. Each adapter supplies only what is
genuinely provider-specific: the request body, the response parsing and the status-to-error
mapping for codes it treats specially.

Dependency injection (CLAUDE.md §2): the :class:`httpx.AsyncClient` is always injected, never
created implicitly at import time, so tests can hand in a ``respx``-mocked transport and no code
path can open a socket by accident.
"""

from __future__ import annotations

import time
from typing import Any, Final

import httpx

from agent.llm.base import NoRetryPolicy, RetryPolicy
from ara.errors import (
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    LLMResponseError,
    LLMTimeoutError,
    LLMUnavailableError,
)

__all__ = ["HTTPLLMClient", "parse_retry_after"]

#: Status codes every provider treats the same way.
_AUTH_STATUSES: Final[frozenset[int]] = frozenset({401, 403})


def parse_retry_after(headers: httpx.Headers) -> float | None:
    """Return the ``Retry-After`` hint in seconds, when the provider sent a usable one.

    Only the delta-seconds form is honoured. The HTTP-date form is ignored rather than guessed
    at, because acting on a misparsed date would be worse than backing off on our own schedule.
    """
    raw = headers.get("retry-after")
    if raw is None:
        return None
    try:
        seconds = float(raw.strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


class HTTPLLMClient:
    """Base class for HTTP-backed :class:`~agent.llm.base.LLMClient` implementations.

    Args:
        provider: Provider identifier used in errors, traces and budget accounting.
        base_url: Provider API root.
        http_client: Injected async HTTP client. The caller owns its lifetime unless
            :meth:`aclose` is called.
        retry_policy: ERR-001 policy hook. Defaults to :class:`NoRetryPolicy` (TD-001).
    """

    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        http_client: httpx.AsyncClient,
        retry_policy: RetryPolicy | None = None,
    ) -> None:
        self._provider = provider
        self._base_url = base_url.rstrip("/")
        self._http = http_client
        self._retry_policy: RetryPolicy = retry_policy or NoRetryPolicy()

    @property
    def provider(self) -> str:
        """Return the provider identifier."""
        return self._provider

    async def aclose(self) -> None:
        """Close the injected HTTP client."""
        await self._http.aclose()

    # ------------------------------------------------------------------ transport
    async def _post_json(
        self,
        path: str,
        *,
        body: dict[str, Any],
        model: str,
        timeout_s: float,
        headers: dict[str, str] | None = None,
        params: dict[str, str] | None = None,
        operation: str,
    ) -> tuple[dict[str, Any], httpx.Headers, int]:
        """POST ``body`` and return ``(payload, response_headers, latency_ms)``.

        Raises:
            ara.errors.LLMError: Translated from the transport failure or the HTTP status, with
                ``transient`` set so the retry policy and the router can act on it.
        """

        async def attempt() -> tuple[dict[str, Any], httpx.Headers, int]:
            started = time.perf_counter()
            try:
                response = await self._http.post(
                    f"{self._base_url}{path}",
                    json=body,
                    headers=headers,
                    params=params,
                    timeout=timeout_s,
                )
            except httpx.TimeoutException as exc:
                raise LLMTimeoutError(
                    f"{self._provider} did not respond within {timeout_s:g}s.",
                    provider=self._provider,
                    model=model,
                    context={"operation": operation},
                ) from exc
            except httpx.HTTPError as exc:
                # Network-level failure: DNS, TLS, connection reset. Worth one retry.
                raise LLMUnavailableError(
                    f"{self._provider} transport error: {type(exc).__name__}.",
                    provider=self._provider,
                    model=model,
                    context={"operation": operation},
                ) from exc
            latency_ms = int((time.perf_counter() - started) * 1000)
            if response.status_code >= 400:
                raise self._map_error(response, model=model, operation=operation)
            try:
                payload = response.json()
            except ValueError as exc:
                raise LLMResponseError(
                    f"{self._provider} returned a non-JSON body with status "
                    f"{response.status_code}.",
                    provider=self._provider,
                    model=model,
                    status_code=response.status_code,
                    context={"operation": operation},
                ) from exc
            if not isinstance(payload, dict):
                raise LLMResponseError(
                    f"{self._provider} returned {type(payload).__name__} where a JSON object "
                    "was expected.",
                    provider=self._provider,
                    model=model,
                    status_code=response.status_code,
                    context={"operation": operation},
                )
            return payload, response.headers, latency_ms

        return await self._retry_policy.run(operation, attempt)

    # ------------------------------------------------------------------ error mapping
    def _map_error(self, response: httpx.Response, *, model: str, operation: str) -> LLMError:
        """Translate an error response into the right :mod:`ara.errors` type.

        Subclasses override :meth:`_error_detail` to pull the provider's own message out of the
        body, and may override this method for codes they treat specially.
        """
        status = response.status_code
        detail = self._error_detail(response)
        context: dict[str, object] = {"operation": operation}
        if status == 429:
            return LLMRateLimitError(
                f"{self._provider} rate limit or quota exceeded: {detail}",
                provider=self._provider,
                model=model,
                status_code=status,
                retry_after_s=parse_retry_after(response.headers),
                context=context,
            )
        if status in _AUTH_STATUSES:
            return LLMAuthError(
                f"{self._provider} rejected the API key ({status}): {detail} "
                "Check the key in your .env.",
                provider=self._provider,
                model=model,
                status_code=status,
                context=context,
            )
        if status >= 500:
            return LLMUnavailableError(
                f"{self._provider} is unavailable ({status}): {detail}",
                provider=self._provider,
                model=model,
                status_code=status,
                retry_after_s=parse_retry_after(response.headers),
                context=context,
            )
        # 4xx other than 401/403/429: a bad request. Retrying it unchanged cannot help.
        return LLMError(
            f"{self._provider} rejected the request ({status}): {detail}",
            provider=self._provider,
            model=model,
            status_code=status,
            transient=False,
            context=context,
        )

    def _error_detail(self, response: httpx.Response) -> str:
        """Return the provider's own error message, truncated and newline-free.

        The default handles the shape both verified providers use,
        ``{"error": {"message": ...}}``, and falls back to the raw body.
        """
        message: str | None = None
        try:
            payload = response.json()
        except ValueError:
            payload = None
        if isinstance(payload, dict):
            error = payload.get("error")
            if isinstance(error, dict):
                candidate = error.get("message")
                if isinstance(candidate, str):
                    message = candidate
            elif isinstance(error, str):
                message = error
        if message is None:
            message = response.text
        collapsed = " ".join(message.split())
        return collapsed if len(collapsed) <= 300 else f"{collapsed[:300]}…"

    @staticmethod
    def _rate_limit_snapshot(headers: httpx.Headers, prefixes: tuple[str, ...]) -> dict[str, str]:
        """Collect rate-limit headers the provider volunteered.

        Groq sends a full snapshot on every response, which the budget governor (P05) consumes to
        track remaining free-tier quota without spending an extra request.
        """
        return {
            name.lower(): value
            for name, value in headers.items()
            if name.lower().startswith(prefixes)
        }
