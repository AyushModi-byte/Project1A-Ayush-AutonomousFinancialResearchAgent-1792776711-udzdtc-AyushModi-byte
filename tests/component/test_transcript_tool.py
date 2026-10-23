"""``earnings_transcript`` end to end over recorded SEC and FMP traffic (P10).

Every test runs the production wiring - the real executor, budget governor, rate limiter and
cache, with a fake clock - and answers HTTP from cassettes recorded on 2026-10-05: SEC's
submissions, filing index, Exhibit 99.1 releases and 10-Q MD&A, and FMP's real HTTP 402 for the
paid transcript endpoint. **No transcript is recorded** (copyright); the transcript path is
covered by the invented fixtures in ``tests/unit``, plus one synthetic-site pipeline test at the
end. What is asserted is what the tool does: map the fiscal quarter, walk the chain, label the
substitute, cite its documents, meter and cache.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import httpx
import respx

from ara.fiscal import FiscalCalendar
from ara.models.enums import DocType, ToolStatus
from tests.component.transcript_support import make_rig, replay
from tests.fixtures.tools import FakeSleeper
from tools.earnings_transcript import EarningsTranscriptTool
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.search_tiers import load_publisher_tiering
from tools.tool_registry import ToolRegistry
from tools.transcript_models import EarningsTranscriptData
from tools.transcript_web import IssuerPageSource
from tools.web_fetch import PageFetcher


def data_of(result: object) -> EarningsTranscriptData:
    return EarningsTranscriptData.model_validate(result.data)  # type: ignore[attr-defined]


AAPL_Q3 = {"ticker": "AAPL", "quarter": "Q3", "year": 2026, "sources": ["web", "sec_filings"]}


# =========================================================================== the SEC substitute
async def test_apples_fiscal_q3_is_the_sec_release_and_10q_flagged_not_a_transcript(
    fake_sleeper: FakeSleeper,
) -> None:
    """The acceptance criterion: the 8-K path returns provenance and a disclosure flag."""
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3"):
            result = await rig.executor.execute("earnings_transcript", AAPL_Q3)
    data = data_of(result)
    assert result.status is ToolStatus.FALLBACK
    assert (result.served_by, result.confidence_penalty) == ("sec_filings", 0.30)
    assert (data.is_transcript, data.not_a_transcript, data.source_used) == (
        False,
        True,
        "sec_filings",
    )
    assert data.disclosure.startswith("NOT A TRANSCRIPT.")
    assert "web: not_found" in data.disclosure
    assert data.call_date == date(2026, 7, 30)


async def test_the_fiscal_quarter_is_applied_not_the_calendar_one(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3"):
            result = await rig.executor.execute("earnings_transcript", AAPL_Q3)
    period = data_of(result).fiscal_period
    assert period.label == "FY2026Q3"
    assert period.convention == "fiscal_oct_sep"
    assert period.calendar_months == "Apr 2026 - Jun 2026"
    assert (period.start, period.end) == (date(2026, 4, 1), date(2026, 6, 30))
    assert period.calendar_source == "sec_submissions"
    assert period.exact_dates is False


async def test_the_substitute_cites_the_release_and_the_10q_by_accession(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3"):
            result = await rig.executor.execute("earnings_transcript", AAPL_Q3)
    release, quarterly = result.provenance
    assert (release.doc_type, release.tier, release.accession) == (
        DocType.EARNINGS_RELEASE,
        3,
        "0000320193-26-000018",
    )
    assert (quarterly.doc_type, quarterly.tier, quarterly.accession) == (
        DocType.FILING_10Q,
        1,
        "0000320193-26-000020",
    )
    assert quarterly.as_of == date(2026, 6, 27)
    for entry in result.provenance:
        assert entry.url is not None
        assert entry.url.startswith("https://www.sec.gov/Archives/edgar/data/320193/")
        assert entry.raw_hash is not None
        assert entry.retrieved_at is not None


async def test_the_substitute_text_is_the_real_release_and_mdna(fake_sleeper: FakeSleeper) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3"):
            result = await rig.executor.execute("earnings_transcript", AAPL_Q3)
    data = data_of(result)
    releases = [c for c in data.chunks if c.kind == "release_section"]
    mdna = [c for c in data.chunks if c.kind == "mdna_section"]
    assert releases
    assert mdna
    assert "Apple reports third quarter results" in releases[0].text
    assert mdna[0].text.startswith("Item 2. Management")
    assert {c.kind for c in data.chunks} <= {"release_section", "mdna_section"}
    assert [c.document for c in releases] == [0] * len(releases)
    assert [c.document for c in mdna] == [1] * len(mdna)
    assert data.rights.basis == "public_record"
    assert data.rights.store_full_text is True
    assert data.turns_total == 0


async def test_nvidias_release_guidance_is_extracted_with_the_figures_as_written(
    fake_sleeper: FakeSleeper,
) -> None:
    """NVIDIA's real release states next quarter's revenue outlook; the rules find it verbatim."""
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__NVDA_FY2026Q2"):
            result = await rig.executor.execute(
                "earnings_transcript",
                {"ticker": "NVDA", "quarter": "Q2", "year": 2026, "sources": ["sec_filings"]},
            )
    data = data_of(result)
    assert data.fiscal_period.label == "FY2026Q2"
    assert data.fiscal_period.calendar_months == "May 2025 - Jul 2025"
    assert data.fiscal_period.convention == "fiscal_feb_jan"
    assert data.call_date == date(2025, 8, 27)
    revenue = [
        g for g in data.guidance if g.metric_hint == "revenue" and "$54.0 billion" in g.numbers
    ]
    assert revenue, "NVIDIA's third-quarter revenue outlook should be found"
    release_text = {c.chunk_id: c for c in data.chunks}
    for g in data.guidance:
        assert g.speaker is None
        assert g.document in (0, 1)
        assert g.chunk_id in release_text
        chunk = release_text[g.chunk_id]
        assert chunk.char_span[0] <= g.char_span[0] < chunk.char_span[1]
        assert g.text in chunk.text


# =========================================================================== absence and paywall
async def test_fmps_real_402_is_reported_as_paywalled_and_nothing_is_invented(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("fmp__MSFT_FY2026Q4"):
            result = await rig.executor.execute(
                "earnings_transcript",
                {"ticker": "MSFT", "quarter": "Q4", "year": 2026, "sources": ["fmp"]},
            )
        used = rig.governor.remaining("fmp").used["requests"]
    assert result.status is ToolStatus.ERROR
    assert result.data == {}
    assert result.error is not None
    assert "fmp: skipped" in result.error
    assert "HTTP 402" in result.error
    assert "Nothing is invented." in result.error
    assert "test-fmp-key" not in result.error
    assert used == 1  # the paid endpoint was asked once, and counted against FMP's 250/day


async def test_a_quarter_that_ended_but_has_no_release_yet_is_a_real_absence(
    fake_sleeper: FakeSleeper,
) -> None:
    """Apple's FY2026 ended 26 Sep 2026; the 10-K and release come later in October."""
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q4_unreleased"):
            result = await rig.executor.execute(
                "earnings_transcript",
                {"ticker": "AAPL", "quarter": "Q4", "year": 2026, "sources": ["sec_filings"]},
            )
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "AAPL FY2026Q4" in result.error
    assert "sec_filings: not_found" in result.error


