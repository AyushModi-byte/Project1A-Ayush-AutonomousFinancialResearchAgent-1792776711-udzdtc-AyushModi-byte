"""Live ``company_profile`` tests against the real SEC and FMP (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1``; they need the real ``.env`` (``SEC_CONTACT_EMAIL``, ``FMP_API_KEY``).
Like the other live tests they assert **shape and invariants, never a value that moves**: a market
cap, an executive list and a share count change daily, but a CIK, a fiscal year end, the fact that
every field is dated and the fact that a private company is not found do not.

Cost: about ten SEC requests (paced), four FMP requests per profile (counted in its 250/day), and
one 10-K download per company with a table.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.errors import EntityNotFoundError
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.company_profile import CompanyProfileTool
from tools.profile_models import CompanyProfileArgs, CompanyProfileData

pytestmark = pytest.mark.live


@pytest.fixture
async def tool() -> AsyncIterator[tuple[CompanyProfileTool, BudgetGovernor]]:
    """Production wiring: real settings, the shipped budgets, an in-memory quota ledger."""
    settings = get_settings()
    if not settings.sec_contact_email:
        pytest.skip("SEC_CONTACT_EMAIL not configured")
    budgets = load_budgets_config()
    store = QuotaStore(":memory:")
    governor = BudgetGovernor(budgets=budgets, store=store)
    built = CompanyProfileTool.create(
        settings, limiter=ProviderRateLimiter(budgets), governor=governor
    )
    try:
        yield built, governor
    finally:
        await built.aclose()
        store.close()


async def profile(built: CompanyProfileTool, ticker: str) -> tuple[Any, CompanyProfileData]:
    result = await built.run(CompanyProfileArgs(ticker=ticker))
    return result, CompanyProfileData.model_validate(result.data)


def origins(node: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    if isinstance(node, dict):
        if isinstance(node.get("origin"), dict):
            found.append(node["origin"])
        for value in node.values():
            found.extend(origins(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(origins(value))
    return found


async def test_live_microsoft_is_an_established_company_with_dated_fields(
    tool: tuple[CompanyProfileTool, BudgetGovernor],
) -> None:
    built, governor = tool
    result, d = await profile(built, "MSFT")
    assert result.succeeded
    assert d.cik.value == "0000789019"
    assert d.fiscal_year_end is not None
    assert d.fiscal_year_end.value.label == "June 30"
    assert d.listing.status == "established"
    assert d.listing.has_annual_report
    assert d.description is not None
    assert d.description.origin.source == "sec_10k"
    assert d.market_cap is not None
    assert d.market_cap.value > 1e12
    assert d.executives
    assert {e.origin.source for e in d.executives} >= {"sec_10k"}
    found = origins(result.data)
    assert found
    assert all(o["as_of"] and o["retrieved_at"] for o in found)
    assert governor.remaining("fmp").used["requests"] == 4


async def test_live_apple_defers_its_officers_to_the_proxy_and_both_sources_are_returned(
    tool: tuple[CompanyProfileTool, BudgetGovernor],
) -> None:
    built, _ = tool
    _, d = await profile(built, "AAPL")
    by = {s.source: s.status for s in d.executive_sources}
    assert by["sec_def14a"] in {"ok", "unparsed"}
    assert by["fmp"] == "ok"
    sources = {e.origin.source for e in d.executives}
    assert "fmp" in sources
    assert "sec_def14a" in sources or by["sec_def14a"] == "unparsed"


async def test_live_an_unknown_ticker_is_entity_not_found_and_fmp_is_never_asked(
    tool: tuple[CompanyProfileTool, BudgetGovernor],
) -> None:
    built, governor = tool
    with pytest.raises(EntityNotFoundError, match="Nothing is guessed"):
        await profile(built, "QQQQQQQ")
    assert governor.remaining("fmp").used["requests"] == 0
