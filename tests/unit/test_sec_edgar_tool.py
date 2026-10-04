"""Tests for the tool's own logic (:mod:`tools.sec_edgar`), with the network replaced by a stub.

The recorded-traffic behaviour lives in ``tests/component/test_sec_tool.py``. What is tested here is
what a recording cannot easily produce: failures at each stage, the in-process document cache, and
the disclosures the tool makes when a filing does not have what was asked for. A stub client stands
in for :class:`~tools.sec_client.EdgarClient`, so each test states exactly what SEC "returned".
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from ara.errors import (
    DataQualityError,
    EntityNotFoundError,
    FilingNotFoundError,
    ToolAuthError,
    ToolRateLimitError,
    ToolTimeoutError,
)
from ara.models.enums import DocType, ToolStatus
from tests.component.sec_support import CONTACT, sec_settings
from tests.fixtures.tools import FakeClock
from tests.unit.sec_builders import filler, p, strong
from tools.sec_client import EdgarClient
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_index import CompanyRef, FilingRecord, Submissions
from tools.sec_models import SECTION_NAMES, SecFilingArgs, SecFilingData

ACCESSION = "0000000001-26-000001"


class OtherArgs(BaseModel):
    """Arguments belonging to some other tool."""


def record(
    accession: str = ACCESSION, form: str = "10-K", filed: str = "2026-02-20"
) -> FilingRecord:
    return FilingRecord(
        accession=accession,
        form=form,
        filing_date=date.fromisoformat(filed),
        report_date=date(2025, 12, 31),
        primary_document="doc.htm",
        is_inline_xbrl=True,
    )


GOOD_10K = (
    "<html><body>"
    + strong("Item 1. Business")
    + filler(3)
    + strong("Item 1A. Risk Factors")
    + strong("We depend on a small number of suppliers for key components.")
    + filler(2)
    + strong("Our reported results may be restated in future periods.")
    + filler(2)
    + strong("Item 7. Management's Discussion and Analysis")
    + filler(3)
    + "</body></html>"
)


class StubClient:
    """Stands in for :class:`EdgarClient`: counts calls and can fail at a chosen stage."""

    def __init__(
        self,
        html: str = GOOD_10K,
        *,
        filings: tuple[FilingRecord, ...] | None = None,
        fail: dict[str, Exception] | None = None,
        facts: Mapping[str, Any] | None = None,
    ) -> None:
        self.html = html
        self.filings = filings if filings is not None else (record(),)
        self.fail = fail or {}
        self.facts = facts
        self.calls: list[str] = []

    def _maybe_fail(self, stage: str) -> None:
        self.calls.append(stage)
        if stage in self.fail:
            raise self.fail[stage]

    async def resolve_ticker(self, ticker: str) -> CompanyRef:
        self._maybe_fail("resolve")
        return CompanyRef(ticker=ticker.upper(), cik="0000000001", name="Example Corp")

    async def submissions(self, cik: str, **_: Any) -> Submissions:
        self._maybe_fail("submissions")
        return Submissions(cik=cik, name="Example Corp", filings=self.filings, sic="3711")

    async def fetch_filing(self, cik: str, rec: FilingRecord) -> tuple[str, str, bytes]:
        self._maybe_fail("document")
        return (
            f"https://www.sec.gov/Archives/edgar/data/1/{rec.accession}/doc.htm",
            self.html,
            b"raw",
        )

    async def company_facts(self, cik: str) -> Mapping[str, Any]:
        self._maybe_fail("facts")
        return self.facts or {"facts": {}}

    async def company_concept(self, cik: str, concept: str, **_: Any) -> Mapping[str, Any]:
        self._maybe_fail("concept")
        raise FilingNotFoundError("no such concept", tool="sec_filing_search")

    async def aclose(self) -> None:
        self.calls.append("close")


def tool_for(stub: StubClient) -> SecFilingSearchTool:
    return SecFilingSearchTool(stub, clock=FakeClock())  # type: ignore[arg-type]


async def call(tool: SecFilingSearchTool, **args: Any) -> tuple[Any, SecFilingData]:
    args.setdefault("ticker", "EX")
    args.setdefault("filing_type", "10-K")
    result = await tool.run(SecFilingArgs.model_validate(args))
    return result, SecFilingData.model_validate(result.data)


# =========================================================================== errors propagate typed
@pytest.mark.parametrize(
    ("stage", "error"),
    [
        ("resolve", EntityNotFoundError("no such ticker", tool="sec_filing_search")),
        ("submissions", ToolRateLimitError("slow down", tool="sec_filing_search", status_code=429)),
        ("document", ToolAuthError("refused", tool="sec_filing_search", status_code=403)),
        ("document", ToolTimeoutError("too slow", tool="sec_filing_search")),
        ("document", DataQualityError("document is over the cap")),
    ],
)
async def test_a_failure_at_any_stage_reaches_the_executor_unchanged(
    stage: str, error: Exception
) -> None:
    """The tool must not catch, mask or retry: classification is the executor's input."""
    tool = tool_for(StubClient(fail={stage: error}))
    with pytest.raises(type(error)) as caught:
        await call(tool, section="risk_factors")
    assert caught.value is error