async def test_a_quarter_that_has_not_ended_is_not_found_without_asking_any_source(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3") as played:
            result = await rig.executor.execute(
                "earnings_transcript",
                {"ticker": "AAPL", "quarter": "Q1", "year": 2027, "sources": ["sec_filings"]},
            )
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "has not ended yet" in result.error
    assert "Oct 2026 - Dec 2026" in result.error
    paths = [r.url.path for r in played.requests]
    assert not any("Archives" in p for p in paths)  # only the calendar lookup was made


# =========================================================================== pipeline behaviour
async def test_an_identical_call_is_served_from_cache_and_makes_no_request(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3") as played:
            first = await rig.executor.execute("earnings_transcript", AAPL_Q3)
            requests_after_first = len(played.requests)
            second = await rig.executor.execute("earnings_transcript", AAPL_Q3)
        assert (first.cache_hit, second.cache_hit) == (False, True)
        assert len(played.requests) == requests_after_first
        assert data_of(second) == data_of(first)


async def test_the_cache_lifetime_is_ninety_days(fake_sleeper: FakeSleeper) -> None:
    async with make_rig(fake_sleeper) as rig:
        assert rig.cache.ttl_for("earnings_transcript") == 90 * 24 * 3600


async def test_the_tool_resolves_through_the_registry_with_no_executor_level_provider(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        spec = rig.executor._registry.spec("earnings_transcript")
    assert spec.provider is None
    assert spec.cache_class == "earnings_transcript"
    assert spec.timeout_s == 60.0
    assert spec.fallbacks == ("sec_filing_search", "web_search", "vector_db_search")
    assert spec.cost_requests == 0


async def test_the_result_survives_the_pipelines_own_revalidation(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3"):
            result = await rig.executor.execute("earnings_transcript", AAPL_Q3)
    assert data_of(result).model_dump(mode="json") == result.data
    assert result.provenance
    assert result.attempts
    assert result.latency_ms >= 0


async def test_a_malformed_call_is_refused_before_any_request(fake_sleeper: FakeSleeper) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("sec__AAPL_FY2026Q3") as played:
            result = await rig.executor.execute(
                "earnings_transcript", {"ticker": "AAPL", "quarter": "Q5", "year": 2026}
            )
    assert result.status is ToolStatus.ERROR
    assert played.requests == []


# ====================================================================== the web path, synthetic
class _Calendar:
    async def calendar_for(self, ticker: str) -> FiscalCalendar:
        return FiscalCalendar(ticker, 12)


@respx.mock
async def test_synthetic_the_issuer_page_path_through_the_executor(
    fake_sleeper: FakeSleeper,
) -> None:
    """A fictional issuer's page (invented text, test-only allowlist) through the real pipeline."""
    from tests.unit.test_transcript_sources_support import GOOD_TITLE, policy, stand_up_site

    stand_up_site(title=GOOD_TITLE)
    clock = fake_sleeper.clock
    clock._now = datetime(2027, 8, 1, tzinfo=UTC)
    async with httpx.AsyncClient() as client:
        web = IssuerPageSource(PageFetcher(client, clock=clock), policy(), load_publisher_tiering())
        tool = EarningsTranscriptTool(calendars=_Calendar(), web=web, clock=clock)
        registry = ToolRegistry(manifest=load_manifest())
        registry.register(tool)
        executor = ToolExecutor(registry, clock=clock)
        result = await executor.execute(
            "earnings_transcript",
            {"ticker": "NWND", "quarter": "Q2", "year": 2027, "sources": ["web"]},
        )
    data = data_of(result)
    assert result.status is ToolStatus.FALLBACK
    assert (result.served_by, result.confidence_penalty) == ("web", 0.05)
    assert (data.source_used, data.is_transcript, data.not_a_transcript) == ("web", True, False)
    assert data.call_date == date(2027, 7, 29)
    assert data.fiscal_period.label == "FY2027Q2"
    assert data.fiscal_period.calendar_months == "Apr 2027 - Jun 2027"
    pairs = [c for c in data.chunks if c.kind == "qa_pair"]
    assert [c.question_speaker for c in pairs] == ["ELENA VOSS", "TOMAS BRANDT", "RAVI MENON"]
    assert [c.question_affiliation for c in pairs] == [
        "Harbor Securities",
        "Delta Capital",
        "Orchard Research",
    ]
    assert any(g.numbers == ("$425 million", "$445 million") for g in data.guidance)
    assert data.rights.store_full_text is False
    assert data.rights.max_quote_words == 75
    (prov,) = result.provenance
    assert (prov.doc_type, prov.tier) == (DocType.EARNINGS_TRANSCRIPT, 3)
    assert prov.url == "https://www.northwind.example/investor/events/fy-2027/q2-call"
