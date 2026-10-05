"""The SEC substitute for a transcript: the Ex-99.1 earnings release and the MD&A (P10 req. 4a).

FMP's transcript endpoint is a paid feature (HTTP 402 on the free plan, verified 2026-10-01 and
again 2026-10-05), so when no verbatim transcript can be had, ARA-1 offers the two SEC
documents that *do* exist for every reporting quarter:

* the **earnings release** - the Exhibit 99.1 to the company's Item 2.02 8-K, furnished the day
  results are announced (management commentary, SEC tier-3 per ``config/source_tiers.yaml``); and
* the **MD&A** of the 10-Q for that quarter, or of the 10-K for a fourth quarter (a filed, tier-1
  document - but a 10-K covers the *whole year*, which the result says).

**Neither is a transcript**, and nothing here pretends otherwise: the result is flagged
``not_a_transcript`` by the tool, carries no analyst questions, and its prose is edited. What
this module guarantees is that the right quarter is chosen from the company's *fiscal* calendar,
that every span indexes the exact document text it quotes, and that a missing document is
reported as missing.

Reuses T01's EDGAR client (rate limiting, caching, size cap) and HTML parser; nothing is re-fetched
that T01 already caches.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Literal

from ara.clock import Clock, SystemClock
from ara.errors import FilingNotFoundError
from ara.fiscal import SLACK_DAYS, FiscalCalendar, FiscalQuarter, parse_fiscal_year_end
from tools.sec_client import EdgarClient
from tools.sec_html import Block, ParsedDocument, html_to_document
from tools.sec_index import CompanyRef, FilingRecord, Submissions
from tools.sec_models import TextChunk
from tools.sec_sections import SectionSpan, locate_sections
from tools.sec_select import window_chunks

__all__ = [
    "RELEASE_WINDOW_DAYS",
    "SecCalendarProvider",
    "SecSubstitute",
    "SecSubstituteSource",
    "SubstituteDocument",
    "parse_exhibit_index",
    "pick_periodic",
    "pick_release",
]

TOOL_NAME: Final[str] = "earnings_transcript"
#: An earnings release follows its quarter by days to weeks; beyond this it is another quarter's.
RELEASE_WINDOW_DAYS: Final[int] = 100
_MAX_DOCUMENT_CHARS: Final[int] = 40_000
_WRAPPER_LINE = re.compile(r"^EX-99[\w.\-]*\s+\d+\s+\S+\.htm\s+EX-99")
_ARCHIVES: Final[str] = "https://www.sec.gov/Archives/edgar/data"
_EXHIBIT_ROW = re.compile(
    r'<a href="(?P<href>/Archives/edgar/data/[^"]+)">(?P<name>[^<]+)</a>'
    r"[^<]*(?:<span[^>]*>[^<]*</span>)?"
    r"\s*</td>\s*<td[^>]*>\s*(?P<type>EX-99[\w.\-]*)\s*</td>"
)


@dataclass(frozen=True, slots=True)
class SubstituteDocument:
    """One SEC document offered in place of a transcript."""

    kind: Literal["earnings_release", "mdna"]
    label: str
    url: str
    accession: str
    form: str
    filing_date: date
    report_date: date | None
    chunks: tuple[TextChunk, ...]
    omitted_chunks: int = 0
    note: str | None = None


@dataclass(frozen=True, slots=True)
class SecSubstitute:
    """The documents found for one quarter, and what could not be found."""

    company: CompanyRef
    call_date: date | None
    documents: tuple[SubstituteDocument, ...]
    notes: tuple[str, ...]


class SecCalendarProvider:
    """Reads a company's fiscal year-end from SEC's ``fiscalYearEnd`` (``MMDD``).

    Implements :class:`ara.fiscal.FiscalCalendarProvider`.
    """

    def __init__(self, edgar: EdgarClient) -> None:
        self._edgar = edgar

    async def calendar_for(self, ticker: str) -> FiscalCalendar:
        """Return the fiscal calendar of ``ticker``.

        Raises:
            ara.errors.EntityNotFoundError: SEC has no company for the ticker.
            ara.errors.DataQualityError: SEC states no usable fiscal year-end.
        """
        company = await self._edgar.resolve_ticker(ticker)
        submissions = await self._edgar.submissions(company.cik)
        month = parse_fiscal_year_end(submissions.fiscal_year_end)
        return FiscalCalendar(ticker=company.ticker, fye_month=month)


def parse_exhibit_index(index_html: str) -> list[tuple[str, str, str]]:
    """Return ``(type, file name, path)`` for each ``EX-99.*`` row of a filing's index page."""
    return [
        (m.group("type").strip(), m.group("name").strip(), m.group("href"))
        for m in _EXHIBIT_ROW.finditer(index_html)
    ]