async def test_nothing_is_fetched_after_the_ticker_fails_to_resolve() -> None:
    stub = StubClient(fail={"resolve": EntityNotFoundError("x", tool="sec_filing_search")})
    with pytest.raises(EntityNotFoundError):
        await call(tool_for(stub))
    assert stub.calls == ["resolve"]


async def test_a_filing_that_produces_no_text_is_a_data_quality_error() -> None:
    with pytest.raises(DataQualityError, match="no readable text"):
        await call(tool_for(StubClient(html="<html><body></body></html>")), section="outline")


async def test_wrong_argument_type_is_a_defect_not_a_data_condition() -> None:
    """Reaching ``run`` with the wrong model means the pipeline was bypassed."""
    tool = tool_for(StubClient())
    with pytest.raises(TypeError, match="SecFilingArgs"):
        await tool.run(OtherArgs())


# =========================================================================== the in-process cache
async def test_a_second_section_of_the_same_filing_costs_no_second_download() -> None:
    stub = StubClient()
    tool = tool_for(stub)
    await call(tool, section="risk_factors")
    await call(tool, section="mdna")
    await call(tool, section="outline")
    assert stub.calls.count("document") == 1


async def test_different_filings_are_downloaded_separately() -> None:
    stub = StubClient(
        filings=(record(ACCESSION), record("0000000001-25-000001", filed="2025-02-20"))
    )
    tool = tool_for(stub)
    await call(tool, section="outline")
    await call(tool, section="outline", accession="0000000001-25-000001")
    assert stub.calls.count("document") == 2


async def test_the_document_cache_is_bounded() -> None:
    """Only the four most recent filings are held, so a long run cannot accumulate megabytes."""
    accessions = [f"0000000001-2{n}-000001" for n in range(6)]
    stub = StubClient(
        filings=tuple(record(a, filed=f"202{n}-02-20") for n, a in enumerate(accessions))
    )
    tool = tool_for(stub)
    for accession in accessions:
        await call(tool, section="outline", accession=accession)
    assert stub.calls.count("document") == 6
    await call(tool, section="outline", accession=accessions[0])  # evicted: fetched again
    assert stub.calls.count("document") == 7
    await call(tool, section="outline", accession=accessions[-1])  # still held
    assert stub.calls.count("document") == 7


async def test_aclose_releases_the_client() -> None:
    stub = StubClient()
    await tool_for(stub).aclose()
    assert stub.calls == ["close"]


# =========================================================================== disclosures
async def test_asking_for_a_section_the_filing_lacks_is_partial_and_lists_what_it_has() -> None:
    result, data = await call(tool_for(StubClient()), section="segment_note")
    assert result.status is ToolStatus.PARTIAL
    assert data.section is None
    assert any("segment note" in note.lower() for note in data.notes)

    result, data = await call(tool_for(StubClient()), section="controls")
    assert result.status is ToolStatus.PARTIAL
    note = " ".join(data.notes)
    assert "controls" in note
    assert "risk_factors" in note, "the note lists the sections that were located"


async def test_a_10k_whose_items_cannot_be_recognised_says_so() -> None:
    html = "<html><body>" + filler(6) + "</body></html>"
    result, data = await call(tool_for(StubClient(html=html)), section="outline")
    assert data.outline == ()
    assert any("No Items could be recognised" in note for note in data.notes)
    assert result.status is ToolStatus.OK


