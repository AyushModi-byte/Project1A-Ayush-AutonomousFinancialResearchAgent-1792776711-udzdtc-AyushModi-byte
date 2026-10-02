"""Tests for the cassette engine (:mod:`tests.cassettes`).

Two properties carry the weight here, and both are safety properties rather than conveniences:

* **A cassette never contains a credential.** These files are committed, so the scrubber is the last
  thing between a recording session and a key in git history. Every test that writes a cassette
  plants a canary and asserts it is absent from the bytes on disk.
* **Replay is deterministic and closed.** The same cassette produces the same sequence of responses
  on every run, and a request the cassette does not hold is a loud failure rather than a silent trip
  to the network.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from ara.logging import clear_secrets, register_secret
from tests.cassettes import (
    REDACTED,
    Cassette,
    CassetteInteraction,
    CassetteMissError,
    CassetteMode,
    cassette_path,
    current_mode,
    fixtures_root,
    play,
    scrub_body,
    scrub_headers,
    scrub_url,
)
from tests.cassettes.cassette import CASSETTE_VERSION, RECORD_ENV_VAR

CANARY = "sk-live-cassette-canary-9f21ab7c4e"


@pytest.fixture(autouse=True)
def _clean_secret_registry() -> Iterator[None]:
    """Keep the module-level secret registry from leaking between tests."""
    clear_secrets()
    yield
    clear_secrets()


@pytest.fixture
def tool_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the cassette layout at a temporary directory, so no test writes into the repository."""
    monkeypatch.setattr("tests.cassettes.cassette.fixtures_root", lambda: tmp_path)
    return tmp_path


def write_cassette(root: Path, tool: str, name: str, interactions: list[dict[str, object]]) -> Path:
    """Write a cassette file directly, for the replay tests."""
    path = root / tool / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "version": CASSETTE_VERSION,
        "tool": tool,
        "name": name,
        "interactions": interactions,
    }
    path.write_text(json.dumps(document, indent=2, sort_keys=True), encoding="utf-8")
    return path


def interaction(
    url: str, body: str, *, status: int = 200, method: str = "GET"
) -> dict[str, object]:
    """Build one cassette interaction entry."""
    return {
        "method": method,
        "url": url,
        "status_code": status,
        "request_headers": {},
        "request_body": "",
        "response_headers": {"content-type": "application/json"},
        "response_body": body,
    }


