"""``web_search`` (T02): web results with canonical de-duplication, dates and a source tier on each.

One call takes ``query``, ``num_results`` and an optional ``date_range`` and returns
:class:`~tools.search_models.SearchResult` rows - every one carrying its canonical URL, publisher,
**source tier and the basis for it**, ``published_at`` when known, and ``retrieved_at`` - plus an
account of what was dropped and which providers were tried
(:class:`~tools.search_models.WebSearchData`).

**The chain, and its honesty.** Providers are tried in the caller's order - by default Tavily
(keyed, ranked, dated), then DuckDuckGo (keyless, undated), then GDELT (keyless, dated news;
disabled until it can be verified, TD-041). A provider is *skipped* when it cannot be asked (no
key, disabled, allowance spent), *errored* when it was asked and failed (401, 429, 5xx, timeout,
bad markup), and *empty* when it answered with nothing usable; the next provider is tried in every
case. Each outcome is reported in ``attempts``. Nothing is hidden by a fallback: a result says
which provider supplied it, and a call served by anything but the first provider is ``partial``,
not ``ok``.

**Empty results are broadened once.** If no provider yields a usable result, the query is rewritten
by a small, auditable synonym table (:func:`~tools.search_normalize.broaden_query`) and the chain is
run once more; the rewritten query is reported as ``effective_query``. If that is also empty, the
call raises :class:`~ara.errors.DataQualityError` stating what was tried - it does not loop and does
not invent. An empty search is deliberately an *error*, not an empty success: the executor demands
provenance of every success (there is no source to cite for "nothing found"), caches successes (a
cached empty would later be replayed as ``ok``), and a chain walker must move to the next tool. If
*no* provider could answer at all, the first provider's own typed error is raised instead, so the
executor classifies a spent quota as a budget skip and a bad key as an auth failure.

**Metering is per provider, here** (ADR-033), against the same governor and limiter the executor
uses; Tavily is counted in credits (ERROR_LOG R8).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime

import httpx
from pydantic import BaseModel

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import AraError, ConfigError, DataQualityError, QuotaExhaustedError
from ara.http import build_async_client, default_user_agent
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.search_ddg import DuckDuckGoAdapter
from tools.search_gdelt import GdeltAdapter
from tools.search_models import (
    ProviderAttempt,
    SearchProvider,
    SearchResult,
    WebSearchArgs,
    WebSearchData,
)
from tools.search_normalize import NormalizedResults, broaden_query, normalize_hits
from tools.search_providers import (
    TOOL_NAME,
    AdapterOutput,
    SearchAdapter,
    SearchRequest,
    TavilyAdapter,
)
from tools.search_tiers import PublisherTiering, load_publisher_tiering

__all__ = ["WebSearchTool"]

_SKIPPED_ERRORS = (ConfigError, QuotaExhaustedError)
_SNIPPET_IN_PROVENANCE = 300


class _Pass:
    """The outcome of running the provider chain once for one query."""

    def __init__(self) -> None:
        self.attempts: list[ProviderAttempt] = []
        self.errors: list[AraError] = []
        self.answered = False
        self.normalized: NormalizedResults | None = None
        self.notes: list[str] = []


class WebSearchTool(BaseTool):
    """Web search across Tavily, DuckDuckGo and GDELT with normalised, tiered results."""

    name = "web_search"
    description = (
        "Search the web and return de-duplicated results, each with its URL, publisher, a source "
        "tier 1-5 (1 = regulatory filing, 4 = major news, 5 = social/unverified) with the basis "
        "for that tier, a publication date when known, and a snippet. Use for news, company "
        "announcements and context that structured data does not hold; use sec_filing_search for "
        "filings and financial_data_api for figures. Optional date_range keeps only results "
        "published inside it (undated results are then dropped and counted)."
    )
    input_model = WebSearchArgs
    output_model = WebSearchData
    cache_class = "web_search"
    timeout_s = 45.0
    #: No executor-level provider: each adapter meters its own (see the module docstring).
    provider = None
    cost_requests = 0

    def __init__(
        self,
        adapters: Mapping[SearchProvider, SearchAdapter],
        *,
        tiering: PublisherTiering | None = None,
        clock: Clock | None = None,
        closers: tuple[httpx.AsyncClient, ...] = (),
    ) -> None:
        self._adapters = dict(adapters)
        self._tiering = tiering or load_publisher_tiering()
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
        clock: Clock | None = None,
        http: httpx.AsyncClient | None = None,
        cache: SqliteCache | None = None,
    ) -> WebSearchTool:
        """Assemble the tool with the three production adapters.

        Pass the *same* ``limiter`` and ``governor`` the executor uses. ``http`` is injectable for
        tests; when omitted it is built here and closed by :meth:`aclose`. ``cache`` is accepted for
        symmetry with the other tools; the executor already caches this tool's whole result.
        """
        del cache
        client = http or build_async_client(
            settings=settings, user_agent=default_user_agent(settings), timeout_s=15.0
        )
        headers = {"User-Agent": default_user_agent(settings)}

        def http_for(provider: SearchProvider) -> ProviderHttp:
            guard = ProviderGuard(provider, governor=governor, limiter=limiter)
            return ProviderHttp(provider, guard, client, tool=TOOL_NAME, headers=headers)

        adapters: dict[SearchProvider, SearchAdapter] = {
            "tavily": TavilyAdapter(http_for("tavily"), settings),
            "duckduckgo": DuckDuckGoAdapter(http_for("duckduckgo")),
            "gdelt": GdeltAdapter(http_for("gdelt")),
        }
        return cls(adapters, clock=clock, closers=() if http else (client,))

    async def aclose(self) -> None:
        """Close the HTTP client this tool created."""
        for closer in self._closers:
            await closer.aclose()

    # ------------------------------------------------------------------ run
    async def run(self, args: BaseModel) -> ToolResult:
        """Search, normalise, broaden once if empty, and report.

        Raises:
            ara.errors.ToolError: When *no* provider could be asked or answered, the first
                provider's own typed error (``QuotaExhaustedError``, ``ToolAuthError`` ...).
            ara.errors.ConfigError: When the only failures were configuration (no key, disabled).
            ara.errors.DataQualityError: Providers answered, but nothing usable survived - even
                after one broadened retry. The message says what was tried and what was dropped.
        """
        if not isinstance(args, WebSearchArgs):
            raise TypeError(f"{TOOL_NAME} expects WebSearchArgs, got {type(args).__name__}")
        retrieved_at = self._clock.now()
        request = SearchRequest(
            query=args.query,
            num_results=args.num_results,
            topic=args.topic,
            start=args.date_range.start if args.date_range else None,
            end=args.date_range.end if args.date_range else None,
        )
        first = await self._chain(args, request, retrieved_at, broadened=False)
        passes = [first]
        effective = args.query
        winner = first
        if not _has_results(first):
            wider = broaden_query(args.query) if first.answered else None
            if wider is not None:
                effective = wider
                second = await self._chain(
                    args,
                    SearchRequest(
                        query=wider,
                        num_results=request.num_results,
                        topic=request.topic,
                        start=request.start,
                        end=request.end,
                    ),
                    retrieved_at,
                    broadened=True,
                )
                passes.append(second)
                winner = second
        if not any(p.answered for p in passes):
            raise next(e for p in passes for e in p.errors)

        results = winner.normalized.results if winner.normalized else ()
        dropped = winner.normalized.dropped if winner.normalized else {}
        attempts = tuple(a for p in passes for a in p.attempts)
        if not results:
            raise DataQualityError(_empty_message(args, effective, attempts, dropped))
        notes = _notes(passes, args, effective, results, dropped)
        data = WebSearchData(
            query=args.query,
            effective_query=effective,
            broadened=effective != args.query,
            retrieved_at=retrieved_at,
            results=results,
            attempts=attempts,
            dropped=dropped,
            notes=tuple(notes),
        )
        first_provider = args.providers[0]
        degraded = any(a.status in {"error", "skipped"} for a in attempts) or (
            results[0].provider != first_provider
        )
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if degraded else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=tuple(_provenance(r) for r in results),
        )

    async def _chain(
        self, args: WebSearchArgs, request: SearchRequest, now: datetime, *, broadened: bool
    ) -> _Pass:
        """Try providers in order until one yields a usable result."""
        outcome = _Pass()
        for name in args.providers:
            adapter = self._adapters.get(name)
            if adapter is None:
                outcome.attempts.append(
                    ProviderAttempt(
                        provider=name,
                        status="skipped",
                        error="no adapter is configured for this provider",
                        broadened=broadened,
                    )
                )
                continue
            try:
                output = await adapter.search(request)
            except AraError as exc:
                outcome.errors.append(exc)
                outcome.attempts.append(_failure(name, exc, broadened))
                continue
            outcome.answered = True
            outcome.notes.extend(output.notes)
            normalized = normalize_hits(
                [(name, output.hits)],
                tiering=self._tiering,
                retrieved_at=now,
                date_range=args.date_range,
                limit=args.num_results,
            )
            outcome.attempts.append(_success(name, output, normalized, broadened))
            outcome.normalized = normalized
            if normalized.results:
                break
        return outcome


# =============================================================================== helpers
def _has_results(outcome: _Pass) -> bool:
    return bool(outcome.normalized and outcome.normalized.results)


def _failure(name: SearchProvider, exc: AraError, broadened: bool) -> ProviderAttempt:
    return ProviderAttempt(
        provider=name,
        status="skipped" if isinstance(exc, _SKIPPED_ERRORS) else "error",
        error_class=exc.error_class.value,
        error=exc.message[:500],
        broadened=broadened,
    )


def _success(
    name: SearchProvider, output: AdapterOutput, normalized: NormalizedResults, broadened: bool
) -> ProviderAttempt:
    return ProviderAttempt(
        provider=name,
        status="ok" if normalized.results else "empty",
        results_returned=len(output.hits),
        credits_used=output.credits_used,
        broadened=broadened,
    )


def _notes(
    passes: list[_Pass],
    args: WebSearchArgs,
    effective: str,
    results: tuple[SearchResult, ...],
    dropped: dict[str, int],
) -> list[str]:
    notes: list[str] = []
    if effective != args.query:
        notes.append(f"no result for the query; retried once, broadened to {effective!r}")
    if args.date_range is not None and dropped.get("undated"):
        notes.append(
            f"{dropped['undated']} result(s) dropped because the provider gave no publication date "
            "to test against date_range"
        )
    for outcome in passes:
        for note in outcome.notes:
            if note not in notes:
                notes.append(note)
    return notes


def _empty_message(
    args: WebSearchArgs,
    effective: str,
    attempts: tuple[ProviderAttempt, ...],
    dropped: dict[str, int],
) -> str:
    """Say what was tried, compactly: the executor keeps at most 500 characters of an error."""
    tried = "; ".join(
        f"{a.provider}{' (broadened)' if a.broadened else ''}: {a.status}" for a in attempts
    )
    wider = f", then {effective!r}" if effective != args.query else ""
    why = f"; dropped {dropped}" if dropped else ""
    return (
        f"web_search found no usable result for {args.query!r}{wider} - {tried}{why}. "
        "No result is invented."
    )[:500]


def _provenance(result: SearchResult) -> Provenance:
    return Provenance(
        tool=TOOL_NAME,
        doc_type=DocType.NEWS_ARTICLE if result.published_at else DocType.WEB_PAGE,
        tier=result.tier,
        url=result.url,
        retrieved_at=result.retrieved_at,
        as_of=result.published_at.date() if result.published_at else None,
        snippet=result.snippet[:_SNIPPET_IN_PROVENANCE] or None,
    )