async def test_full_text_is_available_even_when_no_items_are_recognised() -> None:
    html = "<html><body>" + filler(6) + "</body></html>"
    result, data = await call(tool_for(StubClient(html=html)), section="full")
    assert data.section is not None
    assert data.section.key == "full"
    assert result.status is ToolStatus.OK


async def test_a_risk_section_with_no_emphasis_is_returned_whole_and_says_it_could_not_split() -> (
    None
):
    html = (
        "<html><body>"
        + strong("Item 1A. Risk Factors")
        + p("We depend on a small number of suppliers for key components.")
        + filler(3)
        + strong("Item 7. Management's Discussion and Analysis")
        + filler(2)
        + "</body></html>"
    )
    _, data = await call(tool_for(StubClient(html=html)), section="risk_factors")
    assert data.section is not None
    assert data.section.split_method == "none"
    assert any("could not be separated" in note for note in data.notes)
    assert data.section.chunks[0].kind == "section"


async def test_an_offset_beyond_the_end_is_disclosed_not_an_error() -> None:
    _, data = await call(tool_for(StubClient()), section="risk_factors", chunk_offset=99)
    assert data.section is not None
    assert data.section.chunks == ()
    assert any("past the end" in note for note in data.notes)


async def test_the_default_section_returns_an_outline_and_no_text() -> None:
    result, data = await call(tool_for(StubClient()))
    assert data.section is None
    assert {item.key for item in data.outline} >= {"business", "risk_factors", "mdna"}
    assert result.provenance[0].snippet is None


async def test_an_unrequested_document_is_not_downloaded_when_only_numbers_are_wanted() -> None:
    stub = StubClient()
    await call(tool_for(stub), concepts=["Revenues", "Assets"])
    assert "document" not in stub.calls
    assert "facts" in stub.calls


async def test_a_single_unknown_concept_is_missing_not_an_error() -> None:
    """The single-concept endpoint answers 404 for a tag the company never used."""
    result, data = await call(tool_for(StubClient()), concepts=["NoSuchTag"])
    assert data.xbrl_missing_concepts == ("NoSuchTag",)
    assert result.status is ToolStatus.PARTIAL


async def test_a_repeated_concept_is_requested_once_through_the_cheap_single_endpoint() -> None:
    """Two identical names are one concept: one small request, not the whole facts file."""
    stub = StubClient()
    await call(tool_for(stub), concepts=["Revenues", "Revenues"])
    assert stub.calls.count("concept") == 1
    assert "facts" not in stub.calls


async def test_provenance_carries_the_clock_time_and_period() -> None:
    result, data = await call(tool_for(StubClient()), section="risk_factors")
    for entry in result.provenance:
        assert entry.retrieved_at == FakeClock().now()
        assert entry.as_of == date(2025, 12, 31)
        assert entry.doc_type is DocType.FILING_10K
        assert entry.char_span is not None
        assert entry.snippet
    assert data.section is not None
    assert len(result.provenance) == len(data.section.chunks) == 2


async def test_each_returned_chunk_has_its_own_provenance_snippet_matching_its_opening() -> None:
    result, data = await call(tool_for(StubClient()), section="risk_factors")
    assert data.section is not None
    for chunk, entry in zip(data.section.chunks, result.provenance, strict=True):
        assert entry.snippet == chunk.text[:300]
        assert entry.char_span == (chunk.char_span[0], chunk.char_span[0] + len(entry.snippet))


# =========================================================================== the tool's contract
def test_the_tool_declares_the_operational_profile_the_manifest_expects() -> None:
    assert SecFilingSearchTool.name == "sec_filing_search"
    assert SecFilingSearchTool.provider == "sec"
    assert SecFilingSearchTool.cache_class == "sec_filing"
    assert SecFilingSearchTool.timeout_s == 45.0
    assert SecFilingSearchTool.fallbacks == ("financial_data_api", "web_search", "vector_db_search")


def test_the_description_says_when_to_use_the_tool_and_when_not_to() -> None:
    """Prompt engineering is part of the contract (Blueprint §6): both halves must be present."""
    text = SecFilingSearchTool.description.lower()
    assert "audited" in text
    assert "do not use" in text
    assert "outline" in text