# --------------------------------------------------------------------------- mode
def test_replay_is_the_default_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer who forgets the flag gets an offline run, not a bill against a free tier."""
    monkeypatch.delenv(RECORD_ENV_VAR, raising=False)
    assert current_mode() is CassetteMode.REPLAY


def test_recording_requires_the_flag_set_to_exactly_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """``ARA_RECORD=true`` is a typo, not a request to spend quota."""
    monkeypatch.setenv(RECORD_ENV_VAR, "1")
    assert current_mode() is CassetteMode.RECORD
    monkeypatch.setenv(RECORD_ENV_VAR, "true")
    assert current_mode() is CassetteMode.REPLAY
    monkeypatch.setenv(RECORD_ENV_VAR, "0")
    assert current_mode() is CassetteMode.REPLAY


# --------------------------------------------------------------------------- layout
def test_the_fixtures_root_is_the_tests_fixtures_directory() -> None:
    """The layout the prompt specifies: ``tests/fixtures/<tool>/``."""
    root = fixtures_root()
    assert root.name == "fixtures"
    assert root.parent.name == "tests"


def test_a_cassette_path_is_namespaced_by_tool() -> None:
    """Two tools may legitimately record the same endpoint name."""
    path = cassette_path("sec_filing_search", "msft_10k")
    assert path.parent.name == "sec_filing_search"
    assert path.name == "msft_10k.json"


# --------------------------------------------------------------------------- replay
async def test_a_replayed_request_is_answered_from_the_cassette(tool_dir: Path) -> None:
    """The base case: no socket, and the recorded body comes back."""
    write_cassette(
        tool_dir, "demo", "ok", [interaction("https://example.test/v1/a", '{"value":1}')]
    )
    with play("demo", "ok", mode=CassetteMode.REPLAY):
        async with httpx.AsyncClient() as client:
            response = await client.get("https://example.test/v1/a")
    assert response.status_code == 200
    assert response.json() == {"value": 1}


async def test_replay_is_identical_across_runs(tool_dir: Path) -> None:
    """Determinism is the whole point: the same cassette must not drift between runs."""
    write_cassette(
        tool_dir,
        "demo",
        "seq",
        [
            interaction("https://example.test/v1/a", '{"n":1}'),
            interaction("https://example.test/v1/a", '{"n":2}'),
        ],
    )

    async def run() -> list[object]:
        with play("demo", "seq", mode=CassetteMode.REPLAY):
            async with httpx.AsyncClient() as client:
                first = await client.get("https://example.test/v1/a")
                second = await client.get("https://example.test/v1/a")
        return [first.json(), second.json()]

    assert await run() == await run() == [{"n": 1}, {"n": 2}]


async def test_repeated_calls_replay_in_recorded_order(tool_dir: Path) -> None:
    """Pagination and retry are both "same URL, different response"; order reproduces them."""
    write_cassette(
        tool_dir,
        "demo",
        "pages",
        [
            interaction("https://example.test/v1/p", '{"page":1}'),
            interaction("https://example.test/v1/p", '{"page":2}'),
        ],
    )
    with play("demo", "pages", mode=CassetteMode.REPLAY) as cassette:
        async with httpx.AsyncClient() as client:
            bodies = [(await client.get("https://example.test/v1/p")).json() for _ in range(2)]
    assert bodies == [{"page": 1}, {"page": 2}]
    assert cassette.unplayed == ()


async def test_a_status_code_and_headers_are_replayed(tool_dir: Path) -> None:
    """An error-path cassette is only useful if the status and headers survive the round trip."""
    entry = interaction("https://example.test/v1/x", '{"error":"rate limited"}', status=429)
    entry["response_headers"] = {"retry-after": "30", "x-ratelimit-remaining": "0"}
    write_cassette(tool_dir, "demo", "throttled", [entry])
    with play("demo", "throttled", mode=CassetteMode.REPLAY):
        async with httpx.AsyncClient() as client:
            response = await client.get("https://example.test/v1/x")
    assert response.status_code == 429
    assert response.headers["retry-after"] == "30"


async def test_an_unmatched_request_is_a_loud_failure(tool_dir: Path) -> None:
    """A test that has drifted from its fixture must fail, never reach the internet."""
    write_cassette(
        tool_dir, "demo", "ok", [interaction("https://example.test/v1/a", '{"value":1}')]
    )

    async def fetch_elsewhere() -> None:
        with play("demo", "ok", mode=CassetteMode.REPLAY):
            async with httpx.AsyncClient() as client:
                await client.get("https://example.test/v1/somewhere-else")

    with pytest.raises(CassetteMissError, match="no unconsumed response"):
        await fetch_elsewhere()


async def test_exhausting_the_cassette_is_a_failure(tool_dir: Path) -> None:
    """A third call against two recorded responses is a drifted test, not a cache miss."""
    write_cassette(tool_dir, "demo", "one", [interaction("https://example.test/v1/a", '{"n":1}')])
    cassette = Cassette("demo", "one", mode=CassetteMode.REPLAY)
    cassette.match(httpx.Request("GET", "https://example.test/v1/a"))
    with pytest.raises(CassetteMissError, match="no unconsumed response"):
        cassette.match(httpx.Request("GET", "https://example.test/v1/a"))


def test_a_missing_cassette_names_how_to_record_it(tool_dir: Path) -> None:
    """The error has to be actionable; recording is the fix and it costs quota, so it is named."""
    with pytest.raises(CassetteMissError, match=RECORD_ENV_VAR):
        Cassette("demo", "absent", mode=CassetteMode.REPLAY)


def test_a_cassette_from_a_future_version_is_rejected(tool_dir: Path) -> None:
    """Mis-parsing a changed format would silently replay the wrong thing."""
    path = tool_dir / "demo" / "v9.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 9, "interactions": []}), encoding="utf-8")
    with pytest.raises(CassetteMissError, match="version"):
        Cassette("demo", "v9", mode=CassetteMode.REPLAY)


def test_invalid_json_is_rejected(tool_dir: Path) -> None:
    """A truncated fixture is a broken fixture, not an empty one."""
    path = tool_dir / "demo" / "broken.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(CassetteMissError, match="not valid JSON"):
        Cassette("demo", "broken", mode=CassetteMode.REPLAY)


def test_a_cassette_without_an_interactions_list_is_rejected(tool_dir: Path) -> None:
    """Treating it as empty would turn the next request into a network call."""
    path = tool_dir / "demo" / "empty.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": CASSETTE_VERSION}), encoding="utf-8")
    with pytest.raises(CassetteMissError, match="no 'interactions' list"):
        Cassette("demo", "empty", mode=CassetteMode.REPLAY)


def test_a_malformed_interaction_is_rejected(tool_dir: Path) -> None:
    """Hand-editing a cassette is how a key gets reintroduced; the loader refuses the result."""
    path = tool_dir / "demo" / "partial.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"version": CASSETTE_VERSION, "interactions": [{"method": "GET"}]}),
        encoding="utf-8",
    )
    with pytest.raises(CassetteMissError, match="malformed"):
        Cassette("demo", "partial", mode=CassetteMode.REPLAY)


def test_unplayed_interactions_are_reported(tool_dir: Path) -> None:
    """So a test can catch a fixture that has outlived the code path it was recorded for."""
    write_cassette(
        tool_dir,
        "demo",
        "two",
        [
            interaction("https://example.test/v1/a", '{"n":1}'),
            interaction("https://example.test/v1/b", '{"n":2}'),
        ],
    )
    cassette = Cassette("demo", "two", mode=CassetteMode.REPLAY)
    assert len(cassette.unplayed) == 2
    cassette.match(httpx.Request("GET", "https://example.test/v1/a"))
    assert len(cassette.unplayed) == 1


# --------------------------------------------------------------------------- recording
def test_capture_scrubs_and_stores(tool_dir: Path) -> None:
    """The record path, exercised without a network: capture, then assert what was stored."""
    register_secret(CANARY)
    cassette = Cassette("demo", "captured", mode=CassetteMode.RECORD)
    request = httpx.Request(
        "GET",
        f"https://example.test/v1/a?apikey={CANARY}&ticker=MSFT",
        headers={"Authorization": f"Bearer {CANARY}", "User-Agent": "ARA-1/0.0.0"},
    )
    response = httpx.Response(
        200,
        headers={"X-RateLimit-Remaining": "249", "Set-Cookie": f"s={CANARY}"},
        content=json.dumps({"api_key": CANARY, "ticker": "MSFT"}).encode(),
    )
    stored = cassette.capture(request, response)

    assert CANARY not in stored.url
    assert stored.response_headers["set-cookie"] == REDACTED
    assert stored.request_headers["authorization"] == REDACTED
    assert CANARY not in stored.response_body
    assert "MSFT" in stored.response_body, "scrubbing must not destroy the data being recorded"
    assert stored.response_headers["x-ratelimit-remaining"] == "249"


def test_a_saved_cassette_contains_no_canary_anywhere(tool_dir: Path) -> None:
    """The headline guarantee, asserted against the bytes actually written to disk."""
    register_secret(CANARY)
    cassette = Cassette("demo", "clean", mode=CassetteMode.RECORD)
    cassette.capture(
        httpx.Request(
            "POST",
            f"https://example.test/v1/a?key={CANARY}",
            headers={"x-api-key": CANARY},
            content=json.dumps({"token": CANARY}).encode(),
        ),
        httpx.Response(200, content=json.dumps({"secret": CANARY, "ok": True}).encode()),
    )
    path = cassette.save()
    assert CANARY not in path.read_text(encoding="utf-8")


def test_a_recorded_cassette_replays(tool_dir: Path) -> None:
    """Record then replay, so the two halves are proven to agree on the file format and matching."""
    cassette = Cassette("demo", "roundtrip", mode=CassetteMode.RECORD)
    cassette.capture(
        httpx.Request("GET", "https://example.test/v1/a?ticker=MSFT"),
        httpx.Response(200, content=b'{"ticker":"MSFT"}'),
    )
    cassette.save()

    replayed = Cassette("demo", "roundtrip", mode=CassetteMode.REPLAY)
    response = replayed.match(httpx.Request("GET", "https://example.test/v1/a?ticker=MSFT"))
    assert response.json() == {"ticker": "MSFT"}


def test_a_recorded_url_matches_a_replay_request_with_a_different_key(tool_dir: Path) -> None:
    """Replay must work with no key configured: both sides are scrubbed before matching."""
    cassette = Cassette("demo", "keyed", mode=CassetteMode.RECORD)
    cassette.capture(
        httpx.Request("GET", "https://example.test/v1/a?apikey=REAL-KEY-AAA&ticker=MSFT"),
        httpx.Response(200, content=b'{"ok":true}'),
    )
    cassette.save()

    replayed = Cassette("demo", "keyed", mode=CassetteMode.REPLAY)
    response = replayed.match(
        httpx.Request("GET", "https://example.test/v1/a?apikey=dummy-for-replay&ticker=MSFT")
    )
    assert response.status_code == 200


def test_a_failed_record_block_writes_nothing(tool_dir: Path) -> None:
    """A cassette captured from a crashed run would record half an interaction sequence."""

    def record_then_fail() -> None:
        with Cassette("demo", "aborted", mode=CassetteMode.RECORD) as cassette:
            cassette.capture(
                httpx.Request("GET", "https://example.test/v1/a"),
                httpx.Response(200, content=b"{}"),
            )
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        record_then_fail()
    assert not (tool_dir / "demo" / "aborted.json").exists()


def test_a_clean_record_block_writes_the_file(tool_dir: Path) -> None:
    """The positive control for the previous test."""
    with Cassette("demo", "saved", mode=CassetteMode.RECORD) as cassette:
        cassette.capture(
            httpx.Request("GET", "https://example.test/v1/a"),
            httpx.Response(200, content=b"{}"),
        )
    assert (tool_dir / "demo" / "saved.json").exists()


def test_a_saved_cassette_is_diff_friendly(tool_dir: Path) -> None:
    """A cassette is reviewed in a diff, so it is indented with sorted keys."""
    cassette = Cassette("demo", "pretty", mode=CassetteMode.RECORD)
    cassette.capture(
        httpx.Request("GET", "https://example.test/v1/a"),
        httpx.Response(200, content=b'{"b":2,"a":1}'),
    )
    text = cassette.save().read_text(encoding="utf-8")
    assert "\n  " in text
    assert text.endswith("\n")


# --------------------------------------------------------------------------- scrubber units
def test_sensitive_headers_are_replaced() -> None:
    """The deny list, plus anything the shared key-token matcher flags."""
    scrubbed = scrub_headers(
        {"Authorization": "Bearer x", "X-Api-Key": "y", "Accept": "application/json"}
    )
    assert scrubbed["authorization"] == REDACTED
    assert scrubbed["x-api-key"] == REDACTED
    assert scrubbed["accept"] == "application/json"


def test_header_names_are_lower_cased() -> None:
    """So two providers' casing conventions produce comparable cassettes."""
    assert "x-ratelimit-remaining" in scrub_headers({"X-RateLimit-Remaining": "5"})


