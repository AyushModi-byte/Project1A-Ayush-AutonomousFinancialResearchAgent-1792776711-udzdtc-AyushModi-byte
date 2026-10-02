"""Tests for the HTTP client factory (:mod:`ara.http`) and the resilience hooks
(:mod:`ara.resilience`).

Nothing here opens a connection: ``pytest-socket`` blocks the socket, and the factory's job is to
*configure* a client rather than use one. The assertions are therefore about headers,
timeouts and limits — the three things that are compliance requirements rather than preferences.

The resilience tests exist to pin down that the defaults are **inert**. They are placeholders for
P33 and P35, and a test that passed because the placeholder quietly retried would be worse than no
test at all (CLAUDE.md §0.2).
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from ara.config import Settings
from ara.errors import ConfigError
from ara.http import (
    DEFAULT_CONNECT_TIMEOUT_S,
    DEFAULT_TIMEOUT_S,
    build_async_client,
    default_user_agent,
    sec_user_agent,
)
from ara.models.enums import BreakerState
from ara.resilience import AlwaysClosedBreaker, CircuitBreaker, NoRetryPolicy, RetryPolicy


def _pool_of(client: httpx.AsyncClient) -> Any:
    """Return the connection pool behind ``client``.

    ``httpx`` publishes no reader for a configured limit, so the test reaches through the transport.
    Isolated in one helper, since it is the only place in the suite that depends on that internal.
    """
    transport = client._transport
    return transport._pool  # type: ignore[attr-defined]


def settings(**overrides: object) -> Settings:
    """Build settings without reading the developer's ``.env`` (see tests/conftest.py)."""
    payload: dict[str, object] = {"_env_file": None}
    payload.update(overrides)
    return Settings(**payload)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- user agents
async def test_the_default_user_agent_names_the_product_and_version() -> None:
    """Providers that throttle anonymous traffic treat an identified client better."""
    agent = default_user_agent(settings())
    assert agent.startswith("ARA-1/")


def test_the_default_user_agent_carries_a_contact_address_when_configured() -> None:
    """So an operator reading their logs can reach us."""
    agent = default_user_agent(settings(SEC_CONTACT_EMAIL="ops@example.com"))
    assert "(ops@example.com)" in agent


def test_the_default_user_agent_omits_the_contact_when_unset() -> None:
    """An empty parenthesis would be worse than no contact at all."""
    assert "(" not in default_user_agent(settings())


def test_the_sec_user_agent_requires_a_contact_address() -> None:
    """SEC's access policy mandates it and serves 403 without one (API_VIABILITY §2)."""
    with pytest.raises(ConfigError):
        sec_user_agent(settings())


def test_the_sec_user_agent_is_built_from_configuration() -> None:
    """Delegated to Settings, which owns the message; asserted here so the wiring is covered."""
    agent = sec_user_agent(settings(SEC_CONTACT_EMAIL="ops@example.com"))
    assert "ops@example.com" in agent


# --------------------------------------------------------------------------- client defaults
async def test_a_client_carries_the_default_user_agent() -> None:
    """A default built from configuration cannot be forgotten at a call site."""
    async with build_async_client(settings=settings()) as client:
        assert client.headers["user-agent"].startswith("ARA-1/")


async def test_a_client_accepts_compressed_responses() -> None:
    """A 10-K body is megabytes; transferring it uncompressed wastes the timeout budget."""
    async with build_async_client(settings=settings()) as client:
        assert "gzip" in client.headers["accept-encoding"]


async def test_the_user_agent_can_be_overridden_for_sec() -> None:
    """EDGAR needs its own mandated string."""
    async with build_async_client(
        settings=settings(), user_agent="ARA-1 ops@example.com"
    ) as client:
        assert client.headers["user-agent"] == "ARA-1 ops@example.com"


async def test_an_explicit_header_wins_over_the_user_agent_argument() -> None:
    """Documented precedence, so a caller setting headers is not silently overridden."""
    async with build_async_client(
        settings=settings(), user_agent="losing", headers={"User-Agent": "winning"}
    ) as client:
        assert client.headers["user-agent"] == "winning"


async def test_headers_are_normalised_to_lower_case() -> None:
    """Otherwise ``User-Agent`` and ``user-agent`` would both be sent."""
    async with build_async_client(settings=settings(), headers={"X-Api-Key": "k"}) as client:
        assert client.headers["x-api-key"] == "k"


async def test_the_timeout_is_applied_with_a_shorter_connect_phase() -> None:
    """A handshake that has not completed in five seconds is a dead host, not a slow one."""
    async with build_async_client(settings=settings(), timeout_s=45.0) as client:
        timeout = client.timeout
        assert timeout.read == 45.0
        assert timeout.connect == DEFAULT_CONNECT_TIMEOUT_S


