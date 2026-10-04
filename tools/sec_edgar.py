"""``sec_filing_search`` (T01): official SEC filings, sectioned, with provenance (SEC-003).

The tool resolves a ticker to a registrant, picks one filing from the registrant's index, downloads
its primary document, and returns the part the caller asked for — risk factors as individual chunks,
MD&A, the segment note — together with the accession number, filing date, URL and period of report
that make every sentence citable. Optionally it adds standardised XBRL numbers for named concepts,
including every filing that reported them, which is the restatement signal synthesis needs.

What the tool does **not** do is recover from failure. Typed errors propagate to the executor
(ERR-001/ERR-004); the fallback chain it declares — EDGAR full-text search, XBRL numerics, a
sec.gov-restricted web search, then memory — is walked by P34. Until then a failure is reported as
what it is.

Every ``char_span`` is an offset into the text :mod:`tools.sec_html` produced from the downloaded
bytes (``parser_version`` is returned beside them), so a returned chunk is an exact substring of the
document the accession names, and a citation can be re-checked by re-running the parse.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from pydantic import BaseModel

from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import DataQualityError, FilingNotFoundError
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.sec_client import TOOL_NAME, CompanyRef, EdgarClient, FilingRecord, Submissions
from tools.sec_html import PARSER_VERSION, ParsedDocument, html_to_document
from tools.sec_models import (
    CompanyInfo,
    FilingInfo,
    SecFilingArgs,
    SecFilingData,
    SectionOutline,
    SectionPayload,
    SplitMethod,
    TextChunk,
)
from tools.sec_sections import (
    RiskFactor,
    SectionSpan,
    find_segment_note,
    locate_sections,
    split_risk_factors,
)
from tools.sec_select import budget_section, resolve_statements, select_filing, window_chunks
from tools.sec_xbrl import XbrlSeries, parse_company_concept, parse_company_facts, select_series

__all__ = ["SecFilingSearchTool"]

_DOC_TYPES: Final[dict[str, DocType]] = {
    "10-K": DocType.FILING_10K,
    "10-Q": DocType.FILING_10Q,
    "8-K": DocType.FILING_8K,
    "DEF 14A": DocType.FILING_DEF14A,
}
#: Forms whose filing index we can parse into Items.
_ITEMISED_FORMS: Final[frozenset[str]] = frozenset({"10-K", "10-Q"})
#: Characters of a chunk quoted into its Provenance snippet.
_SNIPPET_CHARS: Final[int] = 300
_MAX_CACHED_DOCUMENTS: Final[int] = 4


@dataclass(frozen=True, slots=True)
class _Loaded:
    """A downloaded and parsed filing, kept in-process so a second section costs no request."""

    url: str
    sha256: str
    document: ParsedDocument
    sections: tuple[SectionSpan, ...]


class SecFilingSearchTool(BaseTool):
    """Retrieve a filing from SEC EDGAR, sectioned, with provenance."""

    name = "sec_filing_search"
    description = (
        "Retrieve official SEC filings (10-K annual, 10-Q quarterly, 8-K current report, DEF 14A "
        "proxy) for a US-listed company: audited facts, risk factors, MD&A, segment disclosures. "
        "Returns text with accession number, filing date and URL for citation. Use for audited "
        "figures and what a company itself disclosed; do not use for news, prices or opinions. "
        "Call with section='outline' first to see what a filing contains, then request one section."
    )
    input_model = SecFilingArgs
    output_model = SecFilingData
    provider = "sec"
    cache_class = "sec_filing"
    timeout_s = 45.0
    #: EDGAR full-text search is T01-internal and lands with the chain executor (P34); the
    #: tool-level links are what ``tools/manifest.yaml`` declares.
    fallbacks = ("financial_data_api", "web_search", "vector_db_search")

    def __init__(self, client: EdgarClient, *, clock: Clock | None = None) -> None:
        self._client = client
        self._clock = clock or SystemClock()
        self._loaded: OrderedDict[str, _Loaded] = OrderedDict()
        self._load_lock = asyncio.Lock()

    @classmethod
    def create(
        cls,
        settings: Settings,
        *,
        limiter: ProviderRateLimiter | None = None,
        cache: SqliteCache | None = None,
        clock: Clock | None = None,
    ) -> SecFilingSearchTool:
        """Build the tool with a production :class:`~tools.sec_client.EdgarClient`.

        The one place that assembles T01 from configuration, so the graph and the CLI do not each
        re-derive how the client is wired (P25). Pass the *same* ``limiter`` the executor uses: the
        executor charges one permit per logical call and the client one per physical request, and
        both must draw on one bucket for the 10 requests/second ceiling to hold.

        Raises:
            ara.errors.ConfigError: If ``SEC_CONTACT_EMAIL`` is unset or the ``sec`` rate exceeds
                SEC's published ceiling.
        """
        client = EdgarClient(settings, limiter=limiter, cache=cache, clock=clock)
        return cls(client, clock=clock)

    async def aclose(self) -> None:
        """Release the HTTP client if the tool owns it."""
        await self._client.aclose()

    # =========================================================================== run
    async def run(self, args: BaseModel) -> ToolResult:
        """Resolve, select, fetch, parse and return the requested part of a filing.

        Raises:
            ara.errors.EntityNotFoundError: Unknown ticker, or a private or newly listed company.
            ara.errors.FilingNotFoundError: The company has no matching filing.
            ara.errors.ToolAuthError, ToolRateLimitError, ToolUnavailableError, ToolTimeoutError:
                Classified SEC failures (403/429/5xx/timeout).
            ara.errors.DataQualityError: The document is over the size cap or yields no text.
        """
        args = _require_args(args)
        company = await self._client.resolve_ticker(args.ticker)
        subs = await self._client.submissions(company.cik, year=args.year, accession=args.accession)
        record, others = select_filing(subs, args)
        retrieved_at = self._clock.now()

        notes: list[str] = []
        outline: tuple[SectionOutline, ...] = ()
        payload: SectionPayload | None = None
        provenance: list[Provenance] = []
        loaded: _Loaded | None = None
        wants_document = args.section is not None or not args.concepts
        section_missing = False

        if wants_document:
            loaded = await self._load(company, record)
            outline = tuple(_outline(span) for span in loaded.sections)
            if not loaded.sections and record.form in _ITEMISED_FORMS:
                notes.append(
                    "No Items could be recognised in this filing's markup, so only 'full' text is "
                    "available; the filing may use an unusual layout."
                )
            if args.section is not None and args.section != "outline":
                payload, section_notes = self._section(loaded, record, args, args.section)
                notes.extend(section_notes)
                section_missing = payload is None
                if payload is not None:
                    provenance.extend(self._chunk_provenance(loaded, record, payload, retrieved_at))
            if not provenance:
                provenance.append(self._filing_provenance(loaded, record, retrieved_at))

        xbrl: tuple[XbrlSeries, ...] = ()
        missing: tuple[str, ...] = ()
        if args.concepts:
            xbrl, missing = await self._xbrl(company, record, args.concepts)
            provenance.append(self._xbrl_provenance(company, record, xbrl, retrieved_at))
            if missing:
                notes.append(f"No XBRL values were found for: {', '.join(missing)}.")

        data = SecFilingData(
            company=_company_info(company, subs),
            filing=_filing_info(record, loaded),
            retrieved_at=retrieved_at,
            other_filings=others,
            outline=outline,
            section=payload,
            xbrl=xbrl,
            xbrl_missing_concepts=missing,
            parser_version=PARSER_VERSION if loaded is not None else None,
            notes=tuple(notes),
        )
        partial = section_missing or bool(missing and not xbrl and payload is None)
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if partial else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=tuple(provenance),
        )

    # =========================================================================== document
    async def _load(self, company: CompanyRef, record: FilingRecord) -> _Loaded:
        """Return the parsed filing, downloading and parsing it once per accession."""
        async with self._load_lock:
            cached = self._loaded.get(record.accession)
            if cached is not None:
                self._loaded.move_to_end(record.accession)
                return cached
            url, text, raw = await self._client.fetch_filing(company.cik, record)
            document = await asyncio.to_thread(html_to_document, text)
            if not document.blocks:
                raise DataQualityError(
                    f"filing {record.accession} produced no readable text; its markup could not be "
                    "parsed",
                    context={"accession": record.accession, "url": url},
                )
            sections = (
                await asyncio.to_thread(locate_sections, document, record.form)
                if record.form in _ITEMISED_FORMS
                else ()
            )
            loaded = _Loaded(
                url=url,
                sha256=hashlib.sha256(raw).hexdigest(),
                document=document,
                sections=sections,
            )
            self._loaded[record.accession] = loaded
            while len(self._loaded) > _MAX_CACHED_DOCUMENTS:
                self._loaded.popitem(last=False)
            return loaded

    def _section(
        self, loaded: _Loaded, record: FilingRecord, args: SecFilingArgs, section: str
    ) -> tuple[SectionPayload | None, list[str]]:
        """Resolve and budget the requested section; ``None`` payload means it was not found."""
        doc = loaded.document
        by_key = {span.key: span for span in loaded.sections}
        notes: list[str] = []

        if section == "full":
            span = SectionSpan(
                "full", "full", "Full document", 0, len(doc.blocks), 0, len(doc.text)
            )
        elif section == "segment_note":
            span_or_none = find_segment_note(
                doc, [by_key.get("financial_statements"), by_key.get("exhibits")]
            )
            if span_or_none is None:
                return None, ["No segment note could be located in this filing."]
            span = span_or_none
        else:
            found = by_key.get(section)
            if found is None:
                available = ", ".join(sorted(by_key)) or "none recognised"
                return None, [
                    f"Section {section!r} was not found in {record.form} {record.accession}. "
                    f"Sections located: {available}."
                ]
            span = found
            if section == "financial_statements":
                span, redirect = resolve_statements(span, by_key.get("exhibits"))
                notes.extend(redirect)

        chunks, method = self._chunks(doc, span, section)
        if method == "none":
            notes.append(
                "Individual risk factors could not be separated (the filing's headings carry no "
                "usable emphasis), so the section is returned whole."
            )
        payload = budget_section(span, chunks, method, args.max_chars, args.chunk_offset)
        if args.chunk_offset >= len(chunks):
            notes.append(
                f"chunk_offset {args.chunk_offset} is past the end: the section has "
                f"{len(chunks)} chunk(s)."
            )
        return payload, notes

    @staticmethod
    def _chunks(
        doc: ParsedDocument, span: SectionSpan, section: str
    ) -> tuple[list[TextChunk], SplitMethod]:
        """Split a section into chunks: one per risk factor, else windows of whole paragraphs."""
        if section == "risk_factors":
            factors: tuple[RiskFactor, ...] = split_risk_factors(doc, span)
            if factors:
                return (
                    [
                        TextChunk(
                            index=i,
                            kind="risk_factor",
                            title=factor.title,
                            category=factor.category,
                            text=doc.text[factor.start : factor.end],
                            char_span=(factor.start, factor.end),
                        )
                        for i, factor in enumerate(factors)
                    ],
                    "risk_factor_headings",
                )
            return window_chunks(doc, span), "none"
        return window_chunks(doc, span), "whole"

    # =========================================================================== XBRL
    async def _xbrl(
        self, company: CompanyRef, record: FilingRecord, concepts: list[str]
    ) -> tuple[tuple[XbrlSeries, ...], tuple[str, ...]]:
        """Fetch standardised facts for ``concepts`` and keep the periods ``record`` reported."""
        wanted = list(dict.fromkeys(concepts))
        if len(wanted) == 1:
            try:
                series = parse_company_concept(
                    await self._client.company_concept(company.cik, wanted[0])
                )
            except FilingNotFoundError:
                series = ()
        else:
            series = parse_company_facts(
                await self._client.company_facts(company.cik), concepts=wanted
            )
        kept = select_series(series, accession=record.accession)
        found = {item.concept for item in kept}
        return kept, tuple(name for name in wanted if name not in found)

    # =========================================================================== provenance
    def _filing_provenance(
        self, loaded: _Loaded | None, record: FilingRecord, retrieved_at: datetime
    ) -> Provenance:
        """Document-level provenance, used when no chunk (and so no snippet) was returned."""
        return Provenance(
            tool=TOOL_NAME,
            doc_type=_DOC_TYPES[record.form],
            tier=1,
            url=None if loaded is None else loaded.url,
            accession=record.accession,
            retrieved_at=retrieved_at,
            as_of=_as_of(record),
            raw_hash=None if loaded is None else loaded.sha256,
        )

    def _chunk_provenance(
        self, loaded: _Loaded, record: FilingRecord, payload: SectionPayload, retrieved_at: datetime
    ) -> list[Provenance]:
        """One provenance entry per returned chunk, each with a verifiable snippet and span.

        The snippet is the *opening* of the chunk and the span covers exactly that snippet, so
        ``document_text[span] == snippet`` always holds — a property the tests assert, because it is
        what lets a citation checker confirm a quote without trusting this tool.
        """
        entries: list[Provenance] = []
        for chunk in payload.chunks:
            snippet = chunk.text[:_SNIPPET_CHARS]
            start = chunk.char_span[0]
            entries.append(
                self._filing_provenance(loaded, record, retrieved_at).model_copy(
                    update={"snippet": snippet, "char_span": (start, start + len(snippet))}
                )
            )
        return entries

    def _xbrl_provenance(
        self,
        company: CompanyRef,
        record: FilingRecord,
        series: tuple[XbrlSeries, ...],
        retrieved_at: datetime,
    ) -> Provenance:
        """Provenance for the XBRL numerics: the structured twin of the same filing."""
        ends = [item.period_end for item in series]
        return Provenance(
            tool=TOOL_NAME,
            doc_type=DocType.XBRL_FACTS,
            tier=1,
            url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{company.cik}.json",
            accession=record.accession,
            retrieved_at=retrieved_at,
            as_of=max(ends) if ends else _as_of(record),
        )


# =============================================================================== helpers
def _require_args(args: BaseModel) -> SecFilingArgs:
    """Narrow ``args`` to this tool's model, failing loudly on a wiring defect.

    The registry validates arguments into :class:`SecFilingArgs` before :meth:`run` is called, so
    reaching here with anything else means a caller bypassed the pipeline. ``TypeError`` rather than
    an ``AraError``: it is a defect to fix, not a data condition to degrade around.
    """
    if not isinstance(args, SecFilingArgs):
        raise TypeError(f"sec_filing_search expects SecFilingArgs, got {type(args).__name__}")
    return args


def _as_of(record: FilingRecord) -> date | None:
    """Return the date a filing's content describes.

    The period of report for 10-K, 10-Q and 8-K (an 8-K's is the event date). A proxy statement's
    ``reportDate`` is the *meeting* date, usually after the filing, so it describes nothing the
    document says yet; the filing date is the honest "as of" for a DEF 14A.
    """
    return record.filing_date if record.form == "DEF 14A" else record.report_date


def _outline(span: SectionSpan) -> SectionOutline:
    """Describe a located section without its text."""
    return SectionOutline(
        key=span.key,
        item=span.item,
        title=span.title,
        char_span=(span.start, span.end),
        chars=span.length,
    )


def _company_info(company: CompanyRef, subs: Submissions) -> CompanyInfo:
    """Merge the ticker-file identity with the submissions file's industry facts."""
    return CompanyInfo(
        ticker=company.ticker,
        cik=company.cik,
        name=subs.name or company.name,
        sic=subs.sic,
        sic_description=subs.sic_description,
        fiscal_year_end=subs.fiscal_year_end,
        exchanges=subs.exchanges,
    )


def _filing_info(record: FilingRecord, loaded: _Loaded | None) -> FilingInfo:
    """Describe the retrieved filing; ``url`` is absent when no document was downloaded."""
    return FilingInfo(
        accession=record.accession,
        form=record.form,
        filing_date=record.filing_date,
        period_of_report=record.report_date,
        url=None if loaded is None else loaded.url,
        primary_document=record.primary_document,
        items=record.items,
        is_inline_xbrl=record.is_inline_xbrl,
        document_chars=None if loaded is None else len(loaded.document.text),
        raw_sha256=None if loaded is None else loaded.sha256,
    )
