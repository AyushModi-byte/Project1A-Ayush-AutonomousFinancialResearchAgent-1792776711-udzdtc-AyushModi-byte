"""The test suite must not reach the network by default (CLAUDE.md §2)."""

import asyncio
import socket

import httpx
import pytest
from pytest_socket import SocketConnectBlockedError

from tests.conftest import LIVE_ENV_VAR, live_enabled

# RFC 5737 TEST-NET-3 address: an IP literal avoids depending on DNS resolution.
NON_LOCAL_ADDRESS = ("203.0.113.1", 80)

# pytest-socket warns before raising; the raise is what we assert, so the warning is expected.
expected_block_warning = pytest.mark.filterwarnings("ignore:A test tried to use socket")


@expected_block_warning
def test_raw_socket_connect_is_blocked() -> None:
    with (
        pytest.raises(SocketConnectBlockedError),
        socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock,
    ):
        sock.connect(NON_LOCAL_ADDRESS)


@expected_block_warning
def test_http_client_request_is_blocked() -> None:
    with httpx.Client(timeout=1.0) as client, pytest.raises(SocketConnectBlockedError):
        client.get(f"http://{NON_LOCAL_ADDRESS[0]}/")


async def test_asyncio_event_loop_still_works() -> None:
    """Loopback stays allowed so the asyncio event loop (socketpair on Windows) runs."""
    await asyncio.sleep(0)


def test_live_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(LIVE_ENV_VAR, raising=False)
    assert not live_enabled()
    monkeypatch.setenv(LIVE_ENV_VAR, "1")
    assert live_enabled()
