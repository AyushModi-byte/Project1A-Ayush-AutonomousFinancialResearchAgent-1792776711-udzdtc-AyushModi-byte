"""Metered, error-classifying HTTP for tools that call several providers (T02, T04).

Extracted from :mod:`tools.fin_providers` in P09, when a second tool (``web_search``) needed the
same two things and a copy would have drifted:

**A guard that meters one provider.** One logical tool call can touch several providers - FMP, SEC
and Yahoo for statements; Tavily, DuckDuckGo and GDELT for search - and the executor can charge
only one (ADR-033). So each adapter asks its own :class:`ProviderGuard` before a request (refuse a
spent allowance, wait for a pacing permit) and counts it after, in *requests* and, for Tavily, in
*credits*:
Tavily bills a monthly credit pool and a request can cost more than one credit (``search_depth:
advanced`` is 2; observed 2026-10-05), so counting requests alone would let a run exhaust the
allowance while reporting budget to spare (ERROR_LOG R8).

**One status-to-error mapping.** A 429 is a transient rate limit, a 401/403 a permanent credential
problem, a 5xx a transient outage, and a credential in a query string never reaches a message.
Adapters interpret their own special cases (FMP's 402, Alpha Vantage's 200-with-a-message, Tavily's
432/433) *before* calling :meth:`ProviderHttp.check`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

import httpx

from ara.budget import BudgetGovernor
from ara.errors import (
    SchemaValidationError,
    ToolAuthError,
    ToolError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.ratelimit import ProviderRateLimiter

__all__ = ["ProviderGuard", "ProviderHttp", "redact_url"]

_SECRET_QUERY: Final = re.compile(r"(?i)(apikey|api_key|key|token)=[^&\s]+")


class ProviderGuard:
    """Meters one provider: quota check and pacing before a request, consumption after.

    Both collaborators are optional. With neither, the guard is a no-op, which is correct for a unit
    test of a parser and wrong for production - the tool's factory wires both.

    Args:
        provider: Key in ``config/budgets.yaml``.
        governor: Persisted quota counters.
        limiter: Shared per-provider pacing.
    """

    def __init__(
        self,
        provider: str,
        *,
        governor: BudgetGovernor | None = None,
        limiter: ProviderRateLimiter | None = None,
    ) -> None:
        self.provider = provider
        self._governor = governor
        self._limiter = limiter

    async def before(self, *, credits: int = 0) -> None:
        """Refuse when the allowance is spent; otherwise wait for a pacing permit.

        Args:
            credits: Credits the request is expected to cost (Tavily). Checked against the monthly
                pool *before* the request, so a spent pool is refused without a network call.

        Raises:
            ara.errors.QuotaExhaustedError: The provider's published allowance is used up.
            ara.errors.ConfigError: The provider is disabled in ``config/budgets.yaml``.
        """
        if self._governor is not None:
            self._governor.check(self.provider, credits=credits)
        if self._limiter is not None:
            await self._limiter.acquire(self.provider)

    def after(self, *, credits: int = 0) -> None:
        """Record that a request was made, whether or not it succeeded.

        Args:
            credits: Credits actually spent, when the provider reported them (Tavily's
                ``usage.credits``); otherwise the expected cost.
        """
        if self._governor is not None:
            self._governor.consume(self.provider, credits=credits)

    def mark_exhausted(self, reason: str, *, window: str = "day") -> None:
        """Remember that the provider itself said its allowance is spent."""
        if self._governor is not None:
            self._governor.mark_exhausted(self.provider, reason, window=window)


class ProviderHttp:
    """Metered requests with transport-error mapping and default status handling.

    Args:
        provider: Provider name, used in messages.
        guard: Metering for that provider.
        client: The :class:`httpx.AsyncClient` (injected so cassettes replay).
        headers: Headers sent on every request - notably the descriptive ``User-Agent``.
        tool: Tool id stamped on every raised error.
    """

    def __init__(
        self,
        provider: str,
        guard: ProviderGuard,
        client: httpx.AsyncClient,
        *,
        tool: str,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.provider = provider
        self.guard = guard
        self.tool = tool
        self._client = client
        self._headers = dict(headers or {})

    async def get(self, url: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        """Perform a metered GET and return the response (status not yet interpreted)."""
        return await self._send("GET", url, params=params)

    async def post_json(
        self,
        url: str,
        body: Mapping[str, Any],
        *,
        credits: int = 0,
        settle: bool = True,
        headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        """Perform a metered JSON POST.

        Args:
            url: Endpoint.
            body: JSON body.
            credits: The expected cost, checked against the allowance up front.
            settle: Count the request when it returns. Pass False when the caller will record the
                *actual* cost itself from the response (Tavily's ``usage.credits``) via
                :meth:`ProviderGuard.after`.
            headers: Extra headers for this request only - a bearer credential belongs here, not
                on the shared client.
        """
        return await self._send(
            "POST",
            url,
            json=dict(body),
            credits=credits,
            settle=settle,
            extra_headers=headers,
        )

    async def post_form(self, url: str, data: Mapping[str, str]) -> httpx.Response:
        """Perform a metered form-encoded POST."""
        return await self._send("POST", url, data=dict(data))

    async def _send(
        self,
        method: str,
        url: str,
        *,
        credits: int = 0,
        settle: bool = True,
        extra_headers: Mapping[str, str] | None = None,
        **kwargs: Any,
    ) -> httpx.Response:
        """Guard, send, and map transport failures to typed errors.

        Raises:
            ara.errors.ToolTimeoutError: On timeout (the request is still counted: it may have
                reached the provider).
            ara.errors.ToolUnavailableError: On a connection failure.
        """
        await self.guard.before(credits=credits)
        try:
            response = await self._client.request(
                method, url, headers={**self._headers, **(extra_headers or {})}, **kwargs
            )
        except httpx.TimeoutException as exc:
            self.guard.after(credits=credits)
            raise ToolTimeoutError(
                f"{self.provider} did not answer in time for {redact_url(url)}", tool=self.tool
            ) from exc
        except httpx.TransportError as exc:
            self.guard.after(credits=credits)
            raise ToolUnavailableError(
                f"could not reach {self.provider} for {redact_url(url)}: {type(exc).__name__}",
                tool=self.tool,
            ) from exc
        if settle:
            self.guard.after(credits=credits)
        return response

    def check(self, response: httpx.Response) -> None:
        """Raise the typed error for a non-200 response; return for 200.

        Handles only what is true of every provider; an adapter interprets its own special cases
        *before* calling this.
        """
        status = response.status_code
        if status == 200:
            return
        where = redact_url(str(response.request.url))
        retry_after = response.headers.get("retry-after", "")
        hint = float(retry_after) if retry_after.strip().isdigit() else None
        if status == 429:
            raise ToolRateLimitError(
                f"{self.provider} rate-limited the request for {where} (HTTP 429)",
                tool=self.tool,
                status_code=429,
                retry_after_s=hint,
            )
        if status in {401, 403}:
            raise ToolAuthError(
                f"{self.provider} rejected the credentials for {where} (HTTP {status})",
                tool=self.tool,
                status_code=status,
            )
        if status >= 500:
            raise ToolUnavailableError(
                f"{self.provider} returned HTTP {status} for {where}",
                tool=self.tool,
                status_code=status,
                retry_after_s=hint,
            )
        raise ToolError(
            f"unexpected HTTP {status} from {self.provider} for {where}",
            tool=self.tool,
            status_code=status,
        )

    def json(self, response: httpx.Response) -> Any:
        """Parse a JSON body, reporting a non-JSON one as a schema error (never a crash)."""
        try:
            return response.json()
        except ValueError as exc:
            raise SchemaValidationError(
                f"{self.provider} returned a non-JSON body for "
                f"{redact_url(str(response.request.url))}",
                context={"provider": self.provider},
            ) from exc


def redact_url(url: str) -> str:
    """The URL without scheme or query; a query-string credential must never reach a message."""
    return _SECRET_QUERY.sub(r"\1=***", url.split("//", 1)[-1]).split("?", 1)[0]
