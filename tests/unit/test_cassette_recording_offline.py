"""Offline regression tests for cassette *recording* (``play(..., mode=RECORD)``).

P06 shipped the record path untested: its only test was ``live``-marked, so it was skipped
everywhere and nobody noticed that respx's ``pass_through`` hands back calls with **no response**,
so the recorder captured nothing and wrote empty cassettes. P07 hit this on its first recording
and fixed it by wrapping the httpx transport; these tests are what P06 should have had.

A real network is not needed. ``pytest-socket`` allows loopback, so a tiny HTTP server on
``127.0.0.1`` plays the provider — which also means the *real* ``httpx`` transport runs, including
gzip decoding and streaming, which is exactly the layer the bug lived in.
"""

from __future__ import annotations

import gzip
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest

from tests.cassettes import Cassette, CassetteMissError, CassetteMode, play

PAYLOAD = {"company": "Example Corp", "values": [1, 2, 3], "text": "café"}
LATIN1_BODY = b"Management\x92s discussion"  # a Windows-1252 apostrophe: not valid UTF-8


class Handler(BaseHTTPRequestHandler):
    """A provider with three endpoints, each exercising one recording hazard."""

    def do_GET(self) -> None:
        body, headers = self.respond()
        self.send_response(200)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def respond(self) -> tuple[bytes, dict[str, str]]:
        if self.path == "/gzip":
            raw = json.dumps(PAYLOAD).encode()
            return gzip.compress(raw), {
                "Content-Type": "application/json",
                "Content-Encoding": "gzip",
            }
        if self.path == "/latin1":
            return LATIN1_BODY, {"Content-Type": "text/html"}
        return json.dumps(PAYLOAD).encode(), {"Content-Type": "application/json"}

    def log_message(self, format: str, *args: object) -> None:
        """Stay quiet: a request log in test output is noise."""


@pytest.fixture
def server() -> Iterator[str]:
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture
def fixtures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Redirect the cassette layout at a temporary directory so nothing real is overwritten."""
    monkeypatch.setattr("tests.cassettes.cassette.fixtures_root", lambda: tmp_path)
    return tmp_path


async def test_recording_captures_a_real_response(server: str, fixtures: Path) -> None:
    """The defect: this used to write a cassette with an empty ``interactions`` list."""
    with play("demo", "plain", mode=CassetteMode.RECORD) as cassette:
        async with httpx.AsyncClient() as client:
            live = await client.get(f"{server}/plain", headers={"User-Agent": "ARA-1 test"})
    assert live.json() == PAYLOAD
    assert len(cassette.interactions) == 1
    (interaction,) = cassette.interactions
    assert interaction.status_code == 200
    assert json.loads(interaction.response_body) == PAYLOAD
    assert interaction.request_headers["user-agent"] == "ARA-1 test"
    assert cassette.path.exists()


async def test_a_gzip_response_is_stored_decoded_and_without_the_encoding_headers(
    server: str, fixtures: Path
) -> None:
    """EDGAR serves gzip. A decoded body beside ``content-encoding: gzip`` would fail on replay."""
    with play("demo", "gz", mode=CassetteMode.RECORD) as cassette:
        async with httpx.AsyncClient() as client:
            live = await client.get(f"{server}/gzip")
    assert live.json() == PAYLOAD, "the caller still receives the decoded response"
    (interaction,) = cassette.interactions
    assert json.loads(interaction.response_body) == PAYLOAD
    assert "content-encoding" not in interaction.response_headers
    assert "content-length" not in interaction.response_headers
    assert interaction.response_headers["content-type"] == "application/json"


async def test_a_recorded_gzip_cassette_replays_to_the_same_body(
    server: str, fixtures: Path
) -> None:
    with play("demo", "roundtrip", mode=CassetteMode.RECORD):
        async with httpx.AsyncClient() as client:
            live = await client.get(f"{server}/gzip")
    with play("demo", "roundtrip", mode=CassetteMode.REPLAY):
        async with httpx.AsyncClient() as client:
            replayed = await client.get(f"{server}/gzip")
    assert replayed.json() == live.json() == PAYLOAD


async def test_a_streamed_download_is_recorded_and_still_streams(
    server: str, fixtures: Path
) -> None:
    """The tool downloads filings with ``client.stream``; recording must not break that path."""
    with play("demo", "stream", mode=CassetteMode.RECORD) as cassette:
        async with (
            httpx.AsyncClient() as client,
            client.stream("GET", f"{server}/gzip") as response,
        ):
            chunks = [chunk async for chunk in response.aiter_bytes()]
    assert json.loads(b"".join(chunks)) == PAYLOAD
    assert json.loads(cassette.interactions[0].response_body) == PAYLOAD


async def test_several_requests_are_recorded_in_order(server: str, fixtures: Path) -> None:
    with play("demo", "several", mode=CassetteMode.RECORD) as cassette:
        async with httpx.AsyncClient() as client:
            await client.get(f"{server}/plain")
            await client.get(f"{server}/gzip")
    assert [i.url.rsplit("/", 1)[-1] for i in cassette.interactions] == ["plain", "gzip"]


async def test_a_body_that_is_not_valid_utf8_is_refused_rather_than_stored_lossily(
    server: str, fixtures: Path
) -> None:
    """A Windows-1252 apostrophe stored as text becomes U+FFFD, so the fixture stops being real."""
    with pytest.raises(CassetteMissError, match="not valid UTF-8"):
        await record_one(server, "lossy", "/latin1")
    assert not (fixtures / "demo" / "lossy.json").exists(), "nothing is saved from a failed record"


async def test_a_failed_recording_block_writes_no_cassette(server: str, fixtures: Path) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        await record_one(server, "crash", "/plain", then_raise=True)
    assert not (fixtures / "demo" / "crash.json").exists()


async def record_one(server: str, name: str, path: str, *, then_raise: bool = False) -> None:
    """Record a single GET, optionally failing afterwards, so ``pytest.raises`` wraps one call."""
    with play("demo", name, mode=CassetteMode.RECORD):
        async with httpx.AsyncClient() as client:
            await client.get(f"{server}{path}")
        if then_raise:
            raise RuntimeError("boom")


async def test_the_transport_is_restored_after_recording(server: str, fixtures: Path) -> None:
    """A leaked patch would make every later test record instead of run."""
    original = httpx.AsyncHTTPTransport.handle_async_request
    with play("demo", "restore", mode=CassetteMode.RECORD):
        assert httpx.AsyncHTTPTransport.handle_async_request is not original
    assert httpx.AsyncHTTPTransport.handle_async_request is original


async def test_the_saved_file_is_a_loadable_cassette(server: str, fixtures: Path) -> None:
    with play("demo", "loadable", mode=CassetteMode.RECORD):
        async with httpx.AsyncClient() as client:
            await client.get(f"{server}/plain")
    reloaded = Cassette("demo", "loadable", mode=CassetteMode.REPLAY)
    assert len(reloaded.interactions) == 1
    assert reloaded.interactions[0].url.endswith("/plain")
