"""Shared helpers for the ``earnings_transcript`` tests (P10).

Cassettes live in ``tests/fixtures/earnings_transcript/`` (SEC documents and FMP's real 402; never
a transcript - see ``scripts/record_transcript_cassettes.py``). :func:`replay` answers httpx
traffic from the ones named, in order; :func:`make_rig` builds the production wiring over injected
clients - real budgets, limiter, quota store and cache, a fake clock - so a test measures what
production would spend. Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and
doubles only here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from typing import Any, Final

import httpx
import respx
from pydantic import SecretStr

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.config import BudgetsConfig, Settings, TtlConfig, load_budgets_config, load_ttl_config
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.cassettes import Cassette, CassetteMissError, CassetteMode
from tests.component.sec_support import Replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.earnings_transcript import EarningsTranscriptTool
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.sec_client import EdgarClient
from tools.tool_registry import ToolRegistry

__all__ = ["RECORDED_AT", "TOOL", "Rig", "make_rig", "replay", "transcript_settings"]

TOOL: Final[str] = "earnings_transcript"
#: The instant the cassettes were recorded; the fake clock starts here.
RECORDED_AT: Final[datetime] = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


def transcript_settings(**overrides: Any) -> Settings:
    """Settings with the credentials a test needs, none of them real."""
    values: dict[str, Any] = {
        "sec_contact_email": "ara1-tests@example.com",
        "fmp_api_key": SecretStr("test-fmp-key"),
    }
    values.update(overrides)
    return Settings(**values)


@cache
def _budgets() -> BudgetsConfig:
    return load_budgets_config()


@cache
def _ttl() -> TtlConfig:
    return load_ttl_config()


@contextmanager
def replay(*names: str) -> Iterator[Replay]:
    """Answer httpx traffic from the named cassettes, in order of holding."""
    state = Replay(cassettes=[Cassette(TOOL, name, mode=CassetteMode.REPLAY) for name in names])

    def answer(request: httpx.Request) -> httpx.Response:
        state.requests.append(request)
        for cassette in state.cassettes:
            try:
                return cassette.match(request)
            except CassetteMissError:
                continue
        raise CassetteMissError(
            f"no cassette in {list(names)} holds {request.method} {request.url}"
        )

    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=answer)
        yield state


@dataclass
class Rig:
    """A tool and the collaborators a test may want to inspect."""

    tool: EarningsTranscriptTool
    governor: BudgetGovernor
    limiter: ProviderRateLimiter
    sleeper: FakeSleeper
    clock: FakeClock
    cache: SqliteCache
    executor: ToolExecutor


@asynccontextmanager
async def make_rig(
    sleeper: FakeSleeper, *, settings: Settings | None = None, with_cache: bool = True
) -> AsyncIterator[Rig]:
    """Build the production wiring over injected clients."""
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = _budgets()
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    resolved = settings or transcript_settings()
    with SqliteCache(":memory:", ttl_config=_ttl(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            edgar = EdgarClient(
                resolved,
                http=http,
                limiter=limiter,
                cache=cache if with_cache else None,
                clock=clock,
            )
            tool = EarningsTranscriptTool.create(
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
                yield Rig(tool, governor, limiter, sleeper, clock, cache, executor)
            finally:
                store.close()