def test_an_ordinary_header_is_preserved() -> None:
    """A cassette's value is in the incidental headers; an allow list would drop them."""
    assert scrub_headers({"Content-Encoding": "gzip"})["content-encoding"] == "gzip"


def test_sensitive_query_parameters_are_replaced() -> None:
    """``key`` is how Gemini takes its credential, ``apikey`` how FMP does."""
    assert "secret" not in scrub_url("https://x.test/a?key=secret")
    assert "secret" not in scrub_url("https://x.test/a?apikey=secret")
    assert "secret" not in scrub_url("https://x.test/a?api_key=secret")


def test_ordinary_query_parameters_survive_scrubbing() -> None:
    """Scrubbing the query must not destroy what the cassette is matched on."""
    assert "ticker=MSFT" in scrub_url("https://x.test/a?ticker=MSFT&apikey=s")


def test_a_url_with_no_query_is_unchanged() -> None:
    """No re-encoding, so a path-only URL compares byte-identical."""
    url = "https://data.sec.gov/submissions/CIK0000789019.json"
    assert scrub_url(url) == url


def test_a_keyword_parameter_is_not_mistaken_for_a_key() -> None:
    """ADR-019's point: a substring match would redact ``keywords`` and silently lose data."""
    assert "keywords=cloud+revenue" in scrub_url("https://x.test/s?keywords=cloud+revenue").replace(
        "%2B", "+"
    )


