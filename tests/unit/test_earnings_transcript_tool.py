"""The ``earnings_transcript`` chain: order, disclosure, status, penalty, never a fabricated text.

Sources are **scripted doubles** (CLAUDE.md section 0.2 allows doubles under ``tests/``): each
returns or raises what the test scripts, so the tool's *decisions* - which source is tried next,
what is flagged ``not_a_transcript``, what a fallback costs - are tested with exact control. What
the real sources return is tested against recordings in ``test_transcript_sources.py`` and
``tests/component/test_transcript_tool.py``. Transcript text here is the invented fixtures.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import ValidationError

from ara.errors import (
    AraError,
    ConfigError,
    DataQualityError,
    EntityNotFoundError,
    FilingNotFoundError,
    LLMError,
    QuotaExhaustedError,
    ToolAuthError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.fiscal import FiscalCalendar
from ara.models.enums import DocType, ToolStatus
from tests.fixtures.tools import FakeClock
from tools.earnings_transcript import EarningsTranscriptTool
from tools.sec_index import CompanyRef
from tools.sec_models import TextChunk
from tools.transcript_guidance import GuidanceProposal
from tools.transcript_models import EarningsTranscriptArgs, EarningsTranscriptData
from tools.transcript_parse import RawTranscript
from tools.transcript_sec import SecSubstitute, SubstituteDocument

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "earnings_transcript"
STANDALONE = (FIXTURES / "standalone_layout.txt").read_text(encoding="utf-8")
NOW = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
ARGS = {"ticker": "NWND", "quarter": "Q2", "year": 2026}  # April-June 2026: ended


def raw(label: str = "Test source") -> RawTranscript:
    return RawTranscript(
        text=STANDALONE, call_date=date(2026, 7, 29), url="https://example.test/call", label=label
    )


class Calendars:
    def __init__(self, error: AraError | None = None) -> None:
        self._error = error

    async def calendar_for(self, ticker: str) -> FiscalCalendar:
        if self._error is not None:
            raise self._error
        return FiscalCalendar(ticker, 12)


class Source:
    """Returns or raises what it was scripted with, and counts its calls."""

    def __init__(self, outcome: object) -> None:
        self.outcome = outcome
        self.calls = 0

    async def fetch(self, *_: object, **__: object) -> object:
        self.calls += 1
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    async def find_transcript(self, *_: object) -> object:
        return await self.fetch()


def release_document() -> SubstituteDocument:
    text = (
        "Exhibit 99.1\nNorthwind reports second quarter results\n"
        "We expect revenue to be between $9 billion and $10 billion in the next quarter."
    )
    return SubstituteDocument(
        kind="earnings_release",
        label="Northwind earnings release (EX-99.1, 8-K 2026-07-29)",
        url="https://www.sec.gov/Archives/edgar/data/1/000000000126000001/ex99.htm",
        accession="0000000001-26-000001",
        form="8-K",
        filing_date=date(2026, 7, 29),
        report_date=date(2026, 7, 29),
        chunks=(TextChunk(index=0, kind="section", text=text, char_span=(0, len(text))),),
        note="Financial statement tables are omitted; this is the narrative only.",
    )


def mdna_document() -> SubstituteDocument:
    text = "Item 2. Management's Discussion and Analysis\nRevenue grew nine percent."
    return SubstituteDocument(
        kind="mdna",
        label="Northwind 10-Q MD&A (filed 2026-07-30)",
        url="https://www.sec.gov/Archives/edgar/data/1/000000000126000002/q.htm",
        accession="0000000001-26-000002",
        form="10-Q",
        filing_date=date(2026, 7, 30),
        report_date=date(2026, 6, 30),
        chunks=(TextChunk(index=0, kind="section", text=text, char_span=(100, 100 + len(text))),),
        note="Covers the quarter ended 2026-06-30.",
    )


def substitute(*documents: SubstituteDocument) -> SecSubstitute:
    return SecSubstitute(
        company=CompanyRef(ticker="NWND", cik="0000000001", name="Northwind Instruments Inc."),
        call_date=date(2026, 7, 29),
        documents=documents or (release_document(), mdna_document()),
        notes=(),
    )


def tool(
    *,
    fmp: object = None,
    web: object = None,
    sec: object = None,
    memory: object = None,
    proposer: object = None,
    calendars: object = None,
    clock: FakeClock | None = None,
) -> EarningsTranscriptTool:
    return EarningsTranscriptTool(
        calendars=cast(Any, calendars or Calendars()),
        fmp=cast(Any, fmp),
        web=cast(Any, web),
        sec=cast(Any, sec),
        memory=cast(Any, memory),
        proposer=cast(Any, proposer),
        clock=clock or FakeClock(NOW),
    )


async def run(t: EarningsTranscriptTool, **more: object):  # type: ignore[no-untyped-def]
    result = await t.run(EarningsTranscriptArgs.model_validate({**ARGS, **more}))
    return result, EarningsTranscriptData.model_validate(result.data)


# =========================================================================== a transcript
async def test_a_transcript_from_the_primary_is_ok_with_no_penalty_and_no_fallback() -> None:
    fmp = Source(raw("Financial Modeling Prep earnings-call transcript"))
    web = Source(raw())
    result, data = await run(tool(fmp=fmp, web=web))
    assert result.status is ToolStatus.OK
    assert (result.confidence_penalty, result.served_by) == (0.0, None)
    assert (data.source_used, data.is_transcript, data.not_a_transcript) == ("fmp", True, False)
    assert web.calls == 0
    assert [(a.source, a.status) for a in data.attempts] == [("fmp", "ok")]


async def test_the_result_carries_structure_guidance_rights_and_the_fiscal_period() -> None:
    _, data = await run(tool(fmp=Source(raw())))
    assert {c.kind for c in data.chunks} == {"prepared_remarks", "qa_pair"}
    assert sum(1 for c in data.chunks if c.kind == "qa_pair") == 3
    assert data.turns_total == 20
    assert any(g.numbers == ("$425 million", "$445 million") for g in data.guidance)
    assert data.guidance_method == "rules"
    assert data.fiscal_period.label == "FY2026Q2"
    assert data.fiscal_period.calendar_months == "Apr 2026 - Jun 2026"
    assert data.fiscal_period.exact_dates is False
    assert data.fiscal_period.calendar_source == "sec_submissions"
    assert (data.requested_quarter, data.requested_year) == ("Q2", 2026)
    assert data.rights.max_quote_words == 75
    assert data.rights.store_full_text is False
    assert data.call_date == date(2026, 7, 29)
    assert data.retrieved_at == NOW


async def test_provenance_cites_the_transcript_with_a_hash_a_date_and_the_management_tier() -> None:
    result, _ = await run(tool(fmp=Source(raw())))
    (prov,) = result.provenance
    assert (prov.doc_type, prov.tier, prov.url) == (
        DocType.EARNINGS_TRANSCRIPT,
        3,
        "https://example.test/call",
    )
    assert prov.as_of == date(2026, 7, 29)
    assert prov.retrieved_at == NOW
    assert prov.raw_hash is not None
    assert len(prov.raw_hash) == 64
    assert prov.snippet


async def test_the_disclosure_of_a_transcript_states_the_source_and_the_quote_limit() -> None:
    _, data = await run(tool(fmp=Source(raw())))
    assert "Verbatim transcript from Financial Modeling Prep" in data.disclosure
    assert "limited to 75 words" in data.disclosure
    assert "NOT A TRANSCRIPT" not in data.disclosure


# =========================================================================== fallbacks
async def test_a_paywalled_primary_falls_to_the_issuer_page_and_the_fallback_is_disclosed() -> None:
    fmp = Source(
        ToolAuthError("FMP's plan does not include transcripts", tool="t", status_code=402)
    )
    result, data = await run(tool(fmp=fmp, web=Source(raw("Northwind investor relations page"))))
    assert result.status is ToolStatus.FALLBACK
    assert (result.served_by, result.confidence_penalty) == ("web", 0.05)
    assert [(a.source, a.status) for a in data.attempts] == [("fmp", "skipped"), ("web", "ok")]
    assert "does not include transcripts" in (data.attempts[0].message or "")
    assert data.is_transcript
    assert data.source_label == "Northwind investor relations page"


async def test_with_no_transcript_anywhere_the_sec_substitute_is_flagged_not_a_transcript() -> None:
    """The acceptance criterion: the 8-K path returns provenance and a disclosure flag."""
    fmp = Source(ToolAuthError("paywalled (HTTP 402)", tool="t", status_code=402))
    web = Source(FilingNotFoundError("no reviewed issuer transcript page", tool="t"))
    result, data = await run(tool(fmp=fmp, web=web, sec=Source(substitute())))
    assert result.status is ToolStatus.FALLBACK
    assert (result.served_by, result.confidence_penalty) == ("sec_filings", 0.30)
    assert (data.is_transcript, data.not_a_transcript) == (False, True)
    assert data.source_used == "sec_filings"
    assert data.disclosure.startswith("NOT A TRANSCRIPT.")
    assert "fmp: skipped" in data.disclosure
    assert "web: not_found" in data.disclosure
    assert "no analyst questions" in data.disclosure
    assert "whole fiscal year" in data.disclosure
    assert data.turns_total == 0


async def test_the_sec_substitute_cites_each_document_with_its_accession_and_tier() -> None:
    result, data = await run(tool(sec=Source(substitute())), sources=["sec_filings"])
    release, mdna = result.provenance
    assert (release.doc_type, release.tier, release.accession) == (
        DocType.EARNINGS_RELEASE,
        3,
        "0000000001-26-000001",
    )
    assert (mdna.doc_type, mdna.tier, mdna.accession) == (
        DocType.FILING_10Q,
        1,
        "0000000001-26-000002",
    )
    assert release.as_of == date(2026, 7, 29)
    assert mdna.as_of == date(2026, 6, 30)  # the period of report
    assert all(p.raw_hash and p.url for p in result.provenance)
    assert data.document_urls == (release.url, mdna.url)
    assert data.rights.store_full_text is True
    assert data.rights.max_quote_words is None
    assert data.rights.basis == "public_record"


async def test_a_substitute_never_carries_transcript_chunks() -> None:
    _, data = await run(tool(sec=Source(substitute())), sources=["sec_filings"])
    assert {c.kind for c in data.chunks} == {"release_section", "mdna_section"}
    assert [c.document for c in data.chunks] == [0, 1]
    assert [c.chunk_id for c in data.chunks] == ["rel-001", "mda-001"]
    assert all(c.speakers == () for c in data.chunks)


async def test_guidance_in_the_release_cites_its_document_and_chunk() -> None:
    _, data = await run(tool(sec=Source(substitute())), sources=["sec_filings"])
    (g,) = data.guidance
    assert g.numbers == ("$9 billion", "$10 billion")
    assert (g.document, g.chunk_id, g.speaker) == (0, "rel-001", None)
    release_text = release_document().chunks[0].text
    assert release_text[g.char_span[0] : g.char_span[1]] == g.text


async def test_a_10k_mdna_for_a_fourth_quarter_says_it_covers_the_whole_year() -> None:
    annual = replace(
        mdna_document(),
        form="10-K",
        note="Covers the whole fiscal year, not the fourth quarter alone.",
    )
    result, data = await run(
        tool(sec=Source(substitute(release_document(), annual))), sources=["sec_filings"]
    )
    assert result.provenance[1].doc_type is DocType.FILING_10K
    assert "whole fiscal year" in data.disclosure
    assert any("whole fiscal year" in n for n in data.notes)


async def test_the_prompts_order_is_available_through_sources_and_skips_the_web() -> None:
    web = Source(raw())
    _, data = await run(
        tool(fmp=Source(ToolAuthError("402", tool="t")), web=web, sec=Source(substitute())),
        sources=["fmp", "sec_filings", "web", "memory"],
    )
    assert data.source_used == "sec_filings"
    assert web.calls == 0


# =========================================================================== never fabricated
async def test_text_that_is_not_a_transcript_is_rejected_and_the_chain_moves_on() -> None:
    """A press release returned as 'a transcript' must never be presented as one."""
    not_a_call = RawTranscript(
        text="Revenue grew 9%.\nGross margin was 51.8%.\nThis is a press release.",
        call_date=None,
        url="https://example.test/pr",
        label="x",
    )
    result, data = await run(tool(fmp=Source(not_a_call), sec=Source(substitute())))
    assert [(a.source, a.status) for a in data.attempts][:1] == [("fmp", "rejected")]
    assert data.source_used == "sec_filings"
    assert data.not_a_transcript
    assert result.status is ToolStatus.FALLBACK


async def test_when_every_source_fails_the_call_raises_and_returns_nothing() -> None:
    fmp = Source(ToolAuthError("paywalled (HTTP 402)", tool="t"))
    web = Source(FilingNotFoundError("page is for another quarter", tool="t"))
    sec = Source(FilingNotFoundError("no 8-K on file", tool="t"))
    with pytest.raises(FilingNotFoundError) as raised:
        await run(tool(fmp=fmp, web=web, sec=sec))
    message = str(raised.value)
    assert "no earnings-call transcript or substitute for NWND FY2026Q2" in message
    assert "fmp: skipped" in message
    assert "web: not_found" in message
    assert "sec_filings: not_found" in message
    assert "memory: skipped" in message
    assert "Nothing is invented." in message
    assert len(message) <= 1200


async def test_memory_is_reported_unavailable_until_p15_and_never_faked() -> None:
    with pytest.raises(FilingNotFoundError) as raised:
        await run(tool(), sources=["memory"])
    assert "not available yet (it is built in P15)" in str(raised.value)


async def test_a_memory_hit_is_a_transcript_from_memory_with_its_own_penalty() -> None:
    result, data = await run(tool(memory=Source(raw("ARA-1 memory"))), sources=["memory"])
    assert (data.source_used, data.is_transcript) == ("memory", True)
    assert (result.status, result.confidence_penalty) == (ToolStatus.FALLBACK, 0.15)
    assert "Retrieved from ARA-1 memory" in data.disclosure
    assert data.rights.store_full_text is False


async def test_a_memory_miss_is_not_found_not_an_empty_success() -> None:
    with pytest.raises(FilingNotFoundError) as raised:
        await run(tool(memory=Source(None)), sources=["memory"])
    assert "memory holds no transcript for NWND FY2026Q2" in str(raised.value)


async def test_a_source_that_is_not_configured_is_skipped_not_a_crash() -> None:
    with pytest.raises(FilingNotFoundError) as raised:
        await run(tool(), sources=["fmp", "web", "sec_filings"])
    for source in ("fmp", "web", "sec_filings"):
        assert f"{source}: skipped" in str(raised.value)


# =========================================================================== quarter handling
async def test_a_quarter_that_has_not_ended_is_not_found_and_no_source_is_asked() -> None:
    fmp, sec = Source(raw()), Source(substitute())
    with pytest.raises(FilingNotFoundError) as raised:
        await run(tool(fmp=fmp, sec=sec), quarter="Q1", year=2027)  # Jan-Mar 2027
    assert "has not ended yet" in str(raised.value)
    assert "Jan 2027 - Mar 2027" in str(raised.value)
    assert (fmp.calls, sec.calls) == (0, 0)


async def test_the_quarter_is_resolved_through_the_companys_calendar_not_the_calendar_year() -> (
    None
):
    class AppleLike:
        async def calendar_for(self, ticker: str) -> FiscalCalendar:
            return FiscalCalendar(ticker, 9)

    _, data = await run(tool(fmp=Source(raw()), calendars=AppleLike()), quarter="Q1", year=2026)
    assert data.fiscal_period.calendar_months == "Oct 2025 - Dec 2025"
    assert data.fiscal_period.convention == "fiscal_oct_sep"


async def test_an_unknown_company_propagates_as_an_entity_error() -> None:
    calendars = Calendars(EntityNotFoundError("SEC lists no registrant", tool="t"))
    with pytest.raises(EntityNotFoundError):
        await run(tool(fmp=Source(raw()), calendars=calendars))


async def test_an_unreadable_fiscal_year_end_is_an_error_not_a_guessed_december() -> None:
    calendars = Calendars(DataQualityError("cannot read a fiscal year-end"))
    with pytest.raises(DataQualityError):
        await run(tool(fmp=Source(raw()), calendars=calendars))


# =========================================================================== classification
@pytest.mark.parametrize(
    ("error", "status"),
    [
        (FilingNotFoundError("x", tool="t"), "not_found"),
        (EntityNotFoundError("x", tool="t"), "not_found"),
        (DataQualityError("x"), "rejected"),
        (ConfigError("x"), "skipped"),
        (QuotaExhaustedError("x", tool="t"), "skipped"),
        (ToolAuthError("x", tool="t"), "skipped"),
        (ToolTimeoutError("x", tool="t"), "error"),
        (ToolUnavailableError("x", tool="t"), "error"),
    ],
)
async def test_each_kind_of_failure_is_classified_in_the_attempts(
    error: AraError, status: str
) -> None:
    _, data = await run(tool(fmp=Source(error), web=Source(raw())))
    assert data.attempts[0].status == status
    assert data.attempts[0].error_class == error.error_class.value
    assert data.source_used == "web"


async def test_a_defect_that_is_not_a_typed_error_is_not_swallowed() -> None:
    with pytest.raises(ZeroDivisionError):
        await run(tool(fmp=Source(ZeroDivisionError("bug")), web=Source(raw())))


# =========================================================================== size cap
async def test_the_character_cap_drops_trailing_chunks_and_counts_them() -> None:
    _, data = await run(tool(fmp=Source(raw())), max_chars=2_000)
    assert data.omitted_chunks > 0
    assert sum(len(c.text) for c in data.chunks) <= 2_000 or len(data.chunks) == 1
    assert data.chunks[0].chunk_id == "pr-001"
    _, full = await run(tool(fmp=Source(raw())), max_chars=400_000)
    assert full.omitted_chunks == 0
    assert len(full.chunks) == len(data.chunks) + data.omitted_chunks


# =========================================================================== the LLM pass
class Proposer:
    def __init__(
        self, items: list[GuidanceProposal] | None = None, error: Exception | None = None
    ) -> None:
        self.items = items or []
        self.error = error
        self.truncated = False
        self.invalid = 0

    async def propose(self, management_text: str) -> list[GuidanceProposal]:
        if self.error is not None:
            raise self.error
        return self.items


async def test_a_verified_llm_proposal_is_added_and_marks_the_method() -> None:
    quote = (
        "Legacy price increases averaged low single digits, and they are included in the "
        "margin outlook we gave."
    )
    proposer = Proposer([GuidanceProposal(quote=quote, metric="pricing")])
    _, data = await run(tool(fmp=Source(raw()), proposer=proposer))
    assert data.guidance_method == "rules+llm"
    assert any(g.text == quote and g.method == "rules+llm" for g in data.guidance)
    assert data.guidance_rejected == 0


async def test_an_unverifiable_llm_proposal_is_discarded_counted_and_noted() -> None:
    proposer = Proposer(
        [GuidanceProposal(quote="We expect revenue of $999 billion next year, easily.")]
    )
    result, data = await run(tool(fmp=Source(raw()), proposer=proposer))
    assert data.guidance_rejected == 1
    assert data.guidance_method == "rules"
    assert any("1 model suggestion(s) were discarded" in n for n in data.notes)
    assert not any("$999" in g.text for g in data.guidance)
    assert result.status is ToolStatus.OK


async def test_an_llm_outage_leaves_the_rules_guidance_and_says_so() -> None:
    proposer = Proposer(error=LLMError("groq is down", provider="groq"))
    _, data = await run(tool(fmp=Source(raw()), proposer=proposer))
    assert data.guidance_method == "rules"
    assert any("LLM-assisted guidance was unavailable" in n for n in data.notes)
    assert data.guidance


async def test_a_truncated_model_input_is_disclosed() -> None:
    proposer = Proposer()
    proposer.truncated = True
    _, data = await run(tool(fmp=Source(raw()), proposer=proposer))
    assert any("longer than the model was shown" in n for n in data.notes)


# =========================================================================== arguments and wiring
@pytest.mark.parametrize(
    "bad",
    [
        {"ticker": "", "quarter": "Q1", "year": 2026},
        {"ticker": "MSFT", "quarter": "Q5", "year": 2026},
        {"ticker": "MSFT", "quarter": "q1", "year": 2026},
        {"ticker": "MSFT", "quarter": "1", "year": 2026},
        {"ticker": "MSFT", "quarter": "Q1", "year": 1990},
        {"ticker": "MSFT", "quarter": "Q1", "year": 2101},
        {"ticker": "MS FT!", "quarter": "Q1", "year": 2026},
        {"ticker": "MSFT", "quarter": "Q1", "year": 2026, "sources": []},
        {"ticker": "MSFT", "quarter": "Q1", "year": 2026, "sources": ["fmp", "fmp"]},
        {"ticker": "MSFT", "quarter": "Q1", "year": 2026, "sources": ["bing"]},
        {"ticker": "MSFT", "quarter": "Q1", "year": 2026, "max_chars": 100},
        {"ticker": "MSFT", "quarter": "Q1", "year": 2026, "surprise": 1},
        {"quarter": "Q1", "year": 2026},
    ],
)
def test_malformed_arguments_are_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        EarningsTranscriptArgs.model_validate(bad)


def test_the_documented_defaults_and_ticker_normalisation() -> None:
    args = EarningsTranscriptArgs(ticker=" brk-b ", quarter="Q3", year=2026)
    assert args.ticker == "BRK-B"
    assert args.sources == ("fmp", "web", "sec_filings", "memory")
    assert args.max_chars == 60_000


def test_the_input_schema_has_the_documented_required_fields() -> None:
    schema = EarningsTranscriptArgs.model_json_schema()
    assert set(schema["required"]) == {"ticker", "quarter", "year"}
    assert schema["properties"]["quarter"]["enum"] == ["Q1", "Q2", "Q3", "Q4"]
    assert "FISCAL" in schema["properties"]["quarter"]["description"]


def test_a_tool_declares_no_executor_provider_so_each_source_meters_its_own() -> None:
    assert EarningsTranscriptTool.provider is None
    assert EarningsTranscriptTool.cost_requests == 0
    assert EarningsTranscriptTool.cache_class == "earnings_transcript"
    assert EarningsTranscriptTool.timeout_s == 60.0


async def test_the_description_tells_the_model_the_substitute_is_not_a_transcript() -> None:
    description = EarningsTranscriptTool.description
    assert "FISCAL quarter" in description
    assert "not_a_transcript" in description
    assert "must repeat" in description


async def test_a_wrong_argument_type_is_a_programming_error() -> None:
    from tools.search_models import DateRange

    with pytest.raises(TypeError, match="EarningsTranscriptArgs"):
        await tool().run(DateRange(start=date(2026, 10, 1)))


def test_the_result_flags_must_be_opposites_and_a_substitute_cannot_hold_transcript_chunks() -> (
    None
):
    base: dict[str, Any] = {
        "ticker": "X",
        "requested_quarter": "Q1",
        "requested_year": 2026,
        "fiscal_period": {
            "label": "FY2026Q1",
            "start": "2026-01-01",
            "end": "2026-03-31",
            "convention": "calendar_jan_dec",
            "calendar_months": "Jan 2026 - Mar 2026",
            "exact_dates": False,
            "calendar_source": "test",
        },
        "source_used": "fmp",
        "source_label": "x",
        "disclosure": "x",
        "document_urls": [],
        "rights": {"basis": "b", "store_full_text": False, "note": "n"},
        "chunks": [],
        "turns_total": 0,
        "guidance": [],
        "guidance_method": "rules",
        "attempts": [],
        "retrieved_at": NOW.isoformat(),
    }
    with pytest.raises(ValidationError, match="opposites"):
        EarningsTranscriptData.model_validate(
            {**base, "is_transcript": True, "not_a_transcript": True}
        )
    chunk = {
        "chunk_id": "pr-001",
        "kind": "prepared_remarks",
        "speakers": ["A"],
        "text": "t",
        "char_span": [0, 1],
        "words": 1,
    }
    with pytest.raises(ValidationError, match="cannot carry transcript chunks"):
        EarningsTranscriptData.model_validate(
            {**base, "is_transcript": False, "not_a_transcript": True, "chunks": [chunk]}
        )


async def test_proposals_the_model_got_the_wrong_shape_are_counted_with_the_rejected() -> None:
    proposer = Proposer()
    proposer.invalid = 3
    _, data = await run(tool(fmp=Source(raw()), proposer=proposer))
    assert data.guidance_rejected == 3
    assert any("3 model suggestion(s) were discarded" in n for n in data.notes)
