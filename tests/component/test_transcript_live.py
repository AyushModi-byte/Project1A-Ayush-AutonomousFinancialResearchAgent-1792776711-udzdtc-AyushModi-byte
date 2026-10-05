"""Live ``earnings_transcript`` tests against the real services (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1``. They need the real ``.env``: ``SEC_CONTACT_EMAIL`` (SEC), and
``FMP_API_KEY`` for the paid-endpoint check; the LLM-assisted check also needs ``GROQ_API_KEY`` or
``GOOGLE_API_KEY``. Like the other live tests they assert **shape and invariants, never a value that
moves**: a company's quarter does not change, but what a page says about it, the number of analysts
on a call and the exact words do - and the issuer's page is read in memory and not stored.

Cost: about a dozen SEC requests, one FMP request (counted in its 250/day), a handful of page
fetches, and - for the LLM check - one model call within the free-tier token ceiling.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

import httpx
import pytest

from ara.budget import BudgetGovernor
from ara.config import get_settings, load_budgets_config
from ara.errors import FilingNotFoundError
from ara.models.enums import DocType, ToolStatus
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tools.earnings_transcript import EarningsTranscriptTool
from tools.transcript_guidance import LlmGuidanceProposer
from tools.transcript_models import EarningsTranscriptArgs, EarningsTranscriptData

pytestmark = pytest.mark.live


@pytest.fixture
async def tool() -> AsyncIterator[tuple[EarningsTranscriptTool, BudgetGovernor]]:
    """Production wiring: real settings, the shipped budgets, an in-memory quota ledger."""
    settings = get_settings()
    if not settings.sec_contact_email:
        pytest.skip("SEC_CONTACT_EMAIL not configured")
    budgets = load_budgets_config()
    store = QuotaStore(":memory:")
    governor = BudgetGovernor(budgets=budgets, store=store)
    built = EarningsTranscriptTool.create(
        settings, limiter=ProviderRateLimiter(budgets), governor=governor
    )
    try:
        yield built, governor
    finally:
        await built.aclose()
        store.close()


async def run_live(
    tool: EarningsTranscriptTool, **args: object
) -> tuple[ToolStatus, EarningsTranscriptData]:
    result = await tool.run(EarningsTranscriptArgs.model_validate(args))
    return result.status, EarningsTranscriptData.model_validate(result.data)


async def test_live_the_fiscal_calendars_of_three_companies_differ_as_the_sec_says(
    tool: tuple[EarningsTranscriptTool, BudgetGovernor],
) -> None:
    """Microsoft ends in June, Apple in September, NVIDIA in January - never calendar quarters."""
    built, _ = tool
    expected = {"MSFT": "fiscal_jul_jun", "AAPL": "fiscal_oct_sep", "NVDA": "fiscal_feb_jan"}
    for ticker, convention in expected.items():
        calendar = await built._calendars.calendar_for(ticker)
        assert calendar.convention == convention, ticker


async def test_live_a_completed_quarter_yields_a_transcript_or_a_disclosed_substitute(
    tool: tuple[EarningsTranscriptTool, BudgetGovernor],
) -> None:
    """Microsoft's FY2026 Q4: the issuer's page if reachable, otherwise the SEC substitute."""
    built, governor = tool
    status, data = await run_live(built, ticker="MSFT", quarter="Q4", year=2026)
    assert data.fiscal_period.label == "FY2026Q4"
    assert data.fiscal_period.calendar_months == "Apr 2026 - Jun 2026"
    assert data.source_used in {"web", "sec_filings"}
    assert data.is_transcript != data.not_a_transcript
    assert data.disclosure
    assert data.rights.basis
    assert status is ToolStatus.FALLBACK  # FMP's free plan never serves a transcript
    assert data.attempts[0].source == "fmp"
    assert data.attempts[0].status == "skipped"
    assert "402" in (data.attempts[0].message or "")
    assert governor.remaining("fmp").used["requests"] == 1
    if data.is_transcript:
        pairs = [c for c in data.chunks if c.kind == "qa_pair"]
        assert len(pairs) >= 3
        assert all(c.question_speaker and c.question_affiliation for c in pairs)
        assert any(c.kind == "prepared_remarks" for c in data.chunks)
        assert data.guidance
        assert data.rights.max_quote_words == 75
        for g in data.guidance:
            assert g.text
            assert g.char_span[1] - g.char_span[0] == len(g.text)
    else:
        assert data.disclosure.startswith("NOT A TRANSCRIPT.")


async def test_live_apples_quarter_falls_to_the_sec_substitute_with_provenance(
    tool: tuple[EarningsTranscriptTool, BudgetGovernor],
) -> None:
    built, _ = tool
    result = await built.run(
        EarningsTranscriptArgs(ticker="AAPL", quarter="Q3", year=2026, sources=("sec_filings",))
    )
    data = EarningsTranscriptData.model_validate(result.data)
    assert data.not_a_transcript
    assert data.fiscal_period.calendar_months == "Apr 2026 - Jun 2026"
    kinds = {p.doc_type for p in result.provenance}
    assert DocType.EARNINGS_RELEASE in kinds
    assert kinds & {DocType.FILING_10Q}
    assert all(p.accession and p.url and p.raw_hash for p in result.provenance)
    assert data.call_date is not None
    assert (result.confidence_penalty, result.served_by) == (0.30, "sec_filings")


async def test_live_a_quarter_still_in_progress_is_not_found_not_invented(
    tool: tuple[EarningsTranscriptTool, BudgetGovernor],
) -> None:
    built, _ = tool
    with pytest.raises(FilingNotFoundError, match="has not ended yet"):
        await built.run(EarningsTranscriptArgs(ticker="MSFT", quarter="Q4", year=2030))


async def test_live_llm_assistance_never_cites_what_is_not_in_the_call() -> None:
    """With a real model, every statement in the result must still be a verbatim span."""
    from agent.llm.gemini import GeminiClient
    from agent.llm.groq import GroqClient
    from agent.llm.router import LLMRouter
    from tools.transcript_parse import parse_transcript
    from tools.transcript_web import IssuerPageSource  # noqa: F401 - the source under test

    settings = get_settings()
    if not (settings.groq_api_key or settings.google_api_key):
        pytest.skip("no LLM key configured")
    async with httpx.AsyncClient() as http:
        clients: dict[str, object] = {}
        if settings.groq_api_key:
            clients["groq"] = GroqClient(api_key=settings.groq_api_key, http_client=http)
        if settings.google_api_key:
            clients["gemini"] = GeminiClient(api_key=settings.google_api_key, http_client=http)
        router = LLMRouter.from_settings(settings, clients=clients)  # type: ignore[arg-type]
        built = EarningsTranscriptTool.create(settings, router=router)
        try:
            result = await built.run(
                EarningsTranscriptArgs(ticker="MSFT", quarter="Q4", year=2026, sources=("web",))
            )
        except FilingNotFoundError:
            pytest.skip("the issuer's page is not reachable from here")
        finally:
            await built.aclose()
    data = EarningsTranscriptData.model_validate(result.data)
    assert isinstance(built._proposer, LlmGuidanceProposer)
    assert data.guidance
    parsed = parse_transcript(
        "\n".join(c.text for c in data.chunks if c.kind in {"prepared_remarks", "qa_pair"})
    )
    assert parsed.turns  # the chunks re-parse as a call
    for g in data.guidance:
        assert g.char_span[1] - g.char_span[0] == len(g.text)
        assert all(n in g.text for n in g.numbers)
    assert data.guidance_method in {"rules", "rules+llm"}
    unavailable = [n for n in data.notes if "LLM-assisted guidance was unavailable" in n]
    # A *permanent* failure (a rejected request) is our bug - it was, on 2026-10-05, a schema the
    # provider refused - and must not hide behind the graceful fallback. A provider outage may.
    assert not unavailable or "transient" in unavailable[0] or "429" in unavailable[0], unavailable
    for g in data.guidance:
        if g.method == "rules+llm":
            assert g.speaker
            assert any(g.text in c.text for c in data.chunks), "an LLM-added quote must be verbatim"