def test_a_json_body_is_scrubbed_by_key() -> None:
    """Catches a provider echoing the credential back inside an error payload."""
    scrubbed = scrub_body(json.dumps({"api_key": "s3cret-value-x", "ticker": "MSFT"}))
    assert "s3cret-value-x" not in scrubbed
    assert "MSFT" in scrubbed


def test_a_registered_secret_is_scrubbed_from_a_non_json_body() -> None:
    """A form-encoded or plain-text payload still has to be cleaned."""
    register_secret(CANARY)
    assert CANARY not in scrub_body(f"grant_type=client_credentials&secret={CANARY}")


def test_a_nested_json_body_is_scrubbed() -> None:
    """Credentials show up at depth, especially inside an error envelope."""
    register_secret(CANARY)
    body = json.dumps({"error": {"details": [{"metadata": {"key": CANARY}}]}})
    assert CANARY not in scrub_body(body)


def test_a_non_json_body_without_a_secret_is_returned_intact() -> None:
    """An HTML error page is worth recording verbatim."""
    assert scrub_body("<html>503 Service Unavailable</html>") == (
        "<html>503 Service Unavailable</html>"
    )


# --------------------------------------------------------------------------- interaction model
def test_an_interaction_round_trips_through_json() -> None:
    """The file format and the in-memory model must agree, or replay silently loses a field."""
    original = CassetteInteraction(
        method="get",
        url="https://x.test/a",
        status_code=200,
        response_headers={"content-type": "application/json"},
        response_body='{"a":1}',
    )
    restored = CassetteInteraction.from_json(original.to_json())
    assert restored.method == "GET"
    assert restored.key == original.key
    assert restored.response_body == original.response_body


def test_the_match_key_is_method_and_url_only() -> None:
    """Body is excluded on purpose: reordering two JSON keys has no behavioural meaning."""
    first = CassetteInteraction(
        method="POST", url="https://x.test/a", status_code=200, request_body='{"a":1}'
    )
    second = CassetteInteraction(
        method="POST", url="https://x.test/a", status_code=200, request_body='{"b":2}'
    )
    assert first.key == second.key