async def test_a_timeout_shorter_than_the_connect_default_caps_the_connect_phase() -> None:
    """A liveness probe must not wait five seconds to connect inside a one-second budget."""
    async with build_async_client(settings=settings(), timeout_s=1.0) as client:
        assert client.timeout.connect == 1.0


async def test_the_default_timeout_is_the_documented_one() -> None:
    """Long enough for an LLM completion, short enough not to eat an urgent run's SLA."""
    async with build_async_client(settings=settings()) as client:
        assert client.timeout.read == DEFAULT_TIMEOUT_S


def test_a_non_positive_timeout_is_refused() -> None:
    """``httpx`` would accept it silently, and an unbounded request can stall a whole run."""
    with pytest.raises(ConfigError, match="timeout must be positive"):
        build_async_client(settings=settings(), timeout_s=0.0)


def test_a_negative_timeout_is_refused() -> None:
    """Same contract."""
    with pytest.raises(ConfigError):
        build_async_client(settings=settings(), timeout_s=-5.0)


async def test_a_base_url_lets_callers_pass_paths() -> None:
    """So a tool names an endpoint rather than repeating a host."""
    async with build_async_client(settings=settings(), base_url="https://data.sec.gov") as client:
        assert str(client.base_url) == "https://data.sec.gov"


async def test_redirects_are_followed_by_default() -> None:
    """EDGAR and several providers redirect; not following them is an empty result."""
    async with build_async_client(settings=settings()) as client:
        assert client.follow_redirects is True


async def test_redirects_can_be_switched_off() -> None:
    """A caller checking a canonical URL needs to see the 301 itself."""
    async with build_async_client(settings=settings(), follow_redirects=False) as client:
        assert client.follow_redirects is False


async def test_the_client_is_an_async_client() -> None:
    """Every tool is async, so a sync client here would block the event loop."""
    async with build_async_client(settings=settings()) as client:
        assert isinstance(client, httpx.AsyncClient)


async def test_the_connection_pool_is_deliberately_small() -> None:
    """Free tiers rate-limit per IP; thirty sockets to one host is the fastest route to a 429.

    Reaches into the transport's pool because ``httpx`` exposes no public reader for a configured
    limit, and asserting the limit was *stored* is the only way to catch it being dropped.
    """
    async with build_async_client(settings=settings()) as default:
        pool = _pool_of(default)
        assert pool._max_connections == 10
        assert pool._max_keepalive_connections == 5
    async with build_async_client(settings=settings(), max_connections=3) as custom:
        assert _pool_of(custom)._max_connections == 3


# --------------------------------------------------------------------------- retry hook
async def test_the_placeholder_retry_policy_makes_exactly_one_attempt() -> None:
    """Inert on purpose until P33 (TD-001): nothing may claim retry behaviour it lacks."""
    attempts = 0

    async def call() -> str:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await NoRetryPolicy().run("test", call)
    assert attempts == 1


async def test_the_placeholder_retry_policy_returns_the_result() -> None:
    """The success path still has to work."""
    assert await NoRetryPolicy().run("test", _answer) == 42


async def _answer() -> int:
    """Return a fixed value, for the retry-policy success path."""
    return 42


def test_the_placeholder_satisfies_the_retry_protocol() -> None:
    """Which is what lets P33 swap it in as a constructor argument, not a code change."""
    assert isinstance(NoRetryPolicy(), RetryPolicy)


# --------------------------------------------------------------------------- breaker hook
def test_the_placeholder_breaker_never_opens() -> None:
    """Inert until P35 (TD-002): a breaker that tripped here would be fabricated recovery."""
    breaker = AlwaysClosedBreaker()
    for _ in range(50):
        breaker.record_failure("echo")
    assert breaker.allows("echo") is True
    assert breaker.state("echo") is BreakerState.CLOSED


def test_the_placeholder_breaker_still_counts() -> None:
    """The counts cost nothing and make the P35 swap observable."""
    breaker = AlwaysClosedBreaker()
    breaker.record_failure("echo")
    breaker.record_failure("echo")
    breaker.record_success("echo")
    assert breaker.failures("echo") == 2
    assert breaker.successes("echo") == 1


def test_breaker_counts_are_per_tool() -> None:
    """One dead provider must not open another tool's circuit."""
    breaker = AlwaysClosedBreaker()
    breaker.record_failure("echo")
    assert breaker.failures("other") == 0


def test_an_unseen_tool_has_no_counts() -> None:
    """A tool never called has failed zero times, not an unknown number."""
    assert AlwaysClosedBreaker().failures("never") == 0


def test_the_placeholder_satisfies_the_breaker_protocol() -> None:
    """So the executor depends on the protocol rather than on the implementation."""
    assert isinstance(AlwaysClosedBreaker(), CircuitBreaker)
