"""The FMP profile adapter: parsing, and every way FMP can refuse (P12).

Response bodies here are **synthetic** (CLAUDE.md 0.2 permits them under ``tests/``) shaped like the
real ones recorded on 2026-10-06 (``tests/fixtures/company_profile/fmp_*.json``, replayed by the
component tests). Synthetic is the only way to make FMP misbehave on demand - a quota error, a
schema change - and what is asserted is how the adapter classifies each.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import httpx
import pytest
import respx
from pydantic import SecretStr

from ara.config import Settings
from ara.errors import (
    ConfigError,
    EntityNotFoundError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
    ToolUnavailableError,
)
from tests.fixtures.tools import FakeClock
from tools.profile_fmp import BASE_URL, TOOL_NAME, FmpProfileAdapter
from tools.provider_http import ProviderGuard, ProviderHttp

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
PROFILE = {
    "symbol": "ACME",
    "price": 10.5,
    "marketCap": 1_050_000_000,
    "companyName": "Acme Corporation",
    "currency": "USD",
    "cik": "0000000042",
    "exchange": "NASDAQ",
    "industry": "Widgets",
    "sector": "Industrials",
    "description": "Acme makes widgets.",
    "fullTimeEmployees": "1234",
    "ipoDate": "1999-04-01",
    "address": "1 Road",
    "city": "Springfield",
    "state": "IL",
    "zip": "62701",
    "country": "US",
}
MARKET_CAP = [{"symbol": "ACME", "date": "2026-10-05", "marketCap": 1_049_000_000}]
SHARES = [
    {
        "symbol": "ACME",
        "date": "2026-10-05 02:04:05",
        "outstandingShares": 100_000_000,
        "source": "https://www.sec.gov/Archives/edgar/data/42/acme.htm",
    }
]
EXECS = [
    {"name": "Ann Alpha", "title": "Chief Executive Officer", "active": True},
    {"name": "Old Timer", "title": "Chief Financial Officer", "active": False},
    {"name": "", "title": "No Name", "active": True},
    {"name": "No Title", "title": None, "active": True},
]


def settings(key: bool = True) -> Settings:
    return Settings(
        sec_contact_email="ara1-tests@example.com",
        fmp_api_key=SecretStr("k") if key else None,
    )


def adapter(*, key: bool = True) -> FmpProfileAdapter:
    http = ProviderHttp(
        "fmp", ProviderGuard("fmp"), httpx.AsyncClient(), tool=TOOL_NAME, headers={}
    )
    return FmpProfileAdapter(http, settings(key), clock=FakeClock(NOW))


def serve(endpoint: str, response: httpx.Response) -> None:
    respx.get(f"{BASE_URL}/{endpoint}").mock(return_value=response)


def ok(body: Any) -> httpx.Response:
    return httpx.Response(200, json=body)


def serve_all(**overrides: httpx.Response) -> None:
    defaults = {
        "profile": ok([PROFILE]),
        "market-capitalization": ok(MARKET_CAP),
        "shares-float": ok(SHARES),
        "key-executives": ok(EXECS),
    }
    defaults.update(overrides)
    for endpoint, response in defaults.items():
        serve(endpoint, response)


# ===================================================================================== parsing
@respx.mock
async def test_the_four_endpoints_combine_into_one_profile() -> None:
    serve_all()
    p = await adapter().fetch("ACME")
    assert (p.name, p.cik, p.exchange, p.sector, p.industry) == (
        "Acme Corporation",
        "0000000042",
        "NASDAQ",
        "Industrials",
        "Widgets",
    )
    assert p.employees == 1234
    assert p.ipo_date == date(1999, 4, 1)
    assert (p.street, p.city, p.state, p.postal_code, p.country) == (
        "1 Road",
        "Springfield",
        "IL",
        "62701",
        "US",
    )
    assert p.retrieved_at == NOW
    assert p.price == 10.5
    assert p.currency == "USD"


@respx.mock
async def test_the_dated_market_cap_replaces_the_profiles_undated_one() -> None:
    serve_all()
    p = await adapter().fetch("ACME")
    assert p.market_cap == 1_049_000_000
    assert p.market_cap_date == date(2026, 10, 5)


@respx.mock
async def test_shares_carry_their_date_and_the_filing_fmp_cites() -> None:
    serve_all()
    p = await adapter().fetch("ACME")
    assert p.outstanding_shares == 100_000_000
    assert p.shares_date == date(2026, 10, 5)
    assert p.shares_source_url == "https://www.sec.gov/Archives/edgar/data/42/acme.htm"


@respx.mock
async def test_executives_without_a_name_or_title_are_skipped_and_inactive_ones_flagged() -> None:
    serve_all()
    p = await adapter().fetch("ACME")
    assert [(e.name, e.active) for e in p.executives] == [("Ann Alpha", True), ("Old Timer", False)]


@respx.mock
async def test_a_short_cik_is_zero_padded_and_a_non_numeric_one_is_dropped() -> None:
    serve_all(profile=ok([{**PROFILE, "cik": "42"}]))
    assert (await adapter().fetch("ACME")).cik == "0000000042"
    serve_all(profile=ok([{**PROFILE, "cik": "N/A"}]))
    assert (await adapter().fetch("ACME")).cik is None


@respx.mock
async def test_unusable_numbers_become_absent_never_zero() -> None:
    row = {**PROFILE, "marketCap": "n/a", "price": -3, "fullTimeEmployees": "", "ipoDate": "soon"}
    serve_all(profile=ok([row]), **{"market-capitalization": ok([])})
    p = await adapter().fetch("ACME")
    assert p.market_cap is None
    assert p.price is None
    assert p.employees is None
    assert p.ipo_date is None


@respx.mock
async def test_the_api_key_is_sent_but_never_stored_on_the_result() -> None:
    serve_all()
    p = await adapter().fetch("ACME")
    sent = list(respx.calls)
    assert sent
    assert all(c.request.url.params["apikey"] == "k" for c in sent)
    assert "apikey" not in p.url
    assert p.url != "k"


# ================================================================================ the profile
@respx.mock
async def test_an_unknown_symbol_is_an_empty_list_and_entity_not_found() -> None:
    serve_all(profile=ok([]))
    with pytest.raises(EntityNotFoundError, match="no profile"):
        await adapter().fetch("NOPE")


@respx.mock
async def test_a_402_naming_the_symbol_is_entity_not_found() -> None:
    body = "Premium Query Parameter: 'symbol' is not available under your current subscription"
    serve_all(profile=httpx.Response(402, text=body))
    with pytest.raises(EntityNotFoundError, match="unknown, non-US, or premium-only"):
        await adapter().fetch("NOPE")


@respx.mock
async def test_any_other_402_is_an_auth_error_not_a_missing_company() -> None:
    serve_all(profile=httpx.Response(402, text="Restricted Endpoint"))
    with pytest.raises(ToolAuthError):
        await adapter().fetch("ACME")


@respx.mock
@pytest.mark.parametrize(
    "response",
    [httpx.Response(429, text="slow down"), httpx.Response(200, text="Limit Reach for this key")],
)
async def test_a_daily_limit_is_quota_exhausted_and_marks_the_provider_spent(
    response: httpx.Response,
) -> None:
    serve_all(profile=response)
    with pytest.raises(QuotaExhaustedError, match="250 requests/day"):
        await adapter().fetch("ACME")


@respx.mock
async def test_a_server_error_is_unavailable() -> None:
    serve_all(profile=httpx.Response(503))
    with pytest.raises(ToolUnavailableError):
        await adapter().fetch("ACME")


@respx.mock
async def test_an_object_where_a_list_was_expected_is_a_schema_error() -> None:
    serve_all(profile=ok({"Error Message": "something"}))
    with pytest.raises(SchemaValidationError, match="expected for the profile"):
        await adapter().fetch("ACME")


@respx.mock
async def test_a_row_that_is_not_an_object_is_a_schema_error() -> None:
    serve_all(profile=ok(["nope"]))
    with pytest.raises(SchemaValidationError, match="not an object"):
        await adapter().fetch("ACME")


async def test_a_missing_key_is_a_configuration_error_before_any_request() -> None:
    with pytest.raises(ConfigError, match="FMP_API_KEY"):
        await adapter(key=False).fetch("ACME")


# ==================================================================== the three optional ones
@respx.mock
@pytest.mark.parametrize("endpoint", ["market-capitalization", "shares-float", "key-executives"])
async def test_an_uncovered_symbol_on_an_optional_endpoint_is_a_note_not_an_error(
    endpoint: str,
) -> None:
    body = (
        "Premium Query Parameter: 'Special Endpoint': 'symbol' is not available under your "
        "current subscription"
    )
    serve_all(**{endpoint: httpx.Response(402, text=body)})
    p = await adapter().fetch("ACME")
    assert p.name == "Acme Corporation"
    assert [n for n in p.notes if endpoint in n and "did not return" in n]


@respx.mock
async def test_a_server_error_on_an_optional_endpoint_is_a_note_naming_the_error_class() -> None:
    serve_all(**{"shares-float": httpx.Response(500)})
    p = await adapter().fetch("ACME")
    assert p.outstanding_shares is None
    assert any("shares-float failed: ToolUnavailableError" in n for n in p.notes)


@respx.mock
async def test_an_empty_optional_answer_is_a_note() -> None:
    serve_all(**{"key-executives": ok([])})
    p = await adapter().fetch("ACME")
    assert p.executives == ()
    assert any("no key-executives rows" in n for n in p.notes)


@respx.mock
async def test_quota_exhaustion_on_an_optional_endpoint_still_raises() -> None:
    """A spent allowance is not a per-endpoint gap: the caller must know FMP is unusable."""
    serve_all(**{"shares-float": httpx.Response(429)})
    with pytest.raises(QuotaExhaustedError):
        await adapter().fetch("ACME")


@respx.mock
async def test_a_non_list_optional_payload_is_treated_as_no_rows() -> None:
    serve_all(**{"market-capitalization": ok({"unexpected": True})})
    p = await adapter().fetch("ACME")
    assert any("no market-capitalization rows" in n for n in p.notes)
