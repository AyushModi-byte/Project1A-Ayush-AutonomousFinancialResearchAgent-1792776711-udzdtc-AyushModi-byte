"""Offline replay: the pooled cassettes behind one HTTP interception (P25)."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import httpx
import pytest
import yaml

from ara.errors import ConfigError
from scripts.offline_replay import (
    ReplayPool,
    _excluded,
    _is_cassette,
    load_pool,
    offline_settings,
    replay_all,
    replay_farm,
    replay_run,
)
from tests.cassettes import fixtures_root

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"


@pytest.fixture
def fixtures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty fixtures directory that the cassette engine reads instead of the repository's.

    ``Cassette`` resolves its file from the fixtures root, so the engine is redirected for the
    tests that write their own recordings; the tests that read the shipped ones do not use it.
    """
    monkeypatch.setattr("tests.cassettes.cassette.fixtures_root", lambda: tmp_path)
    return tmp_path


def write_cassette(root: Path, tool: str, name: str, interactions: list[dict[str, object]]) -> None:
    folder = root / tool
    folder.mkdir(parents=True, exist_ok=True)
    document = {"version": 1, "tool": tool, "name": name, "interactions": interactions}
    (folder / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")


def recording(url: str, body: str, status: int = 200) -> dict[str, object]:
    return {
        "method": "GET",
        "url": url,
        "status_code": status,
        "response_headers": {},
        "response_body": body,
        "request_headers": {},
        "request_body": "",
    }


# ---------------------------------------------------------------------------- the pool
def test_the_shipped_pool_holds_the_success_path_cassettes_and_not_the_failure_ones() -> None:
    names = {c.name for c in load_pool().cassettes}
    assert "MSFT" in names
    assert "fmp__MSFT__income__A" in names
    assert not [n for n in names if "badkey" in n or "ZZZZ" in n or "disallowed" in n]
    assert "unreleased" not in " ".join(names)


def test_plain_data_fixtures_are_not_cassettes(tmp_path: Path) -> None:
    plain = tmp_path / "data.json"
    plain.write_text(json.dumps({"hello": "world"}), encoding="utf-8")
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    wrong_version = tmp_path / "old.json"
    wrong_version.write_text(json.dumps({"version": 0, "interactions": []}), encoding="utf-8")
    assert not _is_cassette(plain)
    assert not _is_cassette(broken)
    assert not _is_cassette(wrong_version)
    assert not _is_cassette(tmp_path / "missing.json")


def test_a_pool_answers_in_recorded_order_and_a_recording_is_used_once(fixtures: Path) -> None:
    write_cassette(
        fixtures,
        "t",
        "a",
        [recording("https://x.test/p", "first"), recording("https://x.test/p", "second")],
    )
    pool = load_pool(fixtures)
    request = httpx.Request("GET", "https://x.test/p")
    assert pool.match(request).text == "first"
    assert pool.match(request).text == "second"
    with pytest.raises(httpx.ConnectError, match="no recorded response"):
        pool.match(request)
    assert pool.misses == ["GET https://x.test/p"]
    assert len(pool.served) == 2


def test_cassettes_are_searched_in_a_stable_order(fixtures: Path) -> None:
    write_cassette(fixtures, "t", "b", [recording("https://x.test/p", "from b")])
    write_cassette(fixtures, "t", "a", [recording("https://x.test/p", "from a")])
    assert load_pool(fixtures).match(httpx.Request("GET", "https://x.test/p")).text == "from a"


def test_excluded_cassettes_are_never_served(fixtures: Path) -> None:
    write_cassette(fixtures, "t", "x__badkey__y", [recording("https://x.test/p", "bad", 401)])
    pool = load_pool(fixtures)
    assert pool.cassettes == []
    with pytest.raises(httpx.ConnectError):
        pool.match(httpx.Request("GET", "https://x.test/p"))


def test_the_exclusion_list_is_data_and_a_broken_one_is_a_configuration_error(
    tmp_path: Path,
) -> None:
    assert "*badkey*" in _excluded(None)
    with pytest.raises(ConfigError, match="cannot read"):
        _excluded(tmp_path)
    (tmp_path / "offline_replay.yaml").write_text(yaml.safe_dump({"version": 1}), encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        _excluded(tmp_path)


def test_a_pool_query_string_is_scrubbed_before_matching(fixtures: Path) -> None:
    write_cassette(fixtures, "t", "a", [recording("https://x.test/p?apikey=%2A%2A%2A", "ok")])
    request = httpx.Request("GET", "https://x.test/p?apikey=real-looking-key")
    assert load_pool(fixtures).match(request).text == "ok"


# ---------------------------------------------------------------------------- the interception
async def test_replay_all_answers_real_httpx_calls_with_the_recordings() -> None:
    with replay_all() as pool:
        async with httpx.AsyncClient() as client:
            response = await client.get(TICKERS_URL)
            with pytest.raises(httpx.ConnectError):
                await client.get("https://unrecorded.example.test/never")
    assert response.status_code == 200
    assert response.json()["0"]["ticker"]
    assert pool.misses == ["GET https://unrecorded.example.test/never"]


def test_replay_keeps_the_hugging_face_hub_offline_and_restores_the_environment() -> None:
    os.environ.pop("HF_HUB_OFFLINE", None)
    with replay_all():
        assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert "HF_HUB_OFFLINE" not in os.environ
    os.environ["HF_HUB_OFFLINE"] = "0"
    try:
        with replay_all():
            assert os.environ["HF_HUB_OFFLINE"] == "1"
        assert os.environ["HF_HUB_OFFLINE"] == "0"
    finally:
        os.environ.pop("HF_HUB_OFFLINE", None)


def test_the_environment_is_restored_even_when_the_block_raises() -> None:
    os.environ.pop("HF_HUB_OFFLINE", None)
    with pytest.raises(RuntimeError), replay_all():
        raise RuntimeError("boom")
    assert "HF_HUB_OFFLINE" not in os.environ


# ---------------------------------------------------------------------------- settings
def test_offline_settings_have_placeholder_credentials_and_no_model_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "a-real-looking-key")
    monkeypatch.setenv("TAVILY_API_KEY", "another-real-looking-key")
    settings = offline_settings()
    assert settings.configured_llm_providers() == ()  # the environment's keys are overridden
    assert settings.tavily_api_key is None
    assert settings.sec_contact_email is not None
    assert settings.sec_contact_email.endswith(".invalid")
    assert settings.fmp_api_key is not None
    assert settings.fmp_api_key.get_secret_value().startswith("offline-replay")
    assert settings.sentiment_backend == "vader"
    assert not settings.ara_live


def test_the_recordings_directory_is_the_repositorys() -> None:
    assert fixtures_root().name == "fixtures"
    assert isinstance(load_pool(), ReplayPool)


# ---------------------------------------------------------------------------- the farm (P50)
URL = "https://x.test/p"


async def test_each_task_under_a_farm_has_its_own_pool_so_a_recording_is_not_spent_by_a_neighbour(
    fixtures: Path,
) -> None:
    write_cassette(fixtures, "t", "a", [recording(URL, "once")])

    async def fetch() -> tuple[str, ReplayPool]:
        with replay_run(fixtures) as pool:
            async with httpx.AsyncClient() as client:
                first = await client.get(URL)
            await asyncio.sleep(0)
            return first.text, pool

    with replay_farm():
        (text_a, pool_a), (text_b, pool_b) = await asyncio.gather(fetch(), fetch())
    assert (text_a, text_b) == ("once", "once")  # one shared pool would serve the recording once
    assert pool_a is not pool_b
    assert pool_a.misses == pool_b.misses == []


async def test_a_task_with_no_leased_pool_is_offline_not_served_by_a_neighbour(
    fixtures: Path,
) -> None:
    write_cassette(fixtures, "t", "a", [recording(URL, "once")])
    with replay_farm():
        async with httpx.AsyncClient() as client:
            with pytest.raises(httpx.ConnectError, match="no pool is leased"):
                await client.get(URL)


async def test_without_a_farm_replay_run_is_replay_all(fixtures: Path) -> None:
    write_cassette(fixtures, "t", "a", [recording(URL, "once")])
    with replay_run(fixtures) as pool:
        async with httpx.AsyncClient() as client:
            assert (await client.get(URL)).text == "once"
            with pytest.raises(httpx.ConnectError):
                await client.get(URL)  # spent: the same one-shot behaviour as replay_all
    assert pool.misses == ["GET https://x.test/p"]


def test_the_farm_restores_the_environment_and_the_patch() -> None:
    os.environ.pop("HF_HUB_OFFLINE", None)
    with replay_farm():
        assert os.environ["HF_HUB_OFFLINE"] == "1"
    assert "HF_HUB_OFFLINE" not in os.environ
