"""Live ``fact_checker`` tests against the real services (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1``; they need the real ``.env`` (``SEC_CONTACT_EMAIL``, ``FMP_API_KEY``
and a Groq or Google key). The claims are about a *closed* fiscal year (Microsoft FY2024 and FY2025
revenue), whose reported figures do not move, so the assertions are on verdicts and causes rather
than on tolerances of a live number.

Cost: per test, one T04 call (one FMP request plus paced SEC requests) and one model call.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.fact_checker import FactCheckerTool
from tools.fc_models import FactCheckArgs, FactCheckData
from tools.fc_parse import LlmClaimParser
from tools.financial_api import FinancialDataApiTool

pytestmark = pytest.mark.live


@pytest.fixture
async def checker() -> AsyncIterator[FactCheckerTool]:
    """Production wiring: real T04, a real model for the parse, an in-memory quota ledger."""
    from agent.llm.gemini import GeminiClient
    from agent.llm.groq import GroqClient
    from agent.llm.router import LLMRouter

    settings = get_settings()
    if not settings.sec_contact_email:
        pytest.skip("SEC_CONTACT_EMAIL not configured")
    if not (settings.groq_api_key or settings.google_api_key):
        pytest.skip("no LLM key configured")
    budgets = load_budgets_config()
    store = QuotaStore(":memory:")
    governor = BudgetGovernor(budgets=budgets, store=store)
    financial = FinancialDataApiTool.create(
        settings, limiter=ProviderRateLimiter(budgets), governor=governor
    )
    async with httpx.AsyncClient() as http:
        clients: dict[str, object] = {}
        if settings.groq_api_key:
            clients["groq"] = GroqClient(api_key=settings.groq_api_key, http_client=http)
        if settings.google_api_key:
            clients["gemini"] = GeminiClient(api_key=settings.google_api_key, http_client=http)
        router = LLMRouter.from_settings(settings, clients=clients)  # type: ignore[arg-type]
        try:
            yield FactCheckerTool(LlmClaimParser(router), financial)
        finally:
            await financial.aclose()
            store.close()


async def run(tool: FactCheckerTool, claim: str) -> FactCheckData:
    return FactCheckData.model_validate((await tool.run(FactCheckArgs(claim=claim))).data)


async def test_a_true_claim_is_verified_by_sec_and_fmp(checker: FactCheckerTool) -> None:
    data = await run(checker, "Microsoft's fiscal 2024 revenue was $245.1 billion.")
    assert data.assertion is not None
    assert data.assertion.period_label == "FY2024"
    if any("could not be consulted" in n for n in data.notes):
        pytest.skip(f"a provider was unavailable: {data.notes}")
    assert data.verdict == "verified", data
    assert {e.origin_id for e in data.evidence} >= {"sec_edgar", "fmp"}
    assert data.independent_source_count >= 2


async def test_the_wrong_period_is_caught_with_real_data(checker: FactCheckerTool) -> None:
    """FY2024's revenue stated as fiscal 2025's: rejected, and the slip is named."""
    data = await run(checker, "Microsoft's fiscal 2025 revenue was $245.1 billion.")
    assert data.verdict == "contradicted", data
    assert "period_mismatch" in {e.relation for e in data.evidence}


async def test_a_thousand_fold_unit_slip_is_caught_with_real_data(
    checker: FactCheckerTool,
) -> None:
    data = await run(checker, "Microsoft's fiscal 2024 revenue was $245.1 million.")
    assert data.verdict == "contradicted", data
    assert "scale_mismatch" in {e.relation for e in data.evidence}


async def test_a_claim_with_no_period_is_refused_by_the_real_parser(
    checker: FactCheckerTool,
) -> None:
    data = await run(checker, "Microsoft's revenue was $245.1 billion.")
    assert data.verdict == "unparseable_claim", data
