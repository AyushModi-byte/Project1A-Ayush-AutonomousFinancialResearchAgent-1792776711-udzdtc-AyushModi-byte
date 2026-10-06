"""Live ``peer_comparison`` tests against the real services (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1``; they need the real ``.env`` (``SEC_CONTACT_EMAIL``, ``FMP_API_KEY``;
the model-suggestion check also a Groq or Google key). Like the other live tests they assert
**shape and invariants, never a value that moves**: market caps and rankings change daily, but
"every cell is dated and cited", "an unsupported ticker is rejected", "misaligned year ends are
flagged" and "a proxy segment is marked" do not.

Cost: about 15 FMP requests for a company-mode run (counted in its 250/day), dozens of paced SEC
requests, and three 10-K downloads for the segment run.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.peer_comparison import PeerComparisonTool
from tools.peer_models import PeerComparisonArgs, PeerComparisonData

pytestmark = pytest.mark.live


@pytest.fixture
async def tool() -> AsyncIterator[tuple[PeerComparisonTool, BudgetGovernor]]:
    """Production wiring: real settings, the shipped budgets, an in-memory quota ledger."""
    settings = get_settings()
    if not settings.sec_contact_email:
        pytest.skip("SEC_CONTACT_EMAIL not configured")
    budgets = load_budgets_config()
    store = QuotaStore(":memory:")
    governor = BudgetGovernor(budgets=budgets, store=store)
    built = PeerComparisonTool.create(
        settings, limiter=ProviderRateLimiter(budgets), governor=governor
    )
    try:
        yield built, governor
    finally:
        await built.aclose()
        store.close()


async def run(built: PeerComparisonTool, **args: Any) -> tuple[Any, PeerComparisonData]:
    result = await built.run(PeerComparisonArgs.model_validate(args))
    return result, PeerComparisonData.model_validate(result.data)


async def test_live_microsoft_against_named_peers_is_a_dated_cited_misaligned_matrix(
    tool: tuple[PeerComparisonTool, BudgetGovernor],
) -> None:
    built, governor = tool
    result, d = await run(
        built, ticker="MSFT", peers=["GOOGL", "AAPL"], metrics=["Revenue", "OperatingMargin"]
    )
    assert result.succeeded
    assert d.selection is not None
    assert d.selection.method == "user_supplied"
    for row in d.rows:
        assert [c.ticker for c in row.cells] == ["MSFT", "GOOGL", "AAPL"]
        for cell in row.cells:
            assert cell.value is not None
            assert cell.provider
            assert cell.period_end
            assert cell.retrieved_at
    assert d.alignment.status == "misaligned"  # June, December and September year ends
    gaps = [c.gap_days_vs_subject for c in d.alignment.companies if c.ticker != "MSFT"]
    assert gaps
    assert all(g is not None and g > 0 for g in gaps)
    assert governor.remaining("fmp").used["requests"] <= 20


async def test_live_selection_scores_candidates_on_sec_sic_and_rejects_other_industries(
    tool: tuple[PeerComparisonTool, BudgetGovernor],
) -> None:
    built, _ = tool
    result, d = await run(built, ticker="MSFT", num_peers=2, metrics=["Revenue"])
    assert result.succeeded
    assert d.selection is not None
    assert len(d.selection.selected) >= 1
    sic = d.selection.subject.sic
    assert sic is not None
    assert sic.code == "7372"
    for cand in d.selection.candidates:
        if cand.status == "rejected" and cand.sic_level == "different":
            assert cand.reason.startswith("different industry")
        if cand.status == "selected":
            assert cand.sic_level != "different"
            assert cand.sic is not None


async def test_live_a_private_company_among_named_peers_is_rejected_with_a_reason(
    tool: tuple[PeerComparisonTool, BudgetGovernor],
) -> None:
    built, _ = tool
    _, d = await run(built, ticker="MSFT", peers=["GOOGL", "QQQQQQQ"], metrics=["Revenue"])
    assert d.selection is not None
    bad = next(c for c in d.selection.candidates if c.ticker == "QQQQQQQ")
    assert bad.status == "rejected"
    assert "not in SEC's registry" in bad.reason


async def test_live_the_cloud_segments_are_read_from_the_real_10ks_with_azure_marked_a_proxy(
    tool: tuple[PeerComparisonTool, BudgetGovernor],
) -> None:
    built, _ = tool
    result, d = await run(built, mode="segment", segment_group="cloud_infrastructure")
    assert result.succeeded
    assert d.segment is not None
    assert d.segment.like_for_like is False
    by = {c.ticker: c for c in d.rows[0].cells}
    assert set(by) == {"AMZN", "MSFT", "GOOGL"}
    assert by["MSFT"].comparability == "proxy"
    assert "Azure" in (by["MSFT"].reason or "")
    for member in d.segment.members:
        assert member.status == "ok"
        assert member.accession
        assert member.url
