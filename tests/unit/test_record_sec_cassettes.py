"""Tests for the SEC recording script (:mod:`scripts.record_sec_cassettes`) and its output.

The script itself needs the network and is run by hand, once. What *can* be checked offline — and
what matters to every later reader of the fixtures — is that the recorded files are the ones the
script promises: every scenario has a cassette, none leaks the operator's address, and the
User-Agent evidence a reviewer relies on is present.
"""

from __future__ import annotations

import json
import re

import pytest

from scripts.record_sec_cassettes import (
    PLACEHOLDER_CONTACT,
    SCENARIOS,
    TOOL,
    _record,
    redact_contact,
)
from tests.cassettes import cassette_path
from tools.sec_models import SecFilingArgs

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def test_the_contact_address_is_replaced_everywhere_it_appears() -> None:
    text = '{"user-agent": "ARA-1 me@real.org", "x": "me@real.org"}'
    redacted, count = redact_contact(text, "me@real.org")
    assert count == 2
    assert "me@real.org" not in redacted
    assert redacted.count(PLACEHOLDER_CONTACT) == 2


def test_redacting_an_absent_address_changes_nothing() -> None:
    assert redact_contact("no address here", "me@real.org") == ("no address here", 0)


def test_the_placeholder_uses_a_reserved_domain() -> None:
    """``.invalid`` can never resolve, so the placeholder cannot name a real mailbox."""
    assert PLACEHOLDER_CONTACT.endswith(".invalid")


def test_scenario_names_are_unique_and_the_registry_comes_first() -> None:
    names = [scenario.name for scenario in SCENARIOS]
    assert len(names) == len(set(names))
    assert names[0] == "registry", "the ticker file is fetched once, into its own cassette"


@pytest.mark.parametrize(
    "scenario", [s for s in SCENARIOS if s.name != "registry"], ids=lambda s: s.name
)
def test_every_scenarios_arguments_are_valid_for_the_tool(scenario: object) -> None:
    args = getattr(scenario, "args")  # noqa: B009 - the dataclass is typed in the script
    SecFilingArgs.model_validate(args)


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_every_scenario_has_a_recorded_cassette_with_traffic(scenario: object) -> None:
    path = cassette_path(TOOL, getattr(scenario, "name"))  # noqa: B009
    assert path.exists(), f"{path} is missing; run `python -m scripts.record_sec_cassettes`"
    interactions = json.loads(path.read_text(encoding="utf-8"))["interactions"]
    assert interactions, "an empty cassette means the recorder captured nothing (the P06 defect)"
    assert all(item["status_code"] == 200 for item in interactions), "only successes are recorded"


@pytest.mark.parametrize("scenario", SCENARIOS, ids=lambda s: s.name)
def test_no_recorded_request_carries_anything_but_the_placeholder_address(
    scenario: object,
) -> None:
    """The cassettes are committed; the operator's real address must not be in them."""
    path = cassette_path(TOOL, getattr(scenario, "name"))  # noqa: B009
    for item in json.loads(path.read_text(encoding="utf-8"))["interactions"]:
        for name, value in item["request_headers"].items():
            for address in EMAIL.findall(str(value)):
                assert address == PLACEHOLDER_CONTACT, f"{name} header leaked {address!r}"
        agent = item["request_headers"]["user-agent"]
        assert PLACEHOLDER_CONTACT in agent, "evidence that a descriptive User-Agent was sent"


def test_recorded_cassettes_keep_what_sec_sent_apart_from_the_two_documented_changes() -> None:
    """JSON stays JSON, and no wire-encoding header survives next to a decoded body."""
    path = cassette_path(TOOL, "AAPL_concept")
    (_, interaction) = json.loads(path.read_text(encoding="utf-8"))["interactions"]
    assert json.loads(interaction["response_body"])["tag"] == (
        "RevenueFromContractWithCustomerExcludingAssessedTax"
    )
    assert "content-encoding" not in interaction["response_headers"]


async def test_recording_refuses_to_run_without_a_contact_address() -> None:
    """SEC requires it, and so does the script: no address, no requests."""
    with pytest.raises(SystemExit, match="SEC_CONTACT_EMAIL"):
        await _record(SCENARIOS[:1], force=False)


async def test_an_existing_cassette_is_not_overwritten_without_force(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Recorded once: a second run must not quietly change what the suite replays."""
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "tests@example.com")
    before = cassette_path(TOOL, "registry").stat().st_mtime_ns
    report = await _record(SCENARIOS[:1], force=False)
    assert report[0].startswith("skip")
    assert cassette_path(TOOL, "registry").stat().st_mtime_ns == before
