"""Shared helpers and fixtures for test_tool_executor and its parts (split in P57)."""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Callable, Iterator

import pytest

from ara.budget import BudgetGovernor, TaskBudget
from ara.cache import SqliteCache
from ara.config import BudgetsConfig, ProviderBudget, TtlConfig
from ara.ids import IdFactory
from ara.models.enums import (
    BreakerState,
)
from ara.quota import MEMORY_DB, QuotaStore
from ara.ratelimit import ProviderRateLimiter
from ara.resilience import CircuitBreaker, RetryPolicy
from ara.tracing import Tracer
from tests.fixtures.tools import (
    EchoTool,
    FakeClock,
    FakeSleeper,
)
from tools.base import BaseTool, RunMode
from tools.executor import ToolExecutor
from tools.fault_gate import FaultGate
from tools.manifest import ManifestEntry, ToolManifest
from tools.tool_registry import ToolRegistry

ARGS = {"message": "hi", "repeat": 1}


def budgets_config() -> BudgetsConfig:
    """Provider limits used throughout this module."""
    return BudgetsConfig(
        verified_on="2026-10-01",
        providers={
            "fmp": ProviderBudget(requests_per_day=250, evidence="API_VIABILITY §3"),
            "tavily": ProviderBudget(
                credits_per_month=1000, requests_per_minute=60, evidence="API_VIABILITY §5"
            ),
            "sec": ProviderBudget(requests_per_second=5.0, evidence="SEC access policy"),
        },
        logical_call_caps={"company_profile": 4},
        urgency_sla_seconds={"standard": 14400, "urgent": 3600},
        max_attempts_per_call=3,
    )


def ttl_config() -> TtlConfig:
    """Cache lifetimes: one cached class, one never-cached class."""
    return TtlConfig(
        ttl_seconds={"web_search": 3600, "calculation": None, "company_profile": 604_800},
        default_ttl_seconds=86_400,
    )


def sequential_ids() -> IdFactory:
    """An :class:`IdFactory` producing deterministic span ids, so a trace is comparable."""
    counter = iter(range(1, 10_000))
    return IdFactory(uuid_factory=lambda: uuid.UUID(int=next(counter)))


class OpenBreaker:
    """A breaker that refuses everything, standing in for the P35 implementation."""

    def __init__(self) -> None:
        self.failures = 0
        self.successes = 0

    def allows(self, tool: str) -> bool:
        """Refuse every call."""
        del tool
        return False

    def state(self, tool: str) -> BreakerState:
        """Report the breaker as open."""
        del tool
        return BreakerState.OPEN

    def record_success(self, tool: str) -> None:
        """Count a success."""
        del tool
        self.successes += 1

    def record_failure(self, tool: str) -> None:
        """Count a failure."""
        del tool
        self.failures += 1


class Harness:
    """Everything one executor needs, assembled so a test states only what it varies."""

    def __init__(
        self,
        *tools: BaseTool,
        entries: dict[str, ManifestEntry] | None = None,
        with_cache: bool = True,
        with_governor: bool = True,
        with_limiter: bool = False,
        with_tracer: bool = False,
        task: bool = False,
        breaker: CircuitBreaker | None = None,
        retry: RetryPolicy
        | Callable[[FakeClock, FakeSleeper, Tracer | None], RetryPolicy]
        | None = None,
        stale_if_error: bool | None = None,
        run_mode: RunMode = RunMode.ALL_ENABLED,
        faults: FaultGate | None = None,
    ) -> None:
        self.clock = FakeClock()
        self.sleeper = FakeSleeper(self.clock)
        self.manifest = ToolManifest(tools=entries or {})
        self.registry = ToolRegistry(manifest=self.manifest, run_mode=run_mode)
        for tool in tools:
            self.registry.register(tool)
        self.cache = (
            SqliteCache(MEMORY_DB, ttl_config=ttl_config(), clock=self.clock)
            if with_cache
            else None
        )
        self.store = QuotaStore(MEMORY_DB, clock=self.clock)
        self.governor = (
            BudgetGovernor(budgets=budgets_config(), store=self.store, clock=self.clock)
            if with_governor
            else None
        )
        self.limiter = (
            ProviderRateLimiter(budgets_config(), clock=self.clock, sleeper=self.sleeper)
            if with_limiter
            else None
        )
        self.tracer = (
            Tracer(trace_id="tr_test", clock=self.clock, ids=sequential_ids())
            if with_tracer
            else None
        )
        self.task = (
            TaskBudget.for_report(
                "company_profile",
                "urgent",
                config=budgets_config(),
                clock=self.clock,
                started_at=self.clock.now(),
            )
            if task
            else None
        )
        policy = (
            retry
            if retry is None or isinstance(retry, RetryPolicy)
            else retry(self.clock, self.sleeper, self.tracer)
        )
        self.executor = ToolExecutor(
            self.registry,
            cache=self.cache,
            governor=self.governor,
            limiter=self.limiter,
            tracer=self.tracer,
            task_budget=self.task,
            breaker=breaker,
            retry=policy,
            clock=self.clock,
            stale_if_error=stale_if_error,
            faults=faults,
        )

    def close(self) -> None:
        """Release both databases."""
        with contextlib.suppress(sqlite3.Error, Exception):
            if self.cache is not None:
                self.cache.close()
            self.store.close()


@pytest.fixture
def harness() -> Iterator[Harness]:
    """A plain harness over a local echo tool."""
    instance = Harness(EchoTool())
    yield instance
    instance.close()


__all__ = [
    "ARGS",
    "Harness",
    "OpenBreaker",
    "budgets_config",
    "harness",
    "sequential_ids",
    "ttl_config",
]
