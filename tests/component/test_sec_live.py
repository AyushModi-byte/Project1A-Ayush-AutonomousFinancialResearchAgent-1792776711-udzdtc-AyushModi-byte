"""Live ``sec_filing_search`` tests against the real SEC EDGAR (``ARA_LIVE=1``).

Skipped unless ``ARA_LIVE=1`` (``tests/conftest.py``). EDGAR needs no key and no quota, but it
does need the operator's real ``SEC_CONTACT_EMAIL`` in the User-Agent, so these use the real
``.env``.

They assert **shape and invariants, never a financial value or a count**: the world moves (Tesla
files a new 10-K every January), and a live test that pinned an accession number would fail for
being right. What they catch is what the cassettes cannot — SEC changing a response shape, a heading
convention, the User-Agent policy or the rate behaviour.

Cost: about a dozen requests, all through the production rate limiter at the configured 5/s.
"""

from __future__ import annotations

import re
import time
from collections.abc import AsyncIterator

import pytest

from ara.config import get_settings, load_budgets_config
from ara.errors import EntityNotFoundError, FilingNotFoundError
from ara.models.enums import DocType, ToolStatus
from ara.ratelimit import ProviderRateLimiter
from tools.sec_client import SEC_PUBLISHED_RPS
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_models import SecFilingArgs, SecFilingData

pytestmark = pytest.mark.live

ACCESSION_RE = re.compile(r"^\d{10}-\d{2}-\d{6}$")


@pytest.fixture
async def tool() -> AsyncIterator[SecFilingSearchTool]:
    """The production wiring: real settings, the shipped rate configuration, no cache."""
    settings = get_settings()
    if not settings.sec_contact_email:
        pytest.skip("SEC_CONTACT_EMAIL not configured")
    limiter = ProviderRateLimiter(load_budgets_config())
    built = SecFilingSearchTool.create(settings, limiter=limiter)
    try:
        yield built
    finally:
        await built.aclose()


async def run(tool: SecFilingSearchTool, **args: object):  # type: ignore[no-untyped-def]
    """Validate ``args`` as the registry would, then run the tool."""
    return await tool.run(SecFilingArgs.model_validate(args))


async def test_tesla_risk_factors_come_back_as_separate_chunks_with_accession_provenance(
    tool: SecFilingSearchTool,
) -> None:
    """The P07 acceptance criterion, against live EDGAR."""
    result = await run(
        tool, ticker="TSLA", filing_type="10-K", section="risk_factors", max_chars=200_000
    )
    data = SecFilingData.model_validate(result.data)
    assert result.status is ToolStatus.OK
    assert ACCESSION_RE.match(data.filing.accession)
    assert data.filing.form == "10-K"
    assert data.company.ticker == "TSLA"

    assert data.section is not None
    chunks = data.section.chunks
    assert len(chunks) >= 20, f"expected many separate risk factors, got {len(chunks)}"
    assert data.section.split_method == "risk_factor_headings"
    assert all(chunk.title and chunk.text.startswith(chunk.title) for chunk in chunks)

    assert len(result.provenance) == len(chunks)
    for entry in result.provenance:
        assert entry.accession == data.filing.accession
        assert entry.doc_type is DocType.FILING_10K
        assert entry.tier == 1
        assert entry.url is not None
        assert entry.url.startswith("https://www.sec.gov/Archives/edgar/data/")
        assert entry.as_of == data.filing.period_of_report
        assert entry.snippet


async def test_the_outline_of_a_live_10k_names_the_core_items(tool: SecFilingSearchTool) -> None:
    result = await run(tool, ticker="AAPL", filing_type="10-K")
    data = SecFilingData.model_validate(result.data)
    keys = {item.key for item in data.outline}
    assert {"business", "risk_factors", "mdna"} <= keys
    spans = [item.char_span for item in data.outline]
    assert spans == sorted(spans)


async def test_an_unknown_ticker_is_entity_not_found_live(tool: SecFilingSearchTool) -> None:
    with pytest.raises(EntityNotFoundError, match="ZZZZZ"):
        await run(tool, ticker="ZZZZZ", filing_type="10-K")


async def test_a_future_year_has_no_filing_live(tool: SecFilingSearchTool) -> None:
    with pytest.raises(FilingNotFoundError):
        await run(tool, ticker="MSFT", filing_type="10-K", year=2099)


async def test_standardised_numbers_are_returned_for_a_known_concept(
    tool: SecFilingSearchTool,
) -> None:
    result = await run(
        tool,
        ticker="AAPL",
        filing_type="10-K",
        concepts=["RevenueFromContractWithCustomerExcludingAssessedTax"],
    )
    data = SecFilingData.model_validate(result.data)
    assert len(data.xbrl) >= 3, "a 10-K reports the current year and two comparatives"
    assert all(series.kind == "annual" for series in data.xbrl)
    assert all(series.filing_count >= 1 for series in data.xbrl)


async def test_the_live_request_rate_stays_under_the_published_ceiling(
    tool: SecFilingSearchTool,
) -> None:
    """Twelve real requests through the production limiter, timed on the wall clock."""
    client = tool._client
    started = time.monotonic()
    for _ in range(12):
        await client.company_concept("320193", "Assets")
    elapsed = time.monotonic() - started
    # A 5/s bucket with a one-second burst: 12 requests need at least (12 - 5) / 5 = 1.4 s.
    assert elapsed >= 1.3
    assert 12 / max(elapsed, 1e-9) <= SEC_PUBLISHED_RPS