def test_the_argument_schema_matches_the_source_tables_required_fields() -> None:
    """Source A2.4: ``ticker`` and ``filing_type`` required, ``year`` optional (ledger row A-17)."""
    schema = SecFilingSearchTool.argument_schema()
    assert sorted(schema["required"]) == ["filing_type", "ticker"]
    properties = schema["properties"]
    assert {"ticker", "filing_type", "year"} <= set(properties)
    assert {"section", "accession"} <= set(properties), (
        "the optional extensions from the P07 prompt"
    )
    assert "year" not in schema["required"]


def test_filing_type_is_exactly_the_four_forms_in_the_source() -> None:
    schema = SecFilingSearchTool.argument_schema()
    filing_type = schema["properties"]["filing_type"]
    assert filing_type["enum"] == ["10-K", "10-Q", "8-K", "DEF 14A"]


def test_the_published_schema_is_strict_for_function_calling() -> None:
    published = SecFilingSearchTool.published_schema()
    assert published["additionalProperties"] is False
    assert set(published["required"]) == set(published["properties"])


def test_every_section_name_is_offered_in_the_schema() -> None:
    enum = SecFilingSearchTool.argument_schema()["properties"]["section"]
    options = (
        enum["enum"] if "enum" in enum else [v for a in enum["anyOf"] for v in a.get("enum", [])]
    )
    assert set(options) == set(SECTION_NAMES)


def test_the_result_schema_can_be_generated() -> None:
    schema = SecFilingSearchTool.result_schema()
    assert {"company", "filing", "outline", "section", "xbrl"} <= set(schema["properties"])


@pytest.mark.parametrize(
    "bad",
    [
        {"ticker": "", "filing_type": "10-K"},
        {"ticker": "A" * 17, "filing_type": "10-K"},
        {"ticker": "TS LA", "filing_type": "10-K"},
        {"ticker": "TSLA", "filing_type": "10-K/A"},
        {"ticker": "TSLA", "filing_type": "S-1"},
        {"ticker": "TSLA", "filing_type": "10-K", "year": 1993},
        {"ticker": "TSLA", "filing_type": "10-K", "year": 2101},
        {"ticker": "TSLA", "filing_type": "10-K", "section": "everything"},
        {"ticker": "TSLA", "filing_type": "10-K", "accession": "123"},
        {"ticker": "TSLA", "filing_type": "10-K", "max_chars": 10},
        {"ticker": "TSLA", "filing_type": "10-K", "max_chars": 10_000_000},
        {"ticker": "TSLA", "filing_type": "10-K", "chunk_offset": -1},
        {"ticker": "TSLA", "filing_type": "10-K", "concepts": ["A"] * 21},
        {"ticker": "TSLA", "filing_type": "10-K", "unexpected": "field"},
        {"filing_type": "10-K"},
        {"ticker": "TSLA"},
    ],
)
def test_malformed_arguments_are_rejected(bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        SecFilingArgs.model_validate(bad)


@pytest.mark.parametrize("ticker", ["TSLA", "BRK-B", "BRK.B", "a", "RDS.A"])
def test_realistic_tickers_are_accepted(ticker: str) -> None:
    assert SecFilingArgs.model_validate({"ticker": ticker, "filing_type": "10-K"}).ticker == ticker


def test_a_real_client_can_be_constructed_for_the_tool() -> None:
    """Wiring check: the tool accepts the production client type, not just the stub."""
    client = EdgarClient(sec_settings())
    assert SecFilingSearchTool(client).name == "sec_filing_search"
    assert CONTACT in client.user_agent


async def test_the_factory_builds_a_working_tool_with_the_production_client() -> None:
    """``create`` is how the graph assembles T01: one call, configuration in, tool out."""
    tool = SecFilingSearchTool.create(sec_settings(), clock=FakeClock())
    assert isinstance(tool, SecFilingSearchTool)
    await tool.aclose()


def test_the_factory_refuses_to_build_without_a_contact_address() -> None:
    """No address, no tool: there is no way to get an undeclared EDGAR client."""
    from ara.errors import ConfigError

    with pytest.raises(ConfigError, match="SEC_CONTACT_EMAIL"):
        SecFilingSearchTool.create(sec_settings(sec_contact_email=None))