class SecSubstituteSource:
    """Finds the release and MD&A for a fiscal quarter.

    Args:
        edgar: T01's EDGAR client.
        clock: Injected time source (not currently needed beyond symmetry with the tool).
    """

    def __init__(self, edgar: EdgarClient, *, clock: Clock | None = None) -> None:
        self._edgar = edgar
        self._clock = clock or SystemClock()

    async def fetch(self, ticker: str, quarter: FiscalQuarter) -> SecSubstitute:
        """Return whatever the SEC holds for ``quarter``.

        Raises:
            ara.errors.EntityNotFoundError: SEC has no company for the ticker.
            ara.errors.FilingNotFoundError: Neither document exists for that quarter.
        """
        company = await self._edgar.resolve_ticker(ticker)
        submissions = await self._edgar.submissions(company.cik, year=quarter.end.year)
        documents: list[SubstituteDocument] = []
        notes: list[str] = []
        call_date: date | None = None

        release = pick_release(submissions, quarter)
        if release is None:
            notes.append(
                f"no Item 2.02 earnings 8-K filed within {RELEASE_WINDOW_DAYS} days after "
                f"{quarter.end} was found"
            )
        else:
            call_date = release.filing_date
            built = await self._release_document(company, release, notes)
            if built is not None:
                documents.append(built)

        periodic = pick_periodic(submissions, quarter)
        if periodic is None:
            form = "10-K" if quarter.quarter == 4 else "10-Q"
            notes.append(f"no {form} for the period ending {quarter.end} is on file yet")
        else:
            built = await self._mdna_document(company, periodic, quarter, notes)
            if built is not None:
                documents.append(built)

        if not documents:
            raise FilingNotFoundError(
                f"{ticker} {quarter.label}: neither an earnings release nor an MD&A could be "
                "found at SEC; " + "; ".join(notes),
                tool=TOOL_NAME,
                context={"ticker": ticker, "label": quarter.label},
            )
        return SecSubstitute(company, call_date, tuple(documents), tuple(notes))

    # ------------------------------------------------------------------ the release
    async def _release_document(
        self, company: CompanyRef, record: FilingRecord, notes: list[str]
    ) -> SubstituteDocument | None:
        base = f"{_ARCHIVES}/{int(company.cik)}/{record.accession.replace('-', '')}"
        index_text, _ = await self._edgar.get_document(f"{base}/{record.accession}-index.htm")
        exhibits = parse_exhibit_index(index_text)
        if not exhibits:
            notes.append(
                f"8-K {record.accession} (Item 2.02) has no Exhibit 99 attached; "
                "the earnings release could not be read"
            )
            return None
        exhibits.sort(key=lambda row: row[0])  # EX-99.1 before EX-99.2
        kind, _name, path = exhibits[0]
        url = f"https://www.sec.gov{path}"
        html, _raw = await self._edgar.get_document(url)
        narrative = _narrative(html_to_document(html))
        if not narrative.blocks:
            notes.append(f"{kind} of {record.accession} had no narrative text outside tables")
            return None
        span = SectionSpan(
            key="earnings_release",
            item=kind,
            title="Earnings release",
            first_block=0,
            end_block=len(narrative.blocks),
            start=0,
            end=len(narrative.text),
        )
        chunks, omitted = _cap_chunks(window_chunks(narrative, span))
        return SubstituteDocument(
            kind="earnings_release",
            label=f"{company.name} earnings release ({kind}, 8-K {record.filing_date})",
            url=url,
            accession=record.accession,
            form="8-K",
            filing_date=record.filing_date,
            report_date=record.report_date,
            chunks=chunks,
            omitted_chunks=omitted,
            note="Financial statement tables are omitted; this is the narrative only.",
        )

    # ------------------------------------------------------------------ the MD&A
    async def _mdna_document(
        self, company: CompanyRef, record: FilingRecord, quarter: FiscalQuarter, notes: list[str]
    ) -> SubstituteDocument | None:
        url, html, _raw = await self._edgar.fetch_filing(company.cik, record)
        doc = html_to_document(html)
        section = next((s for s in locate_sections(doc, record.form) if s.key == "mdna"), None)
        if section is None:
            notes.append(f"the MD&A could not be located in {record.form} {record.accession}")
            return None
        chunks, omitted = _cap_chunks(window_chunks(doc, section))
        covers = (
            "the whole fiscal year, not the fourth quarter alone"
            if record.form == "10-K"
            else f"the quarter ended {record.report_date or quarter.end}"
        )
        return SubstituteDocument(
            kind="mdna",
            label=f"{company.name} {record.form} MD&A (filed {record.filing_date})",
            url=url,
            accession=record.accession,
            form=record.form,
            filing_date=record.filing_date,
            report_date=record.report_date,
            chunks=chunks,
            omitted_chunks=omitted,
            note=f"Covers {covers}.",
        )


