"""Argument and result models for ``sec_filing_search`` (T01; docs/tools/sec_filing_search.md).

The argument model is the schema the language model sees, so its field descriptions are prompt
engineering, not documentation: they say *when* each field matters and what the model should expect
back. ``ticker`` and ``filing_type`` are required and ``year`` optional, matching the source's own
example schema (ledger row A-17); ``section``, ``accession``, ``max_chars`` and ``concepts`` are the
optional extensions the P07 prompt adds. Required fields are never removed or retyped (PRD §19).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from ara.models.base import AraModel
from tools.sec_xbrl import XbrlSeries

__all__ = [
    "SECTION_NAMES",
    "CompanyInfo",
    "FilingInfo",
    "FilingSummary",
    "SecFilingArgs",
    "SecFilingData",
    "SectionOutline",
    "SectionPayload",
    "SplitMethod",
    "TextChunk",
]

FilingType = Literal["10-K", "10-Q", "8-K", "DEF 14A"]
SectionName = Literal[
    "outline",
    "full",
    "business",
    "risk_factors",
    "mdna",
    "market_risk",
    "financial_statements",
    "segment_note",
    "legal_proceedings",
    "properties",
    "cybersecurity",
    "controls",
    "exhibits",
]
SECTION_NAMES: tuple[str, ...] = get_args(SectionName)
SplitMethod = Literal["risk_factor_headings", "none", "whole"]

DEFAULT_MAX_CHARS = 40_000


class SecFilingArgs(BaseModel):
    """Arguments for ``sec_filing_search``."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ticker: str = Field(
        min_length=1,
        max_length=16,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,15}$",
        description="Stock ticker symbol, e.g. TSLA. Resolved to a CIK from SEC's own registry.",
    )
    filing_type: FilingType = Field(
        description="Form to retrieve: 10-K annual report, 10-Q quarterly report, 8-K current "
        "report, or DEF 14A proxy statement."
    )
    year: int | None = Field(
        default=None,
        ge=1994,
        le=2100,
        description="Fiscal period year for 10-K/10-Q (the year the period of report ends in; a "
        "fiscal year ending 25 Jan 2026 is 2026), or filing year for 8-K/DEF 14A. Omit for the "
        "most recent filing.",
    )
    section: SectionName | None = Field(
        default=None,
        description="Which part of the filing to return. 'outline' lists the Items and their sizes "
        "without text (the default). 'risk_factors' returns each risk factor as its own chunk; "
        "'mdna', 'business', 'financial_statements', 'segment_note' and the others return that "
        "section; 'full' returns the start of the whole document. When 'concepts' is given and "
        "'section' is omitted, no document is downloaded.",
    )
    accession: str | None = Field(
        default=None,
        pattern=r"^\d{10}-\d{2}-\d{6}$",
        description="Exact accession number (e.g. 0001628280-26-003952) to retrieve a specific "
        "filing, such as one of several 10-Qs or 8-Ks in a year. Overrides 'year'.",
    )
    max_chars: int = Field(
        default=DEFAULT_MAX_CHARS,
        ge=1_000,
        le=200_000,
        description="Upper bound on the characters of filing text returned. Larger sections are "
        "truncated at a paragraph boundary and flagged truncated.",
    )
    chunk_offset: int = Field(
        default=0,
        ge=0,
        description="Index of the first chunk to return, for paging through a section that did not "
        "fit in max_chars. Use the previous result's next_chunk_offset.",
    )
    concepts: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Optional XBRL concept names (e.g. 'Revenues', "
        "'RevenueFromContractWithCustomerExcludingAssessedTax') whose standardised values the "
        "filing reports. Each value lists every filing that reported it, so a restatement shows.",
    )


class CompanyInfo(AraModel):
    """The registrant the ticker resolved to."""

    ticker: str
    cik: str
    name: str
    sic: str | None = None
    sic_description: str | None = None
    fiscal_year_end: str | None = Field(
        default=None, description="MMDD of the fiscal year end, as EDGAR reports it."
    )
    exchanges: tuple[str, ...] = ()


class FilingSummary(AraModel):
    """A filing's identity, for listing alternatives."""

    accession: str
    form: str
    filing_date: date
    period_of_report: date | None = None


class FilingInfo(FilingSummary):
    """The filing that was retrieved, with everything a citation needs (SEC-003 provenance)."""

    url: str | None = None
    primary_document: str | None = None
    items: str | None = Field(
        default=None, description="8-K item numbers the filing reports, e.g. '2.02,9.01'."
    )
    is_inline_xbrl: bool = False
    document_chars: int | None = Field(
        default=None, description="Length of the parsed text that every char_span indexes into."
    )
    raw_sha256: str | None = Field(
        default=None, description="SHA-256 of the downloaded bytes, so a span can be re-verified."
    )


class SectionOutline(AraModel):
    """One located section: where it is and how big, without its text."""

    key: str
    item: str
    title: str
    char_span: tuple[int, int]
    chars: int


class TextChunk(AraModel):
    """A citable piece of a section.

    ``text`` is always the exact substring of the parsed document at ``char_span``, so a quote taken
    from a chunk can be checked against the filing.
    """

    index: int = Field(ge=0)
    kind: Literal["section", "risk_factor"]
    title: str | None = None
    category: str | None = Field(
        default=None, description="Group heading a risk factor sits under, when the filing has one."
    )
    text: str
    char_span: tuple[int, int]


class SectionPayload(AraModel):
    """The requested section's text, chunked and budgeted."""

    key: str
    title: str
    item: str
    char_span: tuple[int, int]
    total_chars: int = Field(ge=0)
    returned_chars: int = Field(ge=0)
    truncated: bool
    chunk_offset: int = Field(default=0, ge=0)
    total_chunks: int = Field(default=0, ge=0)
    omitted_chunks: int = Field(
        default=0, ge=0, description="Chunks after the returned ones that did not fit."
    )
    next_chunk_offset: int | None = Field(
        default=None, description="Pass as chunk_offset to continue; None when nothing remains."
    )
    split_method: SplitMethod
    chunks: tuple[TextChunk, ...]


class SecFilingData(AraModel):
    """Result payload of ``sec_filing_search``."""

    company: CompanyInfo
    filing: FilingInfo
    retrieved_at: datetime = Field(
        description="When this result was fetched. Kept in the payload because the cache stores "
        "the payload alone: a cached hit must still say how old its numbers are."
    )
    other_filings: tuple[FilingSummary, ...] = Field(
        default=(),
        description="Other filings of the same form and year; pass one's accession to fetch it.",
    )
    outline: tuple[SectionOutline, ...] = ()
    section: SectionPayload | None = None
    xbrl: tuple[XbrlSeries, ...] = ()
    xbrl_missing_concepts: tuple[str, ...] = ()
    parser_version: str | None = Field(
        default=None, description="Version of the text extraction every char_span depends on."
    )
    notes: tuple[str, ...] = Field(
        default=(), description="Disclosures: what could not be found, or was redirected."
    )
