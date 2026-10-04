"""Tests for the financial-data recording script and the cassettes it produced.

The script needs the network and runs by hand, once. What can be checked offline - and matters to
every later reader of the fixtures - is that each scenario has a cassette with real traffic in it,
that no credential or personal address reached the committed files, and that the script will not
quietly overwrite a recording.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from scripts.record_fin_cassettes import SCENARIOS, TOOL, Scenario, _record
from scripts.record_sec_cassettes import PLACEHOLDER_CONTACT
from tests.cassettes import cassette_path
from tools.fin_models import FinancialDataArgs

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def interactions(scenario: Scenario) -> list[dict[str, Any]]:
    document = json.loads(cassette_path(TOOL, scenario.name).read_text(encoding="utf-8"))
    items: list[dict[str, Any]] = document["interactions"]
    return items


def test_scenario_names_are_unique() -> None:
    names = [s.name for s in SCENARIOS]
    assert len(names) == len(set(names))


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_every_scenarios_arguments_are_valid_for_the_tool(scenario: Scenario) -> None:
    FinancialDataArgs.model_validate(scenario.args)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_every_scenario_has_a_cassette_with_real_traffic(scenario: Scenario) -> None:
    path = cassette_path(TOOL, scenario.name)
    assert path.exists(), f"{path} is missing; run `python -m scripts.record_fin_cassettes`"
    assert interactions(scenario), "an empty cassette means nothing was captured"


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_a_failure_scenario_records_a_failure_and_the_others_record_successes(
    scenario: Scenario,
) -> None:
    statuses = {item["status_code"] for item in interactions(scenario)}
    if scenario.name in {"fmp__ZZZZ__income__A", "fmp__badkey__MSFT__income__A"}:
        assert statuses <= {401, 402}
    else:
        assert statuses == {200}, "yahoo and alphavantage report their failures inside a 200"


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_no_credential_or_personal_address_reached_the_recorded_files(scenario: Scenario) -> None:
    for item in interactions(scenario):
        query = item["url"].partition("?")[2]
        assert "apikey=%2A%2A%2A" in query or "apikey" not in query, item["url"]
        for name, value in item["request_headers"].items():
            for address in EMAIL.findall(str(value)):
                assert address == PLACEHOLDER_CONTACT, f"{name} header leaked {address!r}"
        assert PLACEHOLDER_CONTACT in item["request_headers"]["user-agent"]


def test_the_recorded_requests_use_the_honest_user_agent_on_yahoo() -> None:
    """Yahoo answered an honest agent and throttled a generic one; this proves the former."""
    scenario = next(s for s in SCENARIOS if s.name == "yahoo__MSFT__income__A")
    (item,) = interactions(scenario)
    assert item["request_headers"]["user-agent"].startswith("ARA-1/")
    assert "period2=2524608000" in item["url"], "the 2050 window; a 2100 one returns an empty 200"


def test_the_demo_keys_refusal_is_recorded_as_the_provider_sent_it() -> None:
    scenario = next(s for s in SCENARIOS if s.name == "alphavantage__MSFT__demo")
    (item,) = interactions(scenario)
    assert "demo" in json.loads(item["response_body"])["Information"].lower()


def test_fmps_real_402_for_an_unknown_symbol_is_what_the_adapter_was_built_against() -> None:
    scenario = next(s for s in SCENARIOS if s.name == "fmp__ZZZZ__income__A")
    (item,) = interactions(scenario)
    assert item["status_code"] == 402
    assert "'symbol'" in item["response_body"]


async def test_an_existing_cassette_is_not_overwritten_without_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recorded once: a second run must not quietly change what the suite replays."""
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "tests@example.com")
    before = cassette_path(TOOL, SCENARIOS[0].name).stat().st_mtime_ns
    report = await _record(SCENARIOS[:1], force=False)
    assert report[0].startswith("skip")
    assert cassette_path(TOOL, SCENARIOS[0].name).stat().st_mtime_ns == before


async def test_recording_refuses_to_run_without_a_contact_address() -> None:
    with pytest.raises(SystemExit, match="SEC_CONTACT_EMAIL"):
        await _record(SCENARIOS[:1], force=False)
