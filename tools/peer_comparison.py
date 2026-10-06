"""``peer_comparison`` (T09): who the peers are, and how the company ranks against them.

One call takes a ``ticker``, ``num_peers`` and ``metrics`` and returns a ranked metric matrix across
the subject and its peers (:class:`~tools.peer_models.PeerComparisonData`), with the peer-selection
rationale and a statement of whether the columns describe comparable fiscal periods.

**Composition, not duplication.** The subject is profiled by ``company_profile`` (T08: SIC, market
cap, fiscal year end), every figure comes from ``financial_data_api`` (T04) and every segment from
``sec_filing_search`` (T01). This tool owns only what is peer-specific: choosing peers
(:mod:`tools.peer_choose`), laying figures side by side (:mod:`tools.peer_matrix`) and ranking them
(:mod:`tools.peer_rank`). Each composed tool meters its own providers (ADR-033), so this tool has no
executor-level provider and a call is billed exactly what its parts cost.

**Every cell has provenance and an absence has a reason.** A cell carries the provider, source
field, period, tier and retrieval time (or accession and URL for a segment). A company T04 could
not serve, a metric a provider lacks, a fiscal year a company has no period for: each is a ``None``
cell with its reason, never a blank and never a guess.

**Fiscal misalignment is flagged, not adjusted.** See :mod:`tools.peer_matrix`.

**Derived metrics (growth, segment margin) go through the calculation engine** (T12): ``create()``
wires :class:`~tools.calculation_engine.DecimalCalculator` in, so they are computed with the same
formulas as the tool. A tool built without one lists them in ``skipped_metrics`` with the dependency
named (:class:`~tools.peer_derived.CalculationEngine`; TD-069).

**Segment mode** (Challenge 4) compares a configured group's segments; see
:mod:`tools.peer_segments`.
"""

from __future__ import annotations

from datetime import UTC
from typing import Protocol

import httpx
from pydantic import BaseModel

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import AraError, DataQualityError, SchemaValidationError
from ara.fallbacks import FallbacksConfig, load_fallbacks
from ara.http import build_async_client, default_user_agent
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from ara.ratelimit import ProviderRateLimiter
from tools.base import BaseTool
from tools.calculation_engine import DecimalCalculator
from tools.company_profile import CompanyProfileTool
from tools.fin_models import FinancialData, StatementType
from tools.financial_api import FinancialDataApiTool
from tools.peer_candidates import LlmPeerProposer, PeerProposer
from tools.peer_choose import choose_peers
from tools.peer_config import PeerPolicy, SegmentMapping, load_peer_policy, load_segment_mapping
from tools.peer_derived import CalculationEngine, derive_cell
from tools.peer_fetch import fetch_matrix
from tools.peer_fmp import FmpPeerAdapter
from tools.peer_matrix import (
    Column,
    MetricPlan,
    build_alignment,
    build_rows,
    extract_column,
    plan_metrics,
)
from tools.peer_models import (
    PeerComparisonArgs,
    PeerComparisonData,
    SkippedMetric,
)
from tools.peer_report import dedupe, disclosures_for, selection_provenance, subject_of
from tools.peer_segments import FilingRunner, run_segments
from tools.profile_fmp import TOOL_NAME as _PROFILE_TOOL
from tools.profile_models import CompanyProfileArgs, CompanyProfileData
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.sec_client import EdgarClient
from tools.sec_edgar import SecFilingSearchTool

__all__ = ["PeerComparisonTool"]

TOOL_NAME = "peer_comparison"
CHAIN = "peer_comparison"
_FETCH_CONCURRENCY = 3
_FMP_FIRST: tuple[str, ...] = ("fmp", "sec_xbrl")


class Runner(Protocol):
    """A composed tool: anything with ``run(args) -> ToolResult``."""

    async def run(self, args: BaseModel) -> ToolResult:
        """Run the tool."""
        ...


