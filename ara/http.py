"""HTTP client factory: one place that decides user agents, timeouts and connection limits.

Every outbound call ARA-1 makes — LLM providers, SEC EDGAR, FMP, Tavily — goes through an
:class:`httpx.AsyncClient` built here, for three reasons that each cost us something when they are
not centralised:

* **Identification is a compliance requirement, not a courtesy.** SEC's access policy mandates a
  descriptive ``User-Agent`` carrying a contact address, and serves HTTP 403 without one
  (docs/API_VIABILITY.md §2). A default built from configuration cannot be forgotten at a call
  site the way a per-request header can.
* **A missing timeout is an unbounded hang.** ``httpx`` defaults to 5 s on every phase, which is
  too short for a 10-K download and too long for a liveness probe, so each client states its own
  budget explicitly and the tool registry overrides it per tool (Blueprint §6 "Limits/timeout").
* **Connection limits are a politeness budget.** Free tiers rate-limit per IP; opening thirty
  sockets to one host is the fastest way to a 429 even when the request rate is legal.

Nothing here opens a connection at import time, and nothing reads the environment on its own: a
caller passes :class:`~ara.config.Settings` in. That is what keeps the offline test suite honest —
``pytest-socket`` blocks the socket, but a client constructed at import would still have been
constructed.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from importlib.metadata import PackageNotFoundError, version
from typing import Final

import httpx

from ara.config import Settings
from ara.errors import ConfigError

__all__ = [
    "DEFAULT_CONNECT_TIMEOUT_S",
    "DEFAULT_TIMEOUT_S",
    "build_async_client",
    "default_user_agent",
    "request_timeouts",
    "sec_user_agent",
]

#: Default total request timeout. Long enough for an LLM completion, short enough that a hung
#: provider cannot eat an urgent run's 30-minute SLA (PRD §7). Per-tool values override it.
DEFAULT_TIMEOUT_S: Final[float] = 30.0

#: Connect timeout is separate and much shorter: a TCP handshake that has not completed in five
#: seconds is a dead host, not a slow one, and the fallback chain should start immediately.
DEFAULT_CONNECT_TIMEOUT_S: Final[float] = 5.0

#: Per-call connect and read timeouts, set by the tool executor around one attempt (P33, PRD §50).
#: Unset outside a tool call, so an LLM or SEC client keeps the timeouts it was built with.
_REQUEST_TIMEOUTS: ContextVar[tuple[float, float] | None] = ContextVar(
    "ara_request_timeouts", default=None
)


@contextmanager
def request_timeouts(connect_s: float, read_s: float) -> Iterator[None]:
    """Apply ``connect_s`` and ``read_s`` to every HTTP request made inside the block.

    A tool's timeouts are per-tool configuration (``tools/manifest.yaml``), but the tool shares one
    HTTP client with every other tool. The executor wraps each attempt in this context manager and
    the client's request hook (:func:`_apply_request_timeouts`) reads it, so the connect phase can
    fail fast (a dead host is not a slow one) while the read phase gets the tool's own allowance.

    Raises:
        ara.errors.ConfigError: If either timeout is not positive.
    """
    if connect_s <= 0 or read_s <= 0:
        raise ConfigError(
            f"HTTP timeouts must be positive, got connect={connect_s!r} read={read_s!r}.",
            context={"connect_s": connect_s, "read_s": read_s},
        )
    token = _REQUEST_TIMEOUTS.set((connect_s, read_s))
    try:
        yield
    finally:
        _REQUEST_TIMEOUTS.reset(token)


async def _apply_request_timeouts(request: httpx.Request) -> None:
    """Request hook: stamp the active per-tool connect and read timeouts onto the request."""
    active = _REQUEST_TIMEOUTS.get()
    if active is None:
        return
    connect_s, read_s = active
    current = request.extensions.get("timeout") or {}
    request.extensions["timeout"] = {
        "connect": connect_s,
        "read": read_s,
        "write": current.get("write", read_s),
        "pool": current.get("pool", connect_s),
    }


#: Simultaneous connections per client, and how many are kept warm. Deliberately small: the
#: bounded-parallel retrieval in PRD §27 fans out to at most a handful of hosts at once.
_MAX_CONNECTIONS: Final[int] = 10
_MAX_KEEPALIVE: Final[int] = 5

#: Product token for the generic User-Agent. The version is the package version and is read from
#: metadata rather than written twice.
_PRODUCT: Final[str] = "ARA-1"


def default_user_agent(settings: Settings) -> str:
    """Return the ``User-Agent`` used for ordinary (non-SEC) calls.

    Carries a contact address when one is configured. Providers that throttle anonymous traffic
    treat an identified client better, and an operator reading their logs can reach us.
    """
    contact = f" ({settings.sec_contact_email})" if settings.sec_contact_email else ""
    return f"{_PRODUCT}/{_version()}{contact}"


def sec_user_agent(settings: Settings) -> str:
    """Return the ``User-Agent`` SEC EDGAR requires.

    Raises:
        ara.errors.ConfigError: If ``SEC_CONTACT_EMAIL`` is unset. Delegated to
            :meth:`~ara.config.Settings.sec_user_agent`, which owns the message.
    """
    return settings.sec_user_agent()


def build_async_client(
    *,
    settings: Settings,
    base_url: str = "",
    timeout_s: float = DEFAULT_TIMEOUT_S,
    user_agent: str | None = None,
    headers: dict[str, str] | None = None,
    follow_redirects: bool = True,
    max_connections: int = _MAX_CONNECTIONS,
) -> httpx.AsyncClient:
    """Build an :class:`httpx.AsyncClient` with ARA-1's defaults applied.

    Args:
        settings: Configuration, used for the default ``User-Agent``.
        base_url: Optional API root, so callers pass paths rather than full URLs.
        timeout_s: Total per-request budget. Connect is capped separately at
            :data:`DEFAULT_CONNECT_TIMEOUT_S`, or at ``timeout_s`` when that is smaller.
        user_agent: Overrides the default, e.g. the SEC-mandated string.
        headers: Extra default headers. A ``user-agent`` here wins over ``user_agent``.
        follow_redirects: EDGAR and several providers redirect; the default follows them.
        max_connections: Connection-pool ceiling for this client.

    Returns:
        A client the caller owns and must close.

    Raises:
        ara.errors.ConfigError: If ``timeout_s`` is not positive. An infinite timeout is never what
            a caller meant, and ``httpx`` would accept it silently.
    """
    if timeout_s <= 0:
        raise ConfigError(
            f"HTTP timeout must be positive, got {timeout_s!r}; an unbounded request can stall a "
            "whole research run.",
            context={"timeout_s": timeout_s},
        )
    merged: dict[str, str] = {
        "user-agent": user_agent or default_user_agent(settings),
        "accept-encoding": "gzip, deflate",
    }
    merged.update({name.lower(): value for name, value in (headers or {}).items()})
    return httpx.AsyncClient(
        base_url=base_url,
        headers=merged,
        timeout=httpx.Timeout(timeout_s, connect=min(DEFAULT_CONNECT_TIMEOUT_S, timeout_s)),
        limits=httpx.Limits(
            max_connections=max_connections, max_keepalive_connections=_MAX_KEEPALIVE
        ),
        follow_redirects=follow_redirects,
        event_hooks={"request": [_apply_request_timeouts]},
    )


def _version() -> str:
    """Return the installed package version, or ``0.0.0`` when running from an unbuilt tree."""
    try:
        return version("ara1")
    except PackageNotFoundError:  # pragma: no cover - only hit outside an installed environment
        return "0.0.0"
