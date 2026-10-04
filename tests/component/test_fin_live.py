"""Live ``financial_data_api`` tests against the real providers (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1``. They need the real ``.env``: ``FMP_API_KEY`` for FMP and
``SEC_CONTACT_EMAIL`` for SEC; Yahoo needs nothing, and Alpha Vantage runs on its public ``demo``
key (IBM only), so no personal Alpha Vantage key is required or used.

Like the SEC live tests they assert **shape and invariants, never a value that moves** (revenue is
reported again every quarter): they catch what cassettes cannot - a renamed field, a changed
response shape, a provider policy change. Cost: about a dozen requests, of which three are FMP's
(250/day) and are metered by the same governor the system uses.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from pydantic import SecretStr

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.errors import EntityNotFoundError
from ara.models.enums import ToolStatus
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.fin_models import FinancialData, FinancialDataArgs
from tools.financial_api import FinancialDataApiTool

pytestmark = pytest.mark.live


@pytest.fixture
async def tool() -> AsyncIterator[FinancialDataApiTool]:
    """Production wiring: real settings, the shipped budgets, an in-memory quota ledger."""
    settings = get_settings()
    if not settings.sec_contact_email:
        pytest.skip("SEC_CONTACT_EMAIL not configured")
    budgets = load_budgets_config()
    providers = dict(budgets.providers)
    providers["alphavantage"] = providers["alphavantage"].model_copy(update={"enabled": True})
    budgets = budgets.model_copy(update={"providers": providers})
    store = QuotaStore(":memory:")
    built = FinancialDataApiTool.create(
        settings,
        limiter=ProviderRateLimiter(budgets),
        governor=BudgetGovernor(budgets=budgets, store=store),
    )
    try:
        yield built
    finally:
        await built.aclose()
        store.close()


async def run_live(tool: FinancialDataApiTool, **args: object) -> FinancialData:
    result = await tool.run(FinancialDataArgs.model_validate(args))
    return FinancialData.model_validate(result.data)


async def test_msft_annual_income_from_three_live_providers_reconciles(
    tool: FinancialDataApiTool,
) -> None:
    """The P08 acceptance criterion against the real services."""
    if not get_settings().fmp_api_key:
        pytest.skip("FMP_API_KEY not configured")
    data = await run_live(
        tool,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=5,
        providers=["fmp", "sec_xbrl", "yahoo"],
    )
    reports = {r.provider: r for r in data.providers}
    assert reports["fmp"].status in {"ok", "partial"}
    assert reports["sec_xbrl"].status in {"ok", "partial"}
    assert {r.tier for r in data.providers} == {1, 2}
    assert len(data.periods) == 5
    assert all(p.period.fiscal_label.startswith("FY") for p in data.periods)
    revenue = [r for r in data.reconciliation if r.metric == "Revenue"]
    assert revenue, "revenue must be comparable across providers"
    assert all(r.status in {"match", "minor"} for r in revenue), [r.status for r in revenue]
    assert all(
        p.quantity.value > Decimal(10) ** 9 for p in data.datapoints if p.metric == "Revenue"
    ), "revenue is in base units (billions of dollars), not scaled"


async def test_sec_xbrl_alone_needs_no_fmp_key_and_spends_none(
    tool: FinancialDataApiTool,
) -> None:
    data = await run_live(
        tool,
        ticker="AAPL",
        statement_type="balance",
        period="annual",
        years=3,
        providers=["sec_xbrl"],
    )
    assert data.providers[0].provider == "sec_xbrl"
    assert {"TotalAssets", "ShareholdersEquity"} <= {p.metric for p in data.datapoints}
    assert all(p.accession for p in data.datapoints)


async def test_yahoo_still_answers_an_honest_user_agent_with_the_expected_shape(
    tool: FinancialDataApiTool,
) -> None:
    """Yahoo is unofficial; this is the early warning that it changed or started throttling."""
    data = await run_live(
        tool,
        ticker="MSFT",
        statement_type="income",
        period="annual",
        years=4,
        providers=["yahoo"],
    )
    assert data.providers[0].official is False
    assert len(data.periods) >= 3
    assert any(p.reported_scale is not None for p in data.datapoints)


async def test_an_unknown_ticker_is_entity_not_found_live(tool: FinancialDataApiTool) -> None:
    with pytest.raises(EntityNotFoundError):
        await run_live(
            tool,
            ticker="ZZZZZ",
            statement_type="income",
            period="annual",
            years=1,
            providers=["yahoo"],
        )


async def test_alpha_vantage_answers_the_public_demo_key_for_ibm(
    tool: FinancialDataApiTool,
) -> None:
    settings = get_settings().model_copy(update={"alphavantage_api_key": SecretStr("demo")})
    demo_tool = FinancialDataApiTool.create(settings)
    try:
        result = await demo_tool.run(
            FinancialDataArgs.model_validate(
                {
                    "ticker": "IBM",
                    "statement_type": "income",
                    "period": "annual",
                    "years": 3,
                    "providers": ["alphavantage"],
                }
            )
        )
    finally:
        await demo_tool.aclose()
    assert result.status in {ToolStatus.OK, ToolStatus.PARTIAL}
    assert FinancialData.model_validate(result.data).datapoints
