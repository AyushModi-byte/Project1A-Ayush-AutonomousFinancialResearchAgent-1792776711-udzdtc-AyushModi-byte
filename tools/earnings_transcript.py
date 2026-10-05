"""``earnings_transcript`` (T03): management's words for a *fiscal* quarter, with honest fallbacks.

One call takes ``ticker``, ``quarter`` (Q1-Q4) and ``year`` and returns what management said, as
retrievable chunks - prepared remarks per speaker turn, and each analyst question with the answer
it drew - plus the guidance statements found in it, quoted verbatim with their spans (PRD §19, §28).

**Fiscal quarters, never calendar ones.** The quarter is mapped through the company's own fiscal
calendar (SEC's ``fiscalYearEnd``; :mod:`ara.fiscal`), so Apple's Q1 is October-December. A
quarter that has not ended is *not found*, not guessed.

**Where the text comes from, in order** (``sources`` argument; each outcome is disclosed):

1. ``fmp`` - Financial Modeling Prep's transcript endpoint. Paid; HTTP 402 on the free plan.
2. ``web`` - the issuer's own published transcript page, only where a person reviewed and listed
   it (``config/transcript_sources.yaml``); robots.txt obeyed; the page verified to be that quarter.
3. ``sec_filings`` - **not a transcript**: the Ex-99.1 earnings release and the MD&A of the 10-Q
   (10-K for a fourth quarter). Flagged ``not_a_transcript`` with a disclosure a report must repeat.
4. ``memory`` - something ARA-1 stored earlier; the store arrives in P15, so until then this
   reports *unavailable* and is never faked.

The prompt lists the SEC substitute before the web page; the default chain puts the verbatim page
first because a transcript outranks a substitute, and the prompt's order is available as
``sources=["fmp", "sec_filings", "web", "memory"]`` (ADR-041).

**No fabricated transcript, ever.** Every text returned came from a named source in this call; a
page that is the wrong quarter, or does not parse as a call, is rejected; and when nothing can be
had the call raises rather than return something plausible.

**Copyright.** The result states the rights of its source (what may be stored, how many words may
be quoted); see :mod:`tools.transcript_rights`.

**Metering is per source** (ADR-033): FMP's 250/day, the page fetcher's own cap, and SEC's pacing.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

import httpx
from pydantic import BaseModel

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import (
    AraError,
    ConfigError,
    DataQualityError,
    EntityNotFoundError,
    FilingNotFoundError,
    LLMError,
    QuotaExhaustedError,
    ToolAuthError,
)
from ara.fallbacks import FallbacksConfig, load_fallbacks
from ara.fiscal import FiscalCalendarProvider, FiscalQuarter, fiscal_quarter, has_ended
from ara.http import build_async_client, default_user_agent
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.search_tiers import PublisherTiering, load_publisher_tiering
from tools.sec_client import EdgarClient
from tools.transcript_assemble import (
    MAX_GUIDANCE,
    cap_chunks,
    disclosure,
    provenance_for_substitute,
    provenance_for_transcript,
    substitute_chunks,
)
from tools.transcript_fmp import TOOL_NAME, FmpTranscriptAdapter
from tools.transcript_guidance import (
    GuidanceProposer,
    LlmGuidanceProposer,
    extract_guidance,
    extract_guidance_document,
    management_text,
    verify_proposals,
)
from tools.transcript_models import (
    EarningsTranscriptArgs,
    EarningsTranscriptData,
    FiscalPeriodInfo,
    GuidanceStatement,
    SourceAttempt,
    SourceName,
    TranscriptChunk,
)
from tools.transcript_parse import RawTranscript, parse_transcript
from tools.transcript_rights import TranscriptSources, load_transcript_sources
from tools.transcript_sec import SecCalendarProvider, SecSubstitute, SecSubstituteSource
from tools.transcript_web import IssuerPageSource
from tools.web_fetch import PageFetcher

__all__ = ["EarningsTranscriptTool", "MemoryLookup"]

CHAIN = "earnings_transcript"


class MemoryLookup(Protocol):
    """The slice of long-term memory (P15) this tool reads. Nothing implements it yet."""

    async def find_transcript(self, ticker: str, fiscal_label: str) -> RawTranscript | None:
        """Return a transcript stored earlier for ``ticker``/``fiscal_label``, or None."""
        ...


@dataclass(slots=True)
class _Served:
    """What a source returned: a transcript, or a non-transcript SEC substitute."""

    source: SourceName
    raw: RawTranscript | None = None
    substitute: SecSubstitute | None = None


@dataclass(slots=True)
class _Body:
    """The source-specific half of a result, before the common envelope is added."""

    chunks: list[TranscriptChunk]
    guidance: tuple[GuidanceStatement, ...]
    turns_total: int
    urls: tuple[str, ...]
    call_date: date | None
    provenance: tuple[Provenance, ...]
    method: str = "rules"
    rejected: int = 0
    notes: list[str] = field(default_factory=list)


class EarningsTranscriptTool(BaseTool):
    """Management commentary for a fiscal quarter: transcript, or a disclosed substitute."""

    name = "earnings_transcript"
    description = (
        "Retrieve what company management said for a FISCAL quarter: prepared remarks by speaker, "
        "each analyst question paired with the answer it drew, and the guidance statements, "
        "quoted verbatim with spans. Give the quarter as the company names it (Apple's Q1 is "
        "October-December). Free-tier sources rarely hold a verbatim transcript: when none is "
        "available the result is the SEC earnings release and MD&A, flagged not_a_transcript "
        "with a disclosure you must repeat - it has no analyst questions and cannot show how "
        "management answered. The result states what may be stored and how many words may be "
        "quoted. Use financial_data_api for figures and sec_filing_search for filings."
    )
    input_model = EarningsTranscriptArgs
    output_model = EarningsTranscriptData
    cache_class = "earnings_transcript"
    timeout_s = 60.0
    #: No executor-level provider: each source meters itself (see the module docstring).
    provider = None
    cost_requests = 0

    def __init__(
        self,
        *,
        calendars: FiscalCalendarProvider,
        fmp: FmpTranscriptAdapter | None = None,
        web: IssuerPageSource | None = None,
        sec: SecSubstituteSource | None = None,
        memory: MemoryLookup | None = None,
        proposer: GuidanceProposer | None = None,
        sources: TranscriptSources | None = None,
        fallbacks: FallbacksConfig | None = None,
        clock: Clock | None = None,
        closers: tuple[httpx.AsyncClient | EdgarClient, ...] = (),
    ) -> None:
        self._calendars = calendars
        self._fmp = fmp
        self._web = web
        self._sec = sec
        self._memory = memory
        self._proposer = proposer
        self._sources = sources or load_transcript_sources()
        self._fallbacks = fallbacks or load_fallbacks()
        self._clock = clock or SystemClock()
        self._closers = closers

    # ------------------------------------------------------------------ construction
    @classmethod
    def create(
        cls,
        settings: Settings,
        *,
        limiter: ProviderRateLimiter | None = None,
        governor: BudgetGovernor | None = None,
        cache: SqliteCache | None = None,
        clock: Clock | None = None,
        http: httpx.AsyncClient | None = None,
        edgar: EdgarClient | None = None,
        router: object | None = None,
        memory: MemoryLookup | None = None,
        tiering: PublisherTiering | None = None,
    ) -> EarningsTranscriptTool:
        """Assemble the tool with FMP, the issuer-page source and the SEC substitute.

        Pass the *same* ``limiter`` and ``governor`` the executor uses. ``router`` (an
        :class:`agent.llm.router.LLMRouter`) enables the LLM-assisted guidance pass; without it
        guidance is rules-only. ``http`` and ``edgar`` are injectable for tests; when omitted they
        are built here and closed by :meth:`aclose`.

        Raises:
            ara.errors.ConfigError: ``SEC_CONTACT_EMAIL`` is unset (the SEC source needs it).
        """
        resolved_clock = clock or SystemClock()
        client = http or build_async_client(
            settings=settings, user_agent=default_user_agent(settings), timeout_s=20.0
        )
        edgar_client = edgar or EdgarClient(
            settings, limiter=limiter, cache=cache, clock=resolved_clock
        )
        fmp_http = ProviderHttp(
            "fmp",
            ProviderGuard("fmp", governor=governor, limiter=limiter),
            client,
            tool=TOOL_NAME,
            headers={"User-Agent": default_user_agent(settings)},
        )
        sources = load_transcript_sources()
        fetcher = PageFetcher(
            client,
            guard=ProviderGuard("webfetch", governor=governor, limiter=limiter),
            clock=resolved_clock,
            cache=cache,
            # A call runs to ~55,000 characters inside ~300 KB of page; the default caps (1 MB,
            # 20,000 characters) are for snippets-plus and would cut a transcript off mid-call.
            max_bytes=3_000_000,
            max_chars=250_000,
        )
        owned: tuple[httpx.AsyncClient | EdgarClient, ...] = (
            *(() if http else (client,)),
            *(() if edgar else (edgar_client,)),
        )
        return cls(
            calendars=SecCalendarProvider(edgar_client),
            fmp=FmpTranscriptAdapter(fmp_http, settings),
            web=IssuerPageSource(fetcher, sources, tiering or load_publisher_tiering()),
            sec=SecSubstituteSource(edgar_client, clock=resolved_clock),
            memory=memory,
            proposer=LlmGuidanceProposer(router) if router is not None else None,
            sources=sources,
            clock=resolved_clock,
            closers=owned,
        )

    async def aclose(self) -> None:
        """Close the HTTP clients this tool created."""
        for closer in self._closers:
            await closer.aclose()

    # ------------------------------------------------------------------ run
    async def run(self, args: BaseModel) -> ToolResult:
        """Resolve the fiscal quarter, walk the sources, parse, and disclose.

        Raises:
            ara.errors.EntityNotFoundError: SEC knows no such company.
            ara.errors.DataQualityError: The company's fiscal year-end could not be determined.
            ara.errors.FilingNotFoundError: The quarter has not ended, or no source holds anything
                for it; the message accounts for every source tried.
        """
        if not isinstance(args, EarningsTranscriptArgs):
            raise TypeError(f"{TOOL_NAME} expects EarningsTranscriptArgs")
        retrieved_at = self._clock.now()
        calendar = await self._calendars.calendar_for(args.ticker)
        quarter = fiscal_quarter(calendar, args.year, int(args.quarter[1]))
        if not has_ended(quarter, retrieved_at.date()):
            raise FilingNotFoundError(
                f"{args.ticker} {quarter.label} ({quarter.calendar_months}) has not ended yet; "
                "there is no call or release to retrieve, and none is invented",
                tool=TOOL_NAME,
                context={"ticker": args.ticker, "label": quarter.label},
            )
        attempts: list[SourceAttempt] = []
        served = await self._walk(args, quarter, attempts)
        if served is None:
            raise _nothing(args, quarter, attempts)
        body = await self._body(served)
        return self._result(args, quarter, calendar.source, served, attempts, body, retrieved_at)

    async def _walk(
        self, args: EarningsTranscriptArgs, quarter: FiscalQuarter, attempts: list[SourceAttempt]
    ) -> _Served | None:
        """Try each source in order; return the first that supplies something."""
        runners: dict[SourceName, Callable[[], Awaitable[_Served]]] = {
            "fmp": lambda: self._from_fmp(args, quarter),
            "web": lambda: self._from_web(args, quarter),
            "sec_filings": lambda: self._from_sec(args, quarter),
            "memory": lambda: self._from_memory(args, quarter),
        }
        for source in args.sources:
            try:
                served = await runners[source]()
            except AraError as exc:
                attempts.append(_failure(source, exc))
                continue
            attempts.append(SourceAttempt(source=source, status="ok"))
            return served
        return None

    # ------------------------------------------------------------------ sources
    async def _from_fmp(self, args: EarningsTranscriptArgs, quarter: FiscalQuarter) -> _Served:
        if self._fmp is None:
            raise ConfigError("the FMP transcript source is not configured")
        raw = await self._fmp.fetch(args.ticker, quarter.fiscal_year, quarter.quarter)
        parse_transcript(raw.text)  # text that is not a call is rejected here, not returned
        return _Served("fmp", raw=raw)

    async def _from_web(self, args: EarningsTranscriptArgs, quarter: FiscalQuarter) -> _Served:
        if self._web is None:
            raise ConfigError("the issuer-page transcript source is not configured")
        raw = await self._web.fetch(args.ticker, quarter)
        parse_transcript(raw.text)
        return _Served("web", raw=raw)

    async def _from_sec(self, args: EarningsTranscriptArgs, quarter: FiscalQuarter) -> _Served:
        if self._sec is None:
            raise ConfigError("the SEC substitute source is not configured")
        return _Served("sec_filings", substitute=await self._sec.fetch(args.ticker, quarter))

    async def _from_memory(self, args: EarningsTranscriptArgs, quarter: FiscalQuarter) -> _Served:
        if self._memory is None:
            raise ConfigError(
                "ARA-1's long-term memory is not available yet (it is built in P15); "
                "nothing is returned from memory"
            )
        raw = await self._memory.find_transcript(args.ticker, quarter.label)
        if raw is None:
            raise FilingNotFoundError(
                f"memory holds no transcript for {args.ticker} {quarter.label}", tool=TOOL_NAME
            )
        parse_transcript(raw.text)
        return _Served("memory", raw=raw)

    # ------------------------------------------------------------------ assembly
    async def _body(self, served: _Served) -> _Body:
        retrieved = self._clock.now()
        if served.raw is not None:
            parsed = parse_transcript(served.raw.text)
            guidance, method, rejected, notes = await self._guidance(parsed)
            return _Body(
                chunks=list(parsed.chunks),
                guidance=guidance,
                turns_total=len(parsed.turns),
                urls=(served.raw.url,),
                call_date=served.raw.call_date,
                provenance=provenance_for_transcript(served.raw, served.source, retrieved),
                method=method,
                rejected=rejected,
                notes=[*parsed.notes, *notes, *([served.raw.note] if served.raw.note else [])],
            )
        substitute = served.substitute
        if substitute is None:
            raise DataQualityError("a source reported success with neither text nor documents")
        chunks = substitute_chunks(substitute)
        guidance = _document_guidance(substitute, chunks)
        return _Body(
            chunks=chunks,
            guidance=guidance,
            turns_total=0,
            urls=tuple(d.url for d in substitute.documents),
            call_date=substitute.call_date,
            provenance=provenance_for_substitute(substitute, retrieved),
            notes=[*substitute.notes, *(d.note for d in substitute.documents if d.note)],
        )

    async def _guidance(
        self, parsed: object
    ) -> tuple[tuple[GuidanceStatement, ...], str, int, list[str]]:
        """Rules guidance, then - if a proposer is configured - verified LLM additions."""
        from tools.transcript_parse import ParsedTranscript

        assert isinstance(parsed, ParsedTranscript)  # noqa: S101 - narrowing for the type checker
        rules = extract_guidance(parsed)
        if self._proposer is None:
            return rules, "rules", 0, []
        try:
            proposals = await self._proposer.propose(management_text(parsed))
        except LLMError as exc:
            return rules, "rules", 0, [f"LLM-assisted guidance was unavailable ({exc}); rules only"]
        merged, rejected = verify_proposals(parsed, rules, proposals)
        rejected += int(getattr(self._proposer, "invalid", 0))
        notes: list[str] = []
        if rejected:
            notes.append(
                f"{rejected} model suggestion(s) were discarded because their quote or figures "
                "did not verify against the transcript"
            )
        if getattr(self._proposer, "truncated", False):
            notes.append(
                "the management text was longer than the model was shown; the rest is rules-only"
            )
        method = "rules+llm" if any(s.method == "rules+llm" for s in merged) else "rules"
        return merged, method, rejected, notes

    def _result(
        self,
        args: EarningsTranscriptArgs,
        quarter: FiscalQuarter,
        calendar_source: str,
        served: _Served,
        attempts: list[SourceAttempt],
        body: _Body,
        retrieved_at: datetime,
    ) -> ToolResult:
        rights = self._sources.rights_for(served.source)
        chunks, omitted = cap_chunks(body.chunks, args.max_chars)
        substitute = served.substitute
        data = EarningsTranscriptData(
            ticker=args.ticker,
            company_name=substitute.company.name if substitute else None,
            requested_quarter=args.quarter,
            requested_year=args.year,
            fiscal_period=FiscalPeriodInfo(
                label=quarter.label,
                start=quarter.start,
                end=quarter.end,
                convention=quarter.convention,
                calendar_months=quarter.calendar_months,
                exact_dates=quarter.exact_dates,
                calendar_source=calendar_source,
            ),
            source_used=served.source,
            source_label=served.raw.label if served.raw else "SEC earnings release and MD&A",
            is_transcript=served.raw is not None,
            not_a_transcript=served.raw is None,
            disclosure=disclosure(served.source, attempts, rights, substitute=substitute),
            document_urls=body.urls,
            call_date=body.call_date,
            rights=rights,
            chunks=chunks,
            turns_total=body.turns_total,
            guidance=body.guidance[:MAX_GUIDANCE],
            guidance_method="rules+llm" if body.method == "rules+llm" else "rules",
            guidance_rejected=body.rejected,
            omitted_chunks=omitted,
            attempts=tuple(attempts),
            retrieved_at=retrieved_at,
            notes=tuple(dict.fromkeys(body.notes)),
        )
        penalty = self._fallbacks.penalty(CHAIN, served.source)
        fallback = penalty > 0
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.FALLBACK if fallback else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=body.provenance,
            confidence_penalty=penalty,
            served_by=served.source if fallback else None,
        )


# =============================================================================== helpers
def _document_guidance(
    substitute: SecSubstitute, chunks: list[TranscriptChunk]
) -> tuple[GuidanceStatement, ...]:
    """Rules-only guidance over each SEC document, with spans indexing that document."""
    found: list[GuidanceStatement] = []
    for index, document in enumerate(substitute.documents):
        ids = [c.chunk_id for c in chunks if c.document == index]
        pieces = [
            (piece.text, piece.char_span[0], chunk_id)
            for piece, chunk_id in zip(document.chunks, ids, strict=True)
        ]
        found.extend(extract_guidance_document(pieces, document=index, first_index=len(found) + 1))
    return tuple(found)


def _failure(source: SourceName, exc: AraError) -> SourceAttempt:
    status: str
    if isinstance(exc, FilingNotFoundError | EntityNotFoundError):
        status = "not_found"
    elif isinstance(exc, DataQualityError):
        status = "rejected"
    elif isinstance(exc, ConfigError | QuotaExhaustedError | ToolAuthError):
        status = "skipped"
    else:
        status = "error"
    return SourceAttempt(
        source=source,
        status=status,  # type: ignore[arg-type]
        error_class=exc.error_class.value,
        message=exc.message[:500],
    )


def _nothing(
    args: EarningsTranscriptArgs, quarter: FiscalQuarter, attempts: list[SourceAttempt]
) -> AraError:
    tried = "; ".join(
        f"{a.source}: {a.status}" + (f" - {a.message}" if a.message else "") for a in attempts
    )
    return FilingNotFoundError(
        f"no earnings-call transcript or substitute for {args.ticker} {quarter.label} "
        f"({quarter.calendar_months}) was found. Tried: {tried}. Nothing is invented."[:900],
        tool=TOOL_NAME,
        context={"ticker": args.ticker, "label": quarter.label},
    )
