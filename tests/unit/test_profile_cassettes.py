"""The ``company_profile`` cassettes: what was recorded, and that nothing private was (P12).

The recorder (``scripts/record_profile_cassettes.py``) needs the network, so it is not run here;
these tests check what it *left behind* - the shape of each recording, that the FMP key and the
operator's contact address are absent, and that the CIKs it was given are the right companies'.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest

from scripts.record_profile_cassettes import CIKS, TICKERS
from tests.cassettes import Cassette, CassetteMode, cassette_path, fixtures_root

TOOL = "company_profile"
FMP_ENDPOINTS = ("profile", "market-capitalization", "shares-float", "key-executives")
PLACEHOLDER = "sec-contact@example.invalid"
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")


def document(name: str, tool: str = TOOL) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(cassette_path(tool, name).read_text(encoding="utf-8"))
    return loaded


def endpoint_of(url: str) -> str:
    return url.split("/stable/")[1].split("?")[0]


def test_the_cassette_set_is_exactly_the_documented_one() -> None:
    names = {p.stem for p in (fixtures_root() / TOOL).glob("*.json")}
    expected = {f"fmp_{t}" for t in TICKERS} | {f"concept_{t}" for t in TICKERS} | {"ACCV_sec"}
    assert names == expected


@pytest.mark.parametrize("ticker", TICKERS)
def test_an_fmp_cassette_holds_exactly_the_four_requests_the_adapter_makes(ticker: str) -> None:
    urls = [i["url"] for i in document(f"fmp_{ticker}")["interactions"]]
    assert sorted(endpoint_of(u) for u in urls) == sorted(FMP_ENDPOINTS)
    assert all(f"symbol={ticker}" in u for u in urls)


def test_the_recently_listed_company_recorded_what_fmp_really_answered() -> None:
    """ACCV: profile answered (200); the three coverage-limited endpoints answered HTTP 402."""
    by_endpoint = {
        endpoint_of(i["url"]): i["status_code"] for i in document("fmp_ACCV")["interactions"]
    }
    assert by_endpoint == {
        "profile": 200,
        "market-capitalization": 402,
        "shares-float": 402,
        "key-executives": 402,
    }


@pytest.mark.parametrize("ticker", ["MSFT", "AAPL", "NVDA"])
def test_established_companies_got_all_four_answers(ticker: str) -> None:
    assert {i["status_code"] for i in document(f"fmp_{ticker}")["interactions"]} == {200}


@pytest.mark.parametrize("ticker", TICKERS)
def test_the_concept_cassette_is_the_dei_share_count_for_that_ciks_company(ticker: str) -> None:
    [interaction] = document(f"concept_{ticker}")["interactions"]
    assert f"CIK{CIKS[ticker]}/dei/EntityCommonStockSharesOutstanding.json" in interaction["url"]
    assert interaction["status_code"] == (404 if ticker == "ACCV" else 200)


@pytest.mark.parametrize("ticker", ["MSFT", "AAPL", "NVDA", "ACCV"])
def test_the_given_ciks_match_what_sec_recorded_for_those_tickers(ticker: str) -> None:
    registry = document("registry", "sec_filing_search")
    body = json.loads(registry["interactions"][0]["response_body"])
    found = next(v for v in body.values() if v["ticker"] == ticker)
    assert f"{found['cik_str']:010d}" == CIKS[ticker]


def test_the_accv_submissions_cassette_is_accvs() -> None:
    [interaction] = document("ACCV_sec")["interactions"]
    assert f"CIK{CIKS['ACCV']}.json" in interaction["url"]
    assert json.loads(interaction["response_body"])["tickers"] == ["ACCV"]


def test_no_api_key_value_and_no_real_contact_address_was_recorded() -> None:
    for path in (fixtures_root() / TOOL).glob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert set(re.findall(r"apikey=([^&\"\\]*)", text)) <= {"%2A%2A%2A"}, path.name
        assert set(EMAIL.findall(text)) <= {PLACEHOLDER}, path.name


def test_every_cassette_loads_through_the_cassette_engine() -> None:
    for path in (fixtures_root() / TOOL).glob("*.json"):
        assert Cassette(TOOL, path.stem, mode=CassetteMode.REPLAY).path == path
