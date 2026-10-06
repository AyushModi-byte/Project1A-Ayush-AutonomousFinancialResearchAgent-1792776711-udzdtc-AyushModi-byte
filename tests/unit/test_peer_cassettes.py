"""The ``peer_comparison`` cassettes: what was recorded, and that nothing private was (P13).

The recorder (``scripts/record_peer_cassettes.py``) needs the network, so it is not run here;
these tests check what it *left behind*: each recording's contents, no API key and no real
contact address, and that it holds only what earlier cassettes lacked.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from scripts.record_peer_cassettes import SCENARIOS
from tests.cassettes import Cassette, CassetteMode, cassette_path, fixtures_root

TOOL = "peer_comparison"
PLACEHOLDER = "sec-contact@example.invalid"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def interactions(name: str) -> list[dict[str, Any]]:
    document = json.loads(cassette_path(TOOL, name).read_text(encoding="utf-8"))
    return list(document["interactions"])


def urls(name: str) -> list[str]:
    return [i["url"] for i in interactions(name)]


def test_there_is_one_cassette_per_recorder_scenario_and_nothing_else() -> None:
    names = {p.stem for p in (fixtures_root() / TOOL).glob("*.json")}
    assert names == set(SCENARIOS)


def test_the_selection_recording_holds_fmps_lists_and_the_sec_records_nobody_had() -> None:
    found = urls("selection_MSFT")
    assert sum("/stable/stock-peers?symbol=MSFT" in u for u in found) == 1
    assert sum("/stable/market-capitalization-batch?" in u for u in found) == 1
    sec = [u for u in found if "data.sec.gov/submissions/CIK" in u]
    # nine candidates; Apple's and NVIDIA's submissions are P07's recordings, not duplicated here
    assert len(sec) == 7
    assert len(set(sec)) == 7


def test_fmps_free_batch_answered_for_only_a_few_symbols_and_that_was_recorded() -> None:
    batch = next(
        i for i in interactions("selection_MSFT") if "market-capitalization-batch" in i["url"]
    )
    answered = {row["symbol"] for row in json.loads(batch["response_body"])}
    peers = next(i for i in interactions("selection_MSFT") if "stock-peers" in i["url"])
    listed = {row["symbol"] for row in json.loads(peers["response_body"])}
    assert answered < listed
    assert {"GOOGL", "AAPL", "NVDA"} <= answered
    assert all(
        "mktCap" in row for row in json.loads(peers["response_body"])
    )  # the peer list covers all


def test_the_matrix_recording_is_the_three_companies_statements_and_the_peers_caps() -> None:
    found = urls("matrix_MSFT")
    for ticker in ("MSFT", "GOOGL", "AAPL"):
        assert any(f"income-statement?symbol={ticker}&period=annual&limit=2" in u for u in found)
        assert any(f"ratios?symbol={ticker}&period=annual&limit=2" in u for u in found)
    assert any("market-capitalization-batch?symbols=GOOGL%2CAAPL" in u for u in found)
    assert all(i["status_code"] == 200 for i in interactions("matrix_MSFT"))


def test_the_segment_recording_holds_only_the_two_10ks_p07_did_not_record() -> None:
    found = urls("segment_cloud")
    docs = [u for u in found if u.endswith(".htm")]
    assert len(docs) == 2
    assert any("amzn-" in u for u in docs)
    assert any("goog-" in u for u in docs)
    assert not any(
        "msft-" in u for u in found
    )  # Microsoft's 10-K is T01's recording, not duplicated


def test_the_recorder_does_not_duplicate_requests_earlier_cassettes_hold() -> None:
    earlier: set[tuple[str, str]] = set()
    for tool in ("sec_filing_search", "company_profile", "financial_data_api"):
        for path in (fixtures_root() / tool).glob("*.json"):
            earlier.update(
                (i["method"], i["url"])
                for i in json.loads(path.read_text(encoding="utf-8"))["interactions"]
            )
    for name in SCENARIOS:
        for i in interactions(name):
            assert (i["method"], i["url"]) not in earlier, (name, i["url"])


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_no_api_key_value_and_no_real_contact_address_was_recorded(name: str) -> None:
    text = cassette_path(TOOL, name).read_text(encoding="utf-8")
    assert set(re.findall(r"apikey=([^&\"\\]*)", text)) <= {"%2A%2A%2A"}
    assert set(EMAIL.findall(text)) <= {PLACEHOLDER}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_cassette_loads_through_the_cassette_engine(name: str) -> None:
    assert Cassette(TOOL, name, mode=CassetteMode.REPLAY).path == cassette_path(TOOL, name)
