"""Tests for the shared provider plumbing (:mod:`tools.fin_providers`).

Metering is the part with money attached - 250 FMP requests a day, 25 Alpha Vantage - so the guard's
two halves (refuse *before*, count *after*) and the rule that a failed request is still counted are
each pinned. So is the rule that a credential in a query string never reaches an error message.
"""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
import respx

from ara.errors import (
    ConfigError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
    ToolError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.models.enums import Unit
from tests.component.fin_support import make_rig
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_metrics import METRICS
from tools.fin_providers import (
    PROFILES,
    ProviderGuard,
    ProviderHttp,
    canonical_value,
)

URL = "https://api.example.test/v1/statements"


# =========================================================================== profiles
def test_sec_xbrl_is_tier_one_and_the_structured_apis_tier_two() -> None:
    """``config/source_tiers.yaml``: filings are tier 1; FMP, Yahoo and Alpha Vantage tier 2."""
    assert PROFILES["sec_xbrl"].tier == 1
    assert {PROFILES[p].tier for p in ("fmp", "yahoo", "alphavantage")} == {2}


def test_only_yahoo_is_unofficial_and_only_yahoo_has_snapped_dates() -> None:
    assert [p for p, prof in PROFILES.items() if not prof.official] == ["yahoo"]
    assert [p for p, prof in PROFILES.items() if not prof.exact_dates] == ["yahoo"]


def test_priorities_are_unique_and_order_trust_with_sec_first_and_yahoo_last() -> None:
    ordered = sorted(PROFILES.values(), key=lambda p: p.priority)
    assert [p.name for p in ordered] == ["sec_xbrl", "fmp", "alphavantage", "yahoo"]
    assert len({p.priority for p in PROFILES.values()}) == len(PROFILES)


def test_every_provider_with_a_budget_key_has_an_entry_in_the_shipped_budgets() -> None:
    from ara.config import load_budgets_config

    budgets = load_budgets_config()
    for profile in PROFILES.values():
        if profile.budget_key is not None:
            assert budgets.provider(profile.budget_key) is not None


def test_canonical_value_applies_the_providers_sign_convention() -> None:
    capex = next(m for m in METRICS if m.name == "CapitalExpenditure")
    assert canonical_value(capex, "fmp", Decimal("-5"), "capitalExpenditure").value == Decimal(5)
    assert canonical_value(capex, "sec_xbrl", Decimal("5"), "Payments").value == Decimal(5)
    revenue = next(m for m in METRICS if m.name == "Revenue")
    assert canonical_value(revenue, "fmp", Decimal("-5"), "revenue").value == Decimal(-5)
    assert canonical_value(revenue, "fmp", Decimal(1), "revenue").unit is Unit.CURRENCY


# =========================================================================== guard
async def test_a_guard_with_no_collaborators_is_a_no_op() -> None:
    guard = ProviderGuard("fmp")
    await guard.before()
    guard.after()
    guard.mark_exhausted("nothing to mark")


async def test_before_refuses_a_spent_allowance_and_after_counts_a_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with make_rig(fake_clock, fake_sleeper) as rig:
        guard = ProviderGuard("fmp", governor=rig.governor)
        await guard.before()
        guard.after()
        assert rig.governor.store.used("fmp", "requests", "day") == 1
        rig.governor.consume("fmp", requests=249)
        with pytest.raises(QuotaExhaustedError, match="allowance"):
            await guard.before()


async def test_a_disabled_provider_is_refused_with_a_config_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with make_rig(fake_clock, fake_sleeper, enable_alphavantage=False) as rig:
        with pytest.raises(ConfigError, match="disabled"):
            await ProviderGuard("alphavantage", governor=rig.governor).before()


async def test_marking_a_provider_exhausted_blocks_every_later_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with make_rig(fake_clock, fake_sleeper) as rig:
        guard = ProviderGuard("fmp", governor=rig.governor)
        guard.mark_exhausted("provider said so")
        with pytest.raises(QuotaExhaustedError, match="provider said so"):
            await guard.before()


async def test_the_limiter_paces_a_provider_that_publishes_a_rate(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with make_rig(fake_clock, fake_sleeper) as rig:
        guard = ProviderGuard("yahoo", limiter=rig.limiter)
        for _ in range(3):
            await guard.before()
    assert fake_sleeper.total == pytest.approx(2.0), "Yahoo is capped at one request a second"


# =========================================================================== http
async def make_http(
    clock: FakeClock, sleeper: FakeSleeper, client: httpx.AsyncClient
) -> tuple[ProviderHttp, object]:
    async with make_rig(clock, sleeper) as rig:
        guard = ProviderGuard("fmp", governor=rig.governor)
        return ProviderHttp("fmp", guard, client, headers={"User-Agent": "ARA-1/test"}), rig


async def test_get_sends_the_configured_headers_and_params_and_counts_the_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        route = router.get(URL).mock(return_value=httpx.Response(200, json={"ok": 1}))
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as client:
            http = ProviderHttp(
                "fmp",
                ProviderGuard("fmp", governor=rig.governor),
                client,
                headers={"User-Agent": "ARA-1/t"},
            )
            response = await http.get(URL, {"symbol": "MSFT"})
            assert http.json(response) == {"ok": 1}
            assert rig.governor.store.used("fmp", "requests", "day") == 1
    sent = route.calls[0].request
    assert sent.headers["user-agent"] == "ARA-1/t"
    assert sent.url.params["symbol"] == "MSFT"


@pytest.mark.parametrize(
    ("status", "error", "transient"),
    [
        (401, ToolAuthError, False),
        (403, ToolAuthError, False),
        (429, ToolRateLimitError, True),
        (500, ToolUnavailableError, True),
        (502, ToolUnavailableError, True),
        (418, ToolError, False),
    ],
)
async def test_each_status_maps_to_its_typed_error(
    fake_clock: FakeClock,
    fake_sleeper: FakeSleeper,
    status: int,
    error: type[ToolError],
    transient: bool,
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(URL).mock(return_value=httpx.Response(status, headers={"retry-after": "9"}))
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as client:
            http = ProviderHttp("fmp", ProviderGuard("fmp", governor=rig.governor), client)
            response = await http.get(URL)
            with pytest.raises(error) as caught:
                http.check(response)
    assert type(caught.value) is error
    assert caught.value.transient is transient
    assert caught.value.status_code == status


async def test_a_200_passes_the_status_check(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(URL).mock(return_value=httpx.Response(200, json={}))
        async with httpx.AsyncClient() as client:
            http = ProviderHttp("fmp", ProviderGuard("fmp"), client)
            http.check(await http.get(URL))


async def test_a_retry_after_header_is_carried_on_a_429(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(URL).mock(return_value=httpx.Response(429, headers={"retry-after": "9"}))
        async with httpx.AsyncClient() as client:
            http = ProviderHttp("fmp", ProviderGuard("fmp"), client)
            with pytest.raises(ToolRateLimitError) as caught:
                http.check(await http.get(URL))
    assert caught.value.retry_after_s == 9.0


async def test_a_credential_in_the_query_string_never_reaches_an_error_message(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(URL).mock(return_value=httpx.Response(500))
        async with httpx.AsyncClient() as client:
            http = ProviderHttp("fmp", ProviderGuard("fmp"), client)
            response = await http.get(URL, {"symbol": "MSFT", "apikey": "SUPER-SECRET-KEY"})
            with pytest.raises(ToolUnavailableError) as caught:
                http.check(response)
    assert "SUPER-SECRET-KEY" not in str(caught.value)
    assert "SUPER-SECRET-KEY" not in caught.value.message


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (httpx.ReadTimeout("slow"), ToolTimeoutError),
        (httpx.ConnectError("refused"), ToolUnavailableError),
    ],
)
async def test_transport_failures_are_typed_and_the_request_is_still_counted(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper, failure: Exception, error: type[ToolError]
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(URL).mock(side_effect=failure)
        async with make_rig(fake_clock, fake_sleeper) as rig, httpx.AsyncClient() as client:
            http = ProviderHttp("fmp", ProviderGuard("fmp", governor=rig.governor), client)
            with pytest.raises(error):
                await http.get(URL, {"apikey": "SUPER-SECRET-KEY"})
            assert rig.governor.store.used("fmp", "requests", "day") == 1


async def test_a_non_json_body_is_a_schema_error_not_a_crash(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get(URL).mock(return_value=httpx.Response(200, text="<html>maintenance</html>"))
        async with httpx.AsyncClient() as client:
            http = ProviderHttp("fmp", ProviderGuard("fmp"), client)
            with pytest.raises(SchemaValidationError, match="non-JSON"):
                http.json(await http.get(URL))
