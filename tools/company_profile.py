"""``company_profile`` (T08): a company's identity, market facts and officers - cross-verified.

One call takes a ``ticker`` and returns a
:class:`~tools.profile_models.CompanyProfileData`: name, CIK, exchange, sector and industry (with
SEC's SIC), a business description, market cap (dated,
with the share counts it can be checked against), fiscal year end, headquarters, executives, and the
company's listing status. **Every value carries an origin** - source, as-of date, URL or accession.

**Sources, and what each is trusted for** (SEC tier 1, FMP tier 2):

* **SEC submissions** - legal name, CIK, exchange, SIC, fiscal year end, business address, filing
  history (the basis of new-IPO detection).
* **Latest 10-K** - the opening of Item 1 verbatim as the description, and the executive-officer
  table if the 10-K has one.
* **Latest DEF 14A** - officers, *only if* the 10-K gave none (Apple's defers to its proxy).
* **SEC XBRL** - the cover-page share count, an independent check on FMP's.
* **FMP** - market cap, sector, industry, employees, key executives, FMP's own description.

**The entity guard.** The ticker must be in SEC's registry (``EntityNotFoundError`` otherwise - a
private company, a typo, or a listing too new to appear); FMP's data is used only if it is for the
same company (:func:`~tools.profile_assemble.entity_guard`).

**Disagreement is reported, not resolved** (:mod:`tools.profile_conflicts`): executives are returned
*per source* with each source's date, and a conflict lists both sides.

**Degradation is disclosed.** If FMP cannot be used the profile is SEC-only, ``partial``, with a
confidence penalty (``config/fallbacks.yaml``); a source that fails is reported in
``executive_sources`` or ``disclosures``, never silently dropped.

**Metering is per source** (ADR-033): FMP's four requests are counted by the provider guard, and
SEC is paced by its client.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable
from typing import TypeVar

import httpx
from pydantic import BaseModel

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import AraError, EntityNotFoundError, QuotaExhaustedError
from ara.fallbacks import FallbacksConfig, load_fallbacks
from ara.http import build_async_client, default_user_agent
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.profile_assemble import (
    ProfileInputs,
    address_from_sec,
    entity_guard,
    fiscal_year_end,
    fmp_origin,
    identity_conflicts,
    listing_status,
    sec_origin,
    sic_info,
)
from tools.profile_execs import (
    all_executive_conflicts,
    executives_from_sources,
    leadership_filings,
)
from tools.profile_fmp import TOOL_NAME, FmpProfileAdapter
from tools.profile_market import market_cap_info
from tools.profile_models import (
    CompanyProfileArgs,
    CompanyProfileData,
    Conflict,
    ProfileSource,
    Sourced,
)
from tools.profile_report import descriptions, disclosures_for, executive_reports, provenance_for
from tools.profile_sec import (
    ProxyStatement,
    read_annual_report,
    read_cover_page_shares,
    read_proxy,
)
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.sec_client import EdgarClient

__all__ = ["CompanyProfileTool"]

CHAIN = "company_profile"
_T = TypeVar("_T")


class CompanyProfileTool(BaseTool):
    """Cross-verified company profile (see the module docstring)."""

    name = "company_profile"
    description = (
        "Profile of a US-listed company by ticker: legal name, CIK, exchange, sector and industry "
        "(plus SEC's SIC code), the opening of its 10-K business description, market cap with its "
        "date and share counts, fiscal year end, headquarters, and executives with the source and "
        "date of each listing. Sources that disagree (executives especially) are both returned "
        "with "
        "provenance in 'conflicts'. 'listing' says whether the company is a recent IPO with little "
        "SEC history. A ticker SEC does not list (private company, typo, too new) is an "
        "EntityNotFound error, never a guess."
    )
    input_model = CompanyProfileArgs
    output_model = CompanyProfileData
    cache_class = "company_profile"
    timeout_s = 45.0
    #: No executor-level provider: FMP's four requests are metered by the adapter's own guard and
    #: SEC by its client (ADR-033), so charging here too would bill one call twice.
    provider = None
    cost_requests = 0
    fallbacks = ("sec_filing_search", "financial_data_api", "web_search")

    def __init__(
        self,
        edgar: EdgarClient,
        fmp: FmpProfileAdapter,
        *,
        clock: Clock | None = None,
        fallbacks: FallbacksConfig | None = None,
        closers: tuple[httpx.AsyncClient | EdgarClient, ...] = (),
    ) -> None:
        self._edgar = edgar
        self._fmp = fmp
        self._clock = clock or SystemClock()
        self._fallbacks = fallbacks or load_fallbacks()
        self._closers = closers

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
    ) -> CompanyProfileTool:
        """Assemble the tool with the production SEC client and FMP adapter.

        Pass the *same* ``limiter`` and ``governor`` the executor uses. ``http`` and ``edgar`` are
        injectable for tests; when omitted they are built here and closed by :meth:`aclose`.

        Raises:
            ara.errors.ConfigError: ``SEC_CONTACT_EMAIL`` is unset (SEC requires it).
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
        owned: tuple[httpx.AsyncClient | EdgarClient, ...] = (
            *(() if http else (client,)),
            *(() if edgar else (edgar_client,)),
        )
        return cls(
            edgar_client,
            FmpProfileAdapter(fmp_http, settings, clock=resolved_clock),
            clock=resolved_clock,
            closers=owned,
        )

    async def aclose(self) -> None:
        """Close the clients this tool created."""
        for closer in self._closers:
            await closer.aclose()

    # ------------------------------------------------------------------------------- run
    async def run(self, args: BaseModel) -> ToolResult:
        """Resolve, fetch from every source, cross-check and assemble.

        Raises:
            ara.errors.EntityNotFoundError: SEC's registry lists no such ticker (a private company,
                a typo, or a listing too new to appear), or has no record for its CIK.
            ara.errors.ToolError: SEC refused or failed the identity lookup.
        """
        if not isinstance(args, CompanyProfileArgs):
            raise TypeError(f"{TOOL_NAME} expects CompanyProfileArgs, got {type(args).__name__}")
        now = self._clock.now()
        try:
            company = await self._edgar.resolve_ticker(args.ticker)
        except EntityNotFoundError as exc:
            raise EntityNotFoundError(
                f"No profile: SEC's registry lists no company with ticker {args.ticker!r}. It is "
                "a private company, a mistyped ticker, a filer outside SEC's registry, or a "
                "listing too new to be in SEC's ticker file. Nothing is guessed.",
                tool=TOOL_NAME,
                context={"ticker": args.ticker},
            ) from exc
        subs = await self._edgar.submissions(company.cik)

        failures: dict[str, AraError] = {}
        fmp_raw, annual, shares = await asyncio.gather(
            _safe(self._fmp.fetch(args.ticker), "fmp", failures),
            _safe(read_annual_report(self._edgar, company, subs), "sec_10k", failures),
            _safe(read_cover_page_shares(self._edgar, company), "sec_xbrl", failures),
        )
        proxy: ProxyStatement | None = None
        if not (annual and annual.officers):
            proxy = await _safe(read_proxy(self._edgar, company, subs), "sec_def14a", failures)

        conflicts: list[Conflict] = []
        fmp = fmp_raw
        if fmp is not None and (mismatch := entity_guard(fmp, company, now)) is not None:
            conflicts.append(mismatch)
            failures["fmp"] = _MismatchError(mismatch.explanation)
            fmp = None
        inputs = ProfileInputs(args.ticker, now, company, subs, fmp, annual, proxy, shares)
        data = self._assemble(inputs, conflicts, failures)
        fmp_unusable = fmp is None
        degraded = fmp_unusable or data.description is None or not data.executives
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if degraded else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=provenance_for(inputs),
            confidence_penalty=self._fallbacks.penalty(CHAIN, "sec_only") if fmp_unusable else 0.0,
        )

    # --------------------------------------------------------------------------- assembly
    def _assemble(
        self, inputs: ProfileInputs, conflicts: list[Conflict], failures: dict[str, AraError]
    ) -> CompanyProfileData:
        fmp, annual, subs, company = inputs.fmp, inputs.annual, inputs.subs, inputs.company
        sec = sec_origin(inputs)
        disclosures: list[str] = []
        sources: list[ProfileSource] = ["sec_submissions"]
        exchange_value = subs.exchanges[0] if subs.exchanges else None
        exchange = (
            Sourced[str](value=exchange_value, origin=sec)
            if exchange_value
            else (
                Sourced[str](value=fmp.exchange, origin=fmp_origin(fmp, None))
                if fmp and fmp.exchange
                else None
            )
        )

        description, description_alt = descriptions(inputs)
        market_cap = None
        executives = executives_from_sources(inputs, fmp)
        leadership = leadership_filings(subs, self._edgar, inputs.now)
        if fmp is not None:
            sources.append("fmp")
            market_cap, share_conflicts = market_cap_info(inputs, fmp)
            conflicts.extend(share_conflicts)
            conflicts.extend(identity_conflicts(inputs, fmp))
            disclosures.extend(fmp.notes)
        conflicts.extend(all_executive_conflicts(executives, leadership))
        for source, flag in (
            ("sec_10k", annual),
            ("sec_def14a", inputs.proxy),
            ("sec_xbrl", inputs.shares),
        ):
            if flag is not None:
                sources.append(source)  # type: ignore[arg-type]
        listing = listing_status(inputs, fmp)
        disclosures.extend(
            disclosures_for(inputs, listing.status, failures, description is not None)
        )

        hq = address_from_sec(subs)
        fy = fiscal_year_end(subs.fiscal_year_end)
        sic = sic_info(subs)
        return CompanyProfileData(
            ticker=inputs.ticker,
            retrieved_at=inputs.now,
            name=Sourced[str](value=company.name, origin=sec),
            cik=Sourced[str](value=company.cik, origin=sec),
            exchange=exchange,
            sector=Sourced[str](value=fmp.sector, origin=fmp_origin(fmp, None))
            if fmp and fmp.sector
            else None,
            industry=Sourced[str](value=fmp.industry, origin=fmp_origin(fmp, None))
            if fmp and fmp.industry
            else None,
            sic=Sourced(value=sic, origin=sec) if sic else None,
            description=description,
            description_alt=description_alt,
            market_cap=market_cap,
            fiscal_year_end=Sourced(value=fy, origin=sec) if fy else None,
            headquarters=Sourced(value=hq, origin=sec) if hq else None,
            employees=Sourced[int](value=fmp.employees, origin=fmp_origin(fmp, None))
            if fmp and fmp.employees
            else None,
            executives=executives,
            executive_sources=executive_reports(inputs, failures),
            leadership_filings=leadership,
            listing=listing,
            conflicts=tuple(conflicts),
            sources_used=tuple(dict.fromkeys(sources)),
            disclosures=tuple(disclosures),
        )


class _MismatchError(AraError):
    """Internal: FMP described another company; carried only to explain a disclosure."""


async def _safe(work: Awaitable[_T], label: str, failures: dict[str, AraError]) -> _T | None:
    """Run one source; record its typed failure and return None."""
    try:
        return await work
    except QuotaExhaustedError as exc:
        failures[label] = exc
    except AraError as exc:
        failures[label] = exc
    return None
