"""Registering the production tools (P25; Blueprint §6, the composition root's tool half).

One function builds the :class:`~tools.tool_registry.ToolRegistry` for a run. Every tool shares the
run's limiter, governor, cache, clock, HTTP client and EDGAR client, so one token bucket and one set
of quota counters cover the whole system (the point of each ``create`` docstring).

A tool that cannot be built here is **left unregistered, not faked**: the registry then reports it
declared-but-absent, the catalog marks it unavailable, and the planner plans around it. Today that
is ``fact_checker`` (its claim parser and entailer arrive with the verification pipeline, P31) and,
when no semantic memory is open, the two vector-database tools. :func:`absent_tools` names them for
the run summary.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import httpx

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.clock import Clock
from ara.config import Settings
from ara.ids import IdFactory
from ara.ratelimit import ProviderRateLimiter
from memory.semantic import SemanticMemory
from tools.base import RunMode
from tools.calculation_engine import CalculationEngineTool
from tools.company_profile import CompanyProfileTool
from tools.earnings_transcript import EarningsTranscriptTool
from tools.financial_api import FinancialDataApiTool
from tools.manifest import load_manifest
from tools.news_sentiment import NewsSentimentTool
from tools.peer_comparison import PeerComparisonTool
from tools.report_generator import ReportGeneratorTool
from tools.sec_client import EdgarClient
from tools.sec_edgar import SecFilingSearchTool
from tools.tool_registry import ToolRegistry
from tools.vector_db import VectorDbSearchTool, VectorDbStoreTool
from tools.web_search import WebSearchTool

__all__ = ["ToolServices", "absent_tools", "build_registry", "new_registry"]


@dataclass(frozen=True, slots=True)
class ToolServices:
    """The shared services every production tool is built over."""

    settings: Settings
    limiter: ProviderRateLimiter
    governor: BudgetGovernor
    cache: SqliteCache
    clock: Clock
    http: httpx.AsyncClient
    edgar: EdgarClient
    ids: IdFactory
    assets_dir: Path
    router: object | None = None
    semantic: SemanticMemory | None = None
    session_id: str | None = None
    challenges_completed: int | None = None
    """``None``: every enabled tool is available. A number: progression mode (ADR-012)."""


def new_registry(challenges_completed: int | None = None) -> ToolRegistry:
    """An empty registry over the shipped manifest, in the run mode the options ask for.

    ``None`` enables every enabled tool, which is what a challenge run needs. A number is
    progression mode: a tool with an ``unlock_after`` rule is available once that many challenges
    have completed (source B4.4, ADR-012).
    """
    return ToolRegistry(
        manifest=load_manifest(),
        run_mode=RunMode.ALL_ENABLED if challenges_completed is None else RunMode.PROGRESSION,
        challenges_completed=challenges_completed or 0,
    )


def build_registry(services: ToolServices) -> ToolRegistry:
    """Register every tool that can be built from ``services`` and return the registry."""
    s = services
    limiter, governor, cache, clock, http = s.limiter, s.governor, s.cache, s.clock, s.http
    calculator = CalculationEngineTool(clock=clock, ids=s.ids)
    registry = new_registry(s.challenges_completed)
    for tool in (
        SecFilingSearchTool(s.edgar, clock=clock),
        WebSearchTool.create(
            s.settings, limiter=limiter, governor=governor, cache=cache, clock=clock, http=http
        ),
        EarningsTranscriptTool.create(
            s.settings,
            limiter=limiter,
            governor=governor,
            cache=cache,
            clock=clock,
            http=http,
            edgar=s.edgar,
            router=s.router,
        ),
        FinancialDataApiTool.create(
            s.settings,
            limiter=limiter,
            governor=governor,
            cache=cache,
            clock=clock,
            http=http,
            edgar=s.edgar,
        ),
        NewsSentimentTool.create(
            s.settings,
            limiter=limiter,
            governor=governor,
            cache=cache,
            clock=clock,
            http=http,
            router=s.router,
        ),
        CompanyProfileTool.create(
            s.settings,
            limiter=limiter,
            governor=governor,
            cache=cache,
            clock=clock,
            http=http,
            edgar=s.edgar,
        ),
        PeerComparisonTool.create(
            s.settings,
            limiter=limiter,
            governor=governor,
            cache=cache,
            clock=clock,
            http=http,
            edgar=s.edgar,
            router=s.router,
        ),
        calculator,
        ReportGeneratorTool(assets_dir=s.assets_dir, clock=clock, ids=s.ids),
    ):
        registry.register(tool)
    if s.semantic is not None:
        registry.register(VectorDbSearchTool(s.semantic, clock=clock))
        registry.register(VectorDbStoreTool(s.semantic, session_id=s.session_id, clock=clock))
    return registry


def absent_tools(registry: ToolRegistry) -> tuple[str, ...]:
    """Return the tools the manifest declares that this run has no implementation wired for."""
    return registry.declared_but_absent()
