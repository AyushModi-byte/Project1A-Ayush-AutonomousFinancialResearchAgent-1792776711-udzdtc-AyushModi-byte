"""Arguments and results of ``earnings_transcript`` (T03; P10).

The result is built so that a reader can never mistake a substitute for the real thing: every
result states which source supplied it (``source_used``), whether it is a verbatim transcript
(``is_transcript``), and - when it is not - carries ``not_a_transcript`` and a plain-language
``disclosure`` the report must repeat. A press release is not a call: it has no analyst
questions and its prose is edited, so it supports different claims (PRD §52, Blueprint §15 R2).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel

__all__ = [
    "ALL_SOURCES",
    "ChunkKind",
    "EarningsTranscriptArgs",
    "EarningsTranscriptData",
    "FiscalPeriodInfo",
    "GuidanceStatement",
    "RightsNotice",
    "SourceAttempt",
    "SourceName",
    "SpeakerRole",
    "TranscriptChunk",
    "TranscriptTurn",
]

SourceName = Literal["fmp", "web", "sec_filings", "memory"]
#: Default chain. A verbatim transcript outranks a substitute, so the permitted web page is tried
#: before the SEC substitute; the prompt's order is available through the ``sources`` argument.
ALL_SOURCES: tuple[SourceName, ...] = ("fmp", "web", "sec_filings", "memory")
SpeakerRole = Literal["operator", "management", "ir", "analyst", "unknown"]
ChunkKind = Literal["prepared_remarks", "qa_pair", "release_section", "mdna_section"]


class EarningsTranscriptArgs(AraModel):
    """Arguments of ``earnings_transcript``: ``ticker``, ``quarter`` (Q1-Q4) and ``year``."""

    ticker: str = Field(min_length=1, max_length=10, description="US-listed ticker, e.g. 'MSFT'.")
    quarter: Literal["Q1", "Q2", "Q3", "Q4"] = Field(
        description="FISCAL quarter as the company names it - Apple's Q1 is October-December. "
        "Never a calendar quarter."
    )
    year: int = Field(
        ge=1994,
        le=2100,
        description="FISCAL year as the company names it: the calendar year in which the fiscal "
        "year ends (Microsoft's year ending June 2026 is 2026).",
    )
    sources: tuple[SourceName, ...] = Field(
        default=ALL_SOURCES,
        min_length=1,
        description="Sources to try, in order. The next is tried only if one fails or has nothing "
        "for this quarter.",
    )
    max_chars: int = Field(
        default=60_000,
        ge=2_000,
        le=400_000,
        description="Cap on the characters of chunk text returned; what is cut is counted in "
        "omitted_chunks.",
    )

    @field_validator("ticker")
    @classmethod
    def _upper(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned.replace(".", "").replace("-", "").isalnum():
            raise ValueError("ticker must be letters, digits, '.' or '-'")
        return cleaned

    @field_validator("sources")
    @classmethod
    def _unique(cls, value: tuple[SourceName, ...]) -> tuple[SourceName, ...]:
        if len(set(value)) != len(value):
            raise ValueError("sources lists the same source twice")
        return value


class FiscalPeriodInfo(AraModel):
    """The quarter that was looked up, and the calendar it was derived from."""

    label: str = Field(description="Canonical label, e.g. 'FY2026Q4'.")
    start: date
    end: date
    convention: str = Field(description="e.g. 'fiscal_jul_jun'; 'calendar_jan_dec' only if true.")
    calendar_months: str = Field(
        description="The calendar months covered, e.g. 'Apr 2026 - Jun 2026'."
    )
    exact_dates: bool = Field(description="False: month-end approximation of a 52/53-week year.")
    calendar_source: str = Field(description="Where the fiscal year-end came from.")


class RightsNotice(AraModel):
    """What ARA-1 may do with the text, and how much of it a report may quote (P10 req. 5).

    The limits are **ARA-1 policy** from ``config/transcript_sources.yaml``, chosen to be
    conservative; they are not a statement of what the law or a licence permits.
    """

    basis: str = Field(description="e.g. 'public_record', 'issuer_published', 'licensed_api'.")
    store_full_text: bool = Field(
        description="May the full text be stored beyond this run (long-term memory)? When False, "
        "only short cited excerpts may be."
    )
    max_quote_words: int | None = Field(
        default=None, ge=1, description="Longest excerpt a report may quote; None = no limit."
    )
    note: str


class TranscriptTurn(AraModel):
    """One speaker turn."""

    index: int = Field(ge=0)
    speaker: str
    role: SpeakerRole
    affiliation: str | None = Field(
        default=None, description="Analyst's firm, or an executive's title."
    )
    section: Literal["prepared_remarks", "qa", "operator"]
    text: str
    char_span: tuple[int, int] = Field(description="Offsets into the normalised transcript text.")


class TranscriptChunk(AraModel):
    """One retrievable unit: a prepared-remarks turn, or one analyst question with its answer."""

    chunk_id: str
    kind: ChunkKind
    speakers: tuple[str, ...]
    question_speaker: str | None = None
    question_affiliation: str | None = None
    text: str
    char_span: tuple[int, int]
    words: int = Field(ge=0)
    continuation: int = Field(default=0, ge=0, description="0 unless a long turn was split.")
    document: int = Field(
        default=0, ge=0, description="Index into document_urls that char_span refers to."
    )


class GuidanceStatement(AraModel):
    """A forward-looking guidance statement, quoted verbatim with the span it came from."""

    statement_id: str
    text: str = Field(description="The sentence exactly as it appears in the source.")
    char_span: tuple[int, int]
    speaker: str | None
    chunk_id: str
    quantitative: bool = Field(description="True when the sentence states a number or range.")
    numbers: tuple[str, ...] = Field(
        description="Figures exactly as written, e.g. '$64.0 billion'."
    )
    metric_hint: str | None = None
    period_hint: str | None = None
    method: Literal["rules", "rules+llm"] = "rules"
    document: int = Field(
        default=0, ge=0, description="Index into document_urls that char_span refers to."
    )

    @model_validator(mode="after")
    def _span_matches_text(self) -> Self:
        start, end = self.char_span
        if end - start != len(self.text):
            raise ValueError("char_span length does not match the quoted text")
        return self


class SourceAttempt(AraModel):
    """What happened when one source was tried."""

    source: SourceName
    status: Literal["ok", "not_found", "skipped", "error", "rejected"]
    error_class: str | None = None
    message: str | None = Field(default=None, max_length=500)


class EarningsTranscriptData(AraModel):
    """Result of one ``earnings_transcript`` call."""

    ticker: str
    company_name: str | None = None
    requested_quarter: Literal["Q1", "Q2", "Q3", "Q4"]
    requested_year: int
    fiscal_period: FiscalPeriodInfo
    source_used: SourceName
    source_label: str = Field(description="Human name, e.g. 'Microsoft investor relations page'.")
    is_transcript: bool
    not_a_transcript: bool
    disclosure: str = Field(
        description="Plain statement of what this is and is not; a report must carry it."
    )
    document_urls: tuple[str, ...]
    call_date: date | None = Field(
        default=None, description="Date of the call or release, if known."
    )
    rights: RightsNotice
    chunks: tuple[TranscriptChunk, ...]
    turns_total: int = Field(ge=0)
    guidance: tuple[GuidanceStatement, ...]
    guidance_method: Literal["rules", "rules+llm"]
    guidance_rejected: int = Field(
        default=0, ge=0, description="LLM suggestions discarded because a quote did not verify."
    )
    omitted_chunks: int = Field(default=0, ge=0)
    attempts: tuple[SourceAttempt, ...]
    retrieved_at: datetime
    notes: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _flags_agree(self) -> Self:
        if self.not_a_transcript == self.is_transcript:
            raise ValueError("is_transcript and not_a_transcript must be opposites")
        if self.not_a_transcript and any(
            c.kind in {"qa_pair", "prepared_remarks"} for c in self.chunks
        ):
            raise ValueError("a document flagged not_a_transcript cannot carry transcript chunks")
        return self
