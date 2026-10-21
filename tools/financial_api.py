"""``financial_data_api`` (T04): normalised statements and ratios from several providers.

One call asks for a statement (income, balance, cash flow or ratios), annual or quarterly, for a
number of fiscal years, from one or more providers. Whatever the provider, the answer is the same
shape: :class:`~tools.fin_models.DataPoint` values in base units with a unit, a currency, a fiscal
period carrying its convention, and the provider and source field each came from - so synthesis can
compare figures rather than dialects. With two or more providers it also reports the discrepancy per
metric and period (:mod:`tools.fin_reconcile`).

**Who walks the fallback chain.** The prompt asks for fallback *members*, not the walker: P34 will
call this tool with ``providers=["sec_xbrl"]``, then ``["yahoo"]``, and so on. Until then a caller
names the providers it wants, and the tool's own behaviour is: every named provider is attempted,
concurrently; a provider that fails is *reported* (error class and message) and the others still
answer; only when **all** fail does the call raise - re-raising the first provider's own typed
error, so the executor classifies a quota exhaustion as a budget skip and an unknown ticker as data
quality.

**Metering is per provider, here, not in the executor** (:mod:`tools.fin_providers`): this tool
declares no executor-level provider, because one call may touch FMP, SEC and Yahoo and the executor
can charge only one.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import date, datetime

import httpx
from pydantic import BaseModel

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import AraError
from ara.http import build_async_client, default_user_agent
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.fin_alphavantage import AlphaVantageAdapter
from tools.fin_assemble import Assembly, assemble
from tools.fin_fmp import FmpAdapter
from tools.fin_metrics import DERIVED_RATIOS, METRICS, RATIO_METRICS, MetricDef, metrics_for
from tools.fin_models import (
    CompanyRef,
    FinancialData,
    FinancialDataArgs,
    ProviderName,
    ProviderReport,
)
from tools.fin_providers import (
    PROFILES,
    TOOL_NAME,
    FetchRequest,
    ProviderAdapter,
    ProviderFetch,
    ProviderGuard,
    ProviderHttp,
)
from tools.fin_reconcile import reconcile
from tools.fin_xbrl import XbrlAdapter
from tools.fin_yahoo import YahooAdapter
from tools.sec_client import EdgarClient

__all__ = ["FinancialDataApiTool"]

_BY_NAME: dict[str, MetricDef] = {metric.name: metric for metric in METRICS}
_DOC_TYPE: dict[ProviderName, DocType] = {
    "sec_xbrl": DocType.XBRL_FACTS,
    "fmp": DocType.FINANCIAL_STATEMENT,
    "yahoo": DocType.FINANCIAL_STATEMENT,
    "alphavantage": DocType.FINANCIAL_STATEMENT,
}


class FinancialDataApiTool(BaseTool):
    """Structured financial statements and ratios, normalised across providers."""

    name = "financial_data_api"
    description = (
        "Structured financial statements (income, balance sheet, cash flow) and ratios for a "
        "US-listed company, annual or quarterly, normalised to canonical metric names, base units, "
        "currency and fiscal periods, each figure tagged with its provider and source field. "
        "Name two or more providers (fmp, sec_xbrl, yahoo, alphavantage) to get a cross-provider "
        "discrepancy report. Prefer this over reading statement text from a filing; use "
        "sec_filing_search for narrative, risk factors and segment disclosures."
    )
    input_model = FinancialDataArgs
    output_model = FinancialData
    #: Per-call classes are chosen by :meth:`cache_class_for`; this is only the fallback default.
    cache_class = "financial_statement_quarterly"
    timeout_s = 30.0
    #: No executor-level provider: each adapter meters its own (see the module docstring).
    provider = None
    cost_requests = 0

    def __init__(
        self,
        adapters: Mapping[ProviderName, ProviderAdapter],
        *,
        clock: Clock | None = None,
        closers: tuple[httpx.AsyncClient | EdgarClient, ...] = (),
    ) -> None:
        self._adapters = dict(adapters)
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
    ) -> FinancialDataApiTool:
        """Assemble the tool with all four production adapters.

        Pass the *same* ``limiter`` and ``governor`` the executor uses, so one bucket and one set of
        quota counters cover the whole system. ``http`` and ``edgar`` are injectable for tests; when
        omitted they are built here and closed by :meth:`aclose`.

        Raises:
            ara.errors.ConfigError: ``SEC_CONTACT_EMAIL`` is unset (the SEC adapter needs it).
        """
        resolved_clock = clock or SystemClock()
        client = http or build_async_client(
            settings=settings, user_agent=default_user_agent(settings), timeout_s=30.0
        )
        edgar_client = edgar or EdgarClient(
            settings, limiter=limiter, cache=cache, clock=resolved_clock
        )

        def http_for(name: ProviderName) -> ProviderHttp:
            key = PROFILES[name].budget_key or name
            guard = ProviderGuard(key, governor=governor, limiter=limiter)
            return ProviderHttp(
                name, guard, client, headers={"User-Agent": default_user_agent(settings)}
            )

        adapters: dict[ProviderName, ProviderAdapter] = {
            "fmp": FmpAdapter(http_for("fmp"), settings, clock=resolved_clock),
            "sec_xbrl": XbrlAdapter(edgar_client, clock=resolved_clock),
            "yahoo": YahooAdapter(http_for("yahoo"), clock=resolved_clock),
            "alphavantage": AlphaVantageAdapter(
                http_for("alphavantage"), settings, clock=resolved_clock
            ),
        }
        owned: tuple[httpx.AsyncClient | EdgarClient, ...] = (
            *(() if http else (client,)),
            *(() if edgar else (edgar_client,)),
        )
        return cls(adapters, clock=resolved_clock, closers=owned)

    async def aclose(self) -> None:
        """Close the HTTP clients this tool created."""
        for closer in self._closers:
            await closer.aclose()

    def cache_class_for(self, args: BaseModel) -> str | None:
        """Annual history changes only on restatement (30 days); quarterly data moves sooner (7)."""
        if isinstance(args, FinancialDataArgs):
            return (
                "financial_statement_annual"
                if args.period == "annual"
                else "financial_statement_quarterly"
            )
        return None

    # ------------------------------------------------------------------ run
    async def run(self, args: BaseModel) -> ToolResult:
        """Fetch from every named provider, normalise, align, reconcile and report.

        Raises:
            ara.errors.SchemaValidationError: ``metrics`` names a metric this statement lacks.
            ara.errors.ToolError: When *every* provider failed, the first one's own typed error
                (``QuotaExhaustedError``, ``EntityNotFoundError``, ``ToolAuthError`` ...).
        """
        if not isinstance(args, FinancialDataArgs):
            raise TypeError(f"{TOOL_NAME} expects FinancialDataArgs, got {type(args).__name__}")
        wanted, ignored = _validate_metrics(args)
        request = _build_request(args, wanted)
        retrieved_at = self._clock.now()

        outcomes = await asyncio.gather(*(self._attempt(name, request) for name in args.providers))
        fetches = [o for o in outcomes if isinstance(o, ProviderFetch)]
        failures = {
            name: o
            for name, o in zip(args.providers, outcomes, strict=True)
            if isinstance(o, AraError)
        }
        if not fetches:
            raise next(iter(failures.values()))

        assembly = assemble(fetches, request, wanted)
        reconciliation = (
            reconcile(assembly.datapoints) if args.reconcile and len(fetches) > 1 else ()
        )
        reports = tuple(
            self._report(name, request, outcome, assembly)
            for name, outcome in zip(args.providers, outcomes, strict=True)
        )
        notes = list(assembly.notes)
        if ignored:
            notes.append(ignored)
        notes.extend(f"{n.provider}: {note}" for n in fetches for note in n.notes)
        data = FinancialData(
            company=_company(args.ticker, fetches),
            statement_type=args.statement_type,
            period_kind=args.period,
            years_requested=args.years,
            retrieved_at=retrieved_at,
            providers=reports,
            periods=assembly.periods,
            datapoints=assembly.datapoints,
            reconciliation=reconciliation,
            missing_periods=assembly.missing,
            notes=tuple(notes),
        )
        degraded = (
            bool(failures)
            or bool(assembly.missing)
            or any(r.status != "ok" for r in reports)
            or not assembly.datapoints
        )
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if degraded else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=_provenance(fetches, assembly, retrieved_at),
        )

    async def _attempt(self, name: ProviderName, request: FetchRequest) -> ProviderFetch | AraError:
        """Run one provider and return its failure instead of raising it (a defect still raises)."""
        try:
            return await self._adapters[name].fetch(request)
        except AraError as exc:
            return exc

    @staticmethod
    def _report(
        name: ProviderName,
        request: FetchRequest,
        outcome: ProviderFetch | AraError,
        assembly: Assembly,
    ) -> ProviderReport:
        profile = PROFILES[name]
        if isinstance(outcome, AraError):
            return ProviderReport(
                provider=name,
                label=profile.label,
                tier=profile.tier,
                official=profile.official,
                status="error",
                periods_requested=request.count,
                periods_returned=0,
                error_class=outcome.error_class.value,
                error=outcome.message[:500],
            )
        covered = assembly.covered.get(name, ())
        short = len(outcome.periods) < outcome.requested or outcome.salvaged > 0
        return ProviderReport(
            provider=name,
            label=profile.label,
            tier=profile.tier,
            official=profile.official,
            status="partial" if short else "ok",
            periods_requested=request.count,
            periods_returned=len(covered),
            period_ends=covered,
            url=outcome.url,
            retrieved_at=outcome.retrieved_at,
            limited_by=outcome.limited_by,
            notes=tuple(outcome.notes),
        )


# =============================================================================== helpers
def _validate_metrics(args: FinancialDataArgs) -> tuple[frozenset[str] | None, str]:
    """Check a ``metrics`` filter against this statement's canonical names.

    Returns the canonical names to fetch (None for no filter) and a note about names that were
    dropped. An empty list names no metric, so it filters nothing: a model that writes
    ``metrics: []`` means "all of them", and answering with zero datapoints would make the call look
    partial for nothing. Names the statement lacks are never an error: a model guessing ``eps`` or
    ``operatingMargin`` repeated the mistake five times in a row and lost every figure. The known
    names are fetched, or the whole statement when none is known, and the note says so.
    """
    if not args.metrics:
        return None, ""
    valid = (
        set(RATIO_METRICS)
        if args.statement_type == "ratios"
        else {m.name for m in metrics_for(args.statement_type)}
    )
    # A model writes ``net_income`` where the canonical name is ``NetIncome``; spelling is not a
    # different metric, so case and underscores are ignored when matching.
    by_key = {_metric_key(name): name for name in valid}
    resolved = {m: by_key.get(_metric_key(m)) for m in args.metrics}
    unknown = sorted(m for m, name in resolved.items() if name is None)
    known = frozenset(name for name in resolved.values() if name is not None)
    if not unknown:
        return known, ""
    elsewhere = {
        m: other
        for m in unknown
        for other in ("income", "balance", "cashflow")
        if other != args.statement_type
        and _metric_key(m) in {_metric_key(x.name) for x in metrics_for(other)}
    }
    hint = "".join(f"; {m!r} is a {other} metric" for m, other in elsewhere.items())
    scope = "the named metrics" if known else "the whole statement"
    note = (
        f"not fetched as named: {unknown} are not {args.statement_type} metrics{hint}; returned "
        f"{scope} (valid names: {sorted(valid)})"
    )
    return (known or None), note


def _metric_key(name: str) -> str:
    """Return ``name`` lower-cased with separators removed, for spelling-insensitive matching."""
    return "".join(ch for ch in name.lower() if ch.isalnum())


def _build_request(args: FinancialDataArgs, wanted: frozenset[str] | None) -> FetchRequest:
    """Work out which canonical metrics the adapters must extract to satisfy ``args``."""
    ratios = args.statement_type == "ratios"
    if ratios:
        needed = {name for pair in DERIVED_RATIOS.values() for name in pair}
        if wanted is not None:
            needed = {n for r in wanted if r in DERIVED_RATIOS for n in DERIVED_RATIOS[r]}
        definitions = tuple(_BY_NAME[n] for n in _order(needed))
    else:
        pool = metrics_for(args.statement_type)
        chosen = {m.name for m in pool} if wanted is None else set(wanted)
        if "FreeCashFlow" in chosen:
            chosen |= {"OperatingCashFlow", "CapitalExpenditure"}
        definitions = tuple(m for m in pool if m.name in chosen)
    count = args.years if args.period == "annual" else args.years * 4
    return FetchRequest(
        ticker=args.ticker.upper(),
        statement_type=args.statement_type,
        kind=args.period,
        count=count,
        metrics=definitions,
        want_ratios=ratios,
    )


def _order(names: set[str]) -> list[str]:
    """Names in the canonical registry order, so requests (and cassette URLs) are deterministic."""
    return [m.name for m in METRICS if m.name in names]


def _company(ticker: str, fetches: list[ProviderFetch]) -> CompanyRef:
    """Identify the company from whichever provider stated a CIK or name."""
    cik = next((f.cik for f in fetches if f.cik), None)
    name = next((f.company_name for f in fetches if f.company_name), None)
    return CompanyRef(ticker=ticker.upper(), cik=cik, name=name)


def _provenance(
    fetches: list[ProviderFetch], assembly: Assembly, retrieved_at: datetime
) -> tuple[Provenance, ...]:
    """One entry per provider, plus one per SEC accession a datapoint cites."""
    entries: list[Provenance] = []
    latest: dict[ProviderName, date] = {}
    for point in assembly.datapoints:
        latest[point.provider] = max(latest.get(point.provider, point.period_end), point.period_end)
    for fetch in sorted(fetches, key=lambda f: PROFILES[f.provider].priority):
        profile = PROFILES[fetch.provider]
        entries.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=_DOC_TYPE[fetch.provider],
                tier=profile.tier,
                url=fetch.url,
                retrieved_at=fetch.retrieved_at or retrieved_at,
                as_of=latest.get(fetch.provider),
            )
        )
    xbrl = next((f for f in fetches if f.provider == "sec_xbrl"), None)
    by_accession: dict[str, tuple[date, date]] = {}  # accession -> (filed, latest period end)
    for point in assembly.datapoints:
        if point.provider == "sec_xbrl" and point.accession and point.filed:
            filed, end = by_accession.get(point.accession, (point.filed, point.period_end))
            by_accession[point.accession] = (filed, max(end, point.period_end))
    for accession, (_filed, end) in sorted(
        by_accession.items(), key=lambda kv: kv[1], reverse=True
    ):
        entries.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=DocType.XBRL_FACTS,
                tier=1,
                url=xbrl.url if xbrl else None,
                accession=accession,
                retrieved_at=(xbrl.retrieved_at if xbrl and xbrl.retrieved_at else retrieved_at),
                as_of=end,
            )
        )
    return tuple(entries)