class PeerComparisonTool(BaseTool):
    """Peer selection and a ranked metric matrix (see the module docstring)."""

    name = "peer_comparison"
    description = (
        "Compare a company with its peers. Selects peers by SEC SIC code and market-cap proximity "
        "(FMP's list, validated model suggestions, or peers you name) and returns a metric matrix "
        "(Revenue, NetIncome, GrossMargin, OperatingMargin, NetMargin ...) with each company's "
        "rank, the peer-selection rationale, per-cell provenance, and whether the companies' "
        "fiscal "
        "periods are aligned (misaligned periods are flagged, not adjusted). Missing values are "
        "explicit with a reason. Growth rates and other derived metrics need the calculation "
        "engine and are listed as not computed until it exists. mode='segment' with a "
        "segment_group (e.g. cloud_infrastructure) compares segments such as AWS, Intelligent "
        "Cloud and Google Cloud, with the comparability caveats rendered."
    )
    input_model = PeerComparisonArgs
    output_model = PeerComparisonData
    cache_class = "peer_comparison"
    timeout_s = 60.0
    #: No executor-level provider: the composed tools meter their own providers (ADR-033).
    provider = None
    cost_requests = 0
    unlock_after_challenge = 4
    fallbacks = ("company_profile", "financial_data_api", "vector_db_search")

    def __init__(
        self,
        profile: Runner,
        financial: Runner,
        filings: FilingRunner,
        edgar: EdgarClient,
        *,
        fmp: FmpPeerAdapter | None = None,
        proposer: PeerProposer | None = None,
        calculator: CalculationEngine | None = None,
        clock: Clock | None = None,
        policy: PeerPolicy | None = None,
        segments: SegmentMapping | None = None,
        fallbacks: FallbacksConfig | None = None,
        closers: tuple[httpx.AsyncClient | EdgarClient | Runner, ...] = (),
    ) -> None:
        self._profile = profile
        self._financial = financial
        self._filings = filings
        self._edgar = edgar
        self._fmp = fmp
        self._proposer = proposer
        self._calculator = calculator
        self._clock = clock or SystemClock()
        self._policy = policy or load_peer_policy()
        self._segments = segments or load_segment_mapping()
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
        router: object | None = None,
        calculator: CalculationEngine | None = None,
    ) -> PeerComparisonTool:
        """Assemble the tool over the production T08, T04 and T01 and FMP's peer endpoints.

        Pass the *same* ``limiter`` and ``governor`` the executor uses. ``router`` (an
        :class:`agent.llm.router.LLMRouter`) enables model peer suggestions; ``calculator``
        defaults to the calculation engine (T12), so growth and segment margins are computed, not
        skipped. ``http`` and ``edgar`` are injectable for tests.

        Raises:
            ara.errors.ConfigError: ``SEC_CONTACT_EMAIL`` is unset.
        """
        resolved_clock = clock or SystemClock()
        client = http or build_async_client(
            settings=settings, user_agent=default_user_agent(settings), timeout_s=30.0
        )
        edgar_client = edgar or EdgarClient(
            settings, limiter=limiter, cache=cache, clock=resolved_clock
        )
        shared = {
            "limiter": limiter,
            "governor": governor,
            "cache": cache,
            "clock": resolved_clock,
            "http": client,
            "edgar": edgar_client,
        }
        fmp_http = ProviderHttp(
            "fmp",
            ProviderGuard("fmp", governor=governor, limiter=limiter),
            client,
            tool=_PROFILE_TOOL,
            headers={"User-Agent": default_user_agent(settings)},
        )
        owned: tuple[httpx.AsyncClient | EdgarClient | Runner, ...] = (
            *(() if http else (client,)),
            *(() if edgar else (edgar_client,)),
        )
        return cls(
            CompanyProfileTool.create(settings, **shared),  # type: ignore[arg-type]
            FinancialDataApiTool.create(settings, **shared),  # type: ignore[arg-type]
            SecFilingSearchTool(edgar_client, clock=resolved_clock),
            edgar_client,
            fmp=FmpPeerAdapter(fmp_http, settings, clock=resolved_clock),
            proposer=LlmPeerProposer(router) if router is not None else None,
            calculator=calculator if calculator is not None else DecimalCalculator(),
            clock=resolved_clock,
            closers=owned,
        )

    async def aclose(self) -> None:
        """Close the clients this tool created."""
        for closer in self._closers:
            if isinstance(closer, httpx.AsyncClient | EdgarClient):
                await closer.aclose()

    # ------------------------------------------------------------------------------- run
    async def run(self, args: BaseModel) -> ToolResult:
        """Select peers, fetch and align their figures, rank, and report.

        Raises:
            ara.errors.EntityNotFoundError: The subject is not in SEC's registry.
            ara.errors.DataQualityError: No peer could be selected, or none of the requested
                metrics can be fetched.
            ara.errors.SchemaValidationError: ``segment_group`` names no configured group.
        """
        if not isinstance(args, PeerComparisonArgs):
            raise TypeError(f"{TOOL_NAME} expects PeerComparisonArgs, got {type(args).__name__}")
        if args.mode == "segment":
            return await self._segment_mode(args)
        return await self._company_mode(args)

    # ------------------------------------------------------------------- company mode
    async def _company_mode(self, args: PeerComparisonArgs) -> ToolResult:
        now = self._clock.now()
        requested = args.metrics or list(self._policy.matrix.default_metrics)
        plan = plan_metrics(requested, self._policy, engine=self._calculator is not None)
        if not plan.by_statement:
            raise DataQualityError(
                "none of the requested metrics can be fetched: "
                + "; ".join(f"{s.metric}: {s.reason}" for s in plan.skipped)
            )
        # Named peers fix the count: the caller asked for exactly those, not for num_peers.
        wanted_peers = (
            len(args.peers) if args.peers else min(args.num_peers, self._policy.matrix.max_peers)
        )
        profile_result = await self._profile.run(CompanyProfileArgs(ticker=args.ticker))
        subject = subject_of(CompanyProfileData.model_validate(profile_result.data))
        chosen = await choose_peers(
            subject,
            num_peers=wanted_peers,
            user_peers=args.peers,
            fmp=self._fmp,
            sec=self._edgar,
            proposer=self._proposer,
            policy=self._policy,
            now=now,
        )
        tickers = [subject.ticker, *chosen.selection.selected]
        fetched, provenance = await self._fetch_matrix(tickers, plan, args)
        columns = [
            extract_column(t, fetched[t], plan, fiscal_year=args.fiscal_year) for t in tickers
        ]
        await self._derive(columns, plan)
        fye = {t: chosen.evidence[t].fiscal_year_end for t in chosen.selection.selected}
        fye[subject.ticker] = subject.fiscal_year_end
        data = PeerComparisonData(
            mode="company",
            subject=subject.ticker,
            retrieved_at=now,
            period=args.period,
            selection=chosen.selection,
            rows=build_rows(columns, plan.display, self._policy, subject.ticker),
            alignment=build_alignment(
                columns, fye, subject.ticker, self._policy.alignment.tolerance_days
            ),
            skipped_metrics=plan.skipped,
            calculation_engine_available=self._calculator is not None,
            disclosures=tuple(
                disclosures_for(chosen.selection.notes, plan, columns, fetched, args)
            ),
        )
        degraded = bool(
            plan.skipped
            or len(chosen.selection.selected) < wanted_peers
            or any(c.value is None for row in data.rows for c in row.cells)
        )
        penalty = self._fallbacks.penalty(CHAIN, "llm_peers") if chosen.used_llm else 0.0
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if degraded else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=dedupe(
                [*profile_result.provenance, *selection_provenance(chosen, now), *provenance]
            ),
            confidence_penalty=penalty,
        )

    async def _fetch_matrix(
        self, tickers: list[str], plan: MetricPlan, args: PeerComparisonArgs
    ) -> tuple[dict[str, dict[StatementType, FinancialData | AraError]], list[Provenance]]:
        years = (
            2
            if args.fiscal_year is None
            else min(5, max(2, self._now_year() - args.fiscal_year + 1))
        )
        return await fetch_matrix(self._financial, tickers, plan, args.period, years)

    def _now_year(self) -> int:
        return self._clock.now().astimezone(UTC).year

    async def _derive(self, columns: list[Column], plan: MetricPlan) -> None:
        if self._calculator is None:
            return
        for column in columns:
            for metric in plan.derived:
                column.cells[metric] = await derive_cell(
                    self._calculator,
                    metric,
                    self._policy.matrix.derived_metrics[metric],
                    column.ticker,
                    column.cells,
                    column.prior,
                )

    # ------------------------------------------------------------------- segment mode
    async def _segment_mode(self, args: PeerComparisonArgs) -> ToolResult:
        now = self._clock.now()
        group_name = args.segment_group or ""
        group = self._segments.groups.get(group_name)
        if group is None:
            raise SchemaValidationError(
                f"segment_group {group_name!r} is not configured; available: "
                f"{', '.join(sorted(self._segments.groups))}",
                context={"available": sorted(self._segments.groups)},
            )
        base_metrics = ("SegmentRevenue", "SegmentOperatingIncome")
        requested = args.metrics or list(base_metrics)
        run = await run_segments(group_name, group, self._filings, now)
        derived = [m for m in requested if m in self._policy.matrix.derived_metrics]
        shown = [m for m in requested if m in base_metrics]
        skipped = []
        if derived and self._calculator is None:
            skipped = [
                SkippedMetric(
                    metric=m,
                    reason="derived metric: needs the calculation engine (P14), which is not "
                    "available, so it is not computed here",
                    depends_on="calculation_engine",
                )
                for m in derived
            ]
        elif self._calculator is not None:
            for column in run.columns:
                for metric in derived:
                    column.cells[metric] = await derive_cell(
                        self._calculator,
                        metric,
                        self._policy.matrix.derived_metrics[metric],
                        column.ticker,
                        column.cells,
                        column.prior,
                    )
            shown += derived
        unknown = [
            m
            for m in requested
            if m not in base_metrics and m not in self._policy.matrix.derived_metrics
        ]
        if unknown:
            raise SchemaValidationError(
                f"segment mode supports {', '.join(base_metrics)} and derived "
                f"{', '.join(self._policy.matrix.derived_metrics)}; got {', '.join(unknown)}"
            )
        subject = run.columns[0].ticker
        data = PeerComparisonData(
            mode="segment",
            subject=None,
            retrieved_at=now,
            period="annual",
            rows=build_rows(run.columns, shown, self._policy, subject),
            alignment=build_alignment(
                run.columns, run.fiscal_year_ends, subject, self._policy.alignment.tolerance_days
            ),
            skipped_metrics=tuple(skipped),
            segment=run.comparison,
            calculation_engine_available=self._calculator is not None,
            disclosures=tuple(run.disclosures),
        )
        degraded = bool(skipped or not run.comparison.like_for_like)
        return ToolResult(
            tool=TOOL_NAME,
            status=ToolStatus.PARTIAL if degraded else ToolStatus.OK,
            data=data.model_dump(mode="json"),
            provenance=tuple(run.provenance),
        )
