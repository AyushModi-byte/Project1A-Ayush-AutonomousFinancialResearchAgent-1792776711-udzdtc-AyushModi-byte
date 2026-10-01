"""Provider-agnostic LLM access for ARA-1 (ADR-002).

Public surface:

* :class:`~agent.llm.base.LLMClient` — the interface every provider adapter implements.
* :class:`~agent.llm.gemini.GeminiClient`, :class:`~agent.llm.groq.GroqClient` — the two free-tier
  adapters verified in P02 (``docs/API_VIABILITY.md`` §3 and §4).
* :class:`~agent.llm.router.LLMRouter` — task-class routing with cross-provider fall-through.
* :func:`build_default_clients` — wires adapters for whichever provider keys are configured.

Nothing in this package opens a connection at import time: HTTP clients are injected, and the
factory below is the only place that creates one.
"""

from __future__ import annotations

import httpx

from agent.llm.base import (
    LLMClient,
    ModelResult,
    NoRetryPolicy,
    RetryPolicy,
    TextResult,
    TokenUsage,
    strict_json_schema,
)
from agent.llm.gemini import GeminiClient
from agent.llm.groq import GroqClient
from agent.llm.router import LLMRouter, RoutedAttempt
from ara.config import Settings

__all__ = [
    "GeminiClient",
    "GroqClient",
    "LLMClient",
    "LLMRouter",
    "ModelResult",
    "NoRetryPolicy",
    "RetryPolicy",
    "RoutedAttempt",
    "TextResult",
    "TokenUsage",
    "build_default_clients",
    "strict_json_schema",
]

#: Providers with an adapter in P02. OpenRouter and Mistral are configuration-only
#: (``docs/API_VIABILITY.md`` §10 and §11).
_ADAPTER_PROVIDERS = ("gemini", "groq")


def build_default_clients(
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
    retry_policy: RetryPolicy | None = None,
) -> dict[str, LLMClient]:
    """Build an adapter for every configured provider that has one.

    Args:
        settings: Loaded settings; only providers with a key get an adapter.
        http_client: Shared async HTTP client. One is created when omitted, in which case the
            caller is responsible for closing the returned adapters.
        retry_policy: ERR-001 policy hook passed to each adapter.

    Returns:
        Provider identifier to adapter. Empty when no provider key is configured, which the
        router reports as a :class:`~ara.errors.ConfigError` at use time.
    """
    configured = set(settings.configured_llm_providers())
    wanted = [provider for provider in _ADAPTER_PROVIDERS if provider in configured]
    if not wanted:
        return {}
    client = http_client if http_client is not None else httpx.AsyncClient()
    clients: dict[str, LLMClient] = {}
    for provider in wanted:
        api_key = settings.llm_api_key(provider)
        if provider == "gemini":
            clients[provider] = GeminiClient(
                api_key=api_key, http_client=client, retry_policy=retry_policy
            )
        else:
            clients[provider] = GroqClient(
                api_key=api_key, http_client=client, retry_policy=retry_policy
            )
    return clients
