"""Shared helpers for the ``peer_comparison`` component tests (P13).

The recordings are spread over four cassette directories because P13 reuses what earlier prompts
recorded - SEC's ticker registry and filings (P07), FMP statements (P08), FMP profile and XBRL
share counts (P12) - and adds only what they lacked (``tests/fixtures/peer_comparison``).
:func:`replay` (shared with the ``company_profile`` tests) takes ``"<tool>/<name>"`` strings.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Final

import httpx

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.config import Settings
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.component.profile_support import RECORDED_AT, _budgets, _ttl, profile_settings, replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.peer_comparison import PeerComparisonTool
from tools.sec_client import EdgarClient
from tools.tool_registry import ToolRegistry

__all__ = ["MATRIX", "RECORDED_AT", "SEGMENT", "SELECTION", "Rig", "make_rig", "replay"]

SEC: Final[str] = "sec_filing_search"
PROFILE: Final[str] = "company_profile"
PEER: Final[str] = "peer_comparison"

#: Microsoft against Alphabet and Apple: T08 for the subject, then the statements.
MATRIX: Final[tuple[str, ...]] = (
    f"{PEER}/matrix_MSFT",
    f"{SEC}/MSFT",
    f"{SEC}/AAPL",
    f"{SEC}/registry",
    f"{PROFILE}/fmp_MSFT",
    f"{PROFILE}/concept_MSFT",
)
SELECTION: Final[tuple[str, ...]] = (
    f"{PEER}/selection_MSFT",
    f"{SEC}/registry",
    f"{SEC}/AAPL",
    f"{SEC}/NVDA",
)
SEGMENT: Final[tuple[str, ...]] = (f"{PEER}/segment_cloud", f"{SEC}/MSFT", f"{SEC}/registry")


@dataclass
class Rig:
    """A tool and the collaborators a test may want to inspect."""

    tool: PeerComparisonTool
    governor: BudgetGovernor
    clock: FakeClock
    cache: SqliteCache
    executor: ToolExecutor


@asynccontextmanager
async def make_rig(sleeper: FakeSleeper, *, settings: Settings | None = None) -> AsyncIterator[Rig]:
    """The production wiring over injected clients: real budgets, limiter, quota, cache."""
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = _budgets()
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    resolved = settings or profile_settings()
    with SqliteCache(":memory:", ttl_config=_ttl(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            edgar = EdgarClient(resolved, http=http, limiter=limiter, cache=cache, clock=clock)
            tool = PeerComparisonTool.create(
                resolved,
                limiter=limiter,
                governor=governor,
                cache=cache,
                clock=clock,
                http=http,
                edgar=edgar,
            )
            registry = ToolRegistry(manifest=load_manifest())
            registry.register(tool)
            executor = ToolExecutor(
                registry, cache=cache, governor=governor, limiter=limiter, clock=clock
            )
            try:
                yield Rig(tool, governor, clock, cache, executor)
            finally:
                store.close()