# ======================================================================== selection and text
def pick_release(submissions: Submissions, quarter: FiscalQuarter) -> FilingRecord | None:
    """The earliest Item 2.02 8-K filed after the quarter ended and within the window."""
    earliest = quarter.end - timedelta(days=SLACK_DAYS)
    latest = quarter.end + timedelta(days=RELEASE_WINDOW_DAYS)
    matches = [
        f
        for f in submissions.filings
        if f.form == "8-K"
        and "2.02" in (f.items or "").split(",")
        and earliest <= f.filing_date <= latest
    ]
    return min(matches, key=lambda f: f.filing_date, default=None)


def pick_periodic(submissions: Submissions, quarter: FiscalQuarter) -> FilingRecord | None:
    """The 10-Q (quarters 1-3) or 10-K (quarter 4) whose period of report is this quarter's end."""
    form = "10-K" if quarter.quarter == 4 else "10-Q"
    matches = [
        f
        for f in submissions.filings
        if f.form == form
        and f.report_date is not None
        and abs((f.report_date - quarter.end).days) <= SLACK_DAYS
    ]
    return min(matches, key=lambda f: f.filing_date, default=None)


def _narrative(doc: ParsedDocument) -> ParsedDocument:
    """Keep the paragraphs and drop table rows, re-offsetting so spans index the new text."""
    blocks: list[Block] = []
    offset = 0
    for block in doc.blocks:
        if block.in_table or _WRAPPER_LINE.match(block.text):
            continue
        blocks.append(Block(block.text, block.emphasis, False, offset, block.lead_emphasis))
        offset += len(block.text) + 1
    return ParsedDocument(blocks=tuple(blocks), text="\n".join(b.text for b in blocks))


def _cap_chunks(chunks: list[TextChunk]) -> tuple[tuple[TextChunk, ...], int]:
    """Keep chunks up to :data:`_MAX_DOCUMENT_CHARS`; return them and how many were left out."""
    kept: list[TextChunk] = []
    size = 0
    for chunk in chunks:
        if kept and size + len(chunk.text) > _MAX_DOCUMENT_CHARS:
            break
        kept.append(chunk)
        size += len(chunk.text)
    return tuple(kept), len(chunks) - len(kept)
