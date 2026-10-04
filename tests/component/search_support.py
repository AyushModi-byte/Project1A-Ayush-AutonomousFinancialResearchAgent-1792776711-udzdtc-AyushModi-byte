"""Shared helpers for the ``web_search`` tests (P09).

Cassettes live in ``tests/fixtures/web_search/``; :func:`replay` answers httpx traffic from the ones
named, in order, and records every request the code under test sent. :func:`make_rig` builds the
production wiring over injected clients - the real budgets, limiter, quota store and cache, a fake
clock - so a test measures what production would spend.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only here.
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
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.tool_registry import ToolRegistry
from tools.web_search import WebSearchTool

__all__ = ["RECORDED_AT", "TOOL", "Rig", "make_rig", "replay", "search_settings"]

TOOL: Final[str] = "web_search"
#: The instant the cassettes were recorded; the fake clock starts here so dates are not "future".
RECORDED_AT: Final[datetime] = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


def search_settings(**overrides: Any) -> Settings:
    """Settings with a Tavily key and contact address, neither real."""
    values: dict[str, Any] = {
        "sec_contact_email": "ara1-tests@example.com",
        "tavily_api_key": SecretStr("test-tavily-key"),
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
    """Answer httpx traffic from the named ``web_search`` cassettes, in order of holding."""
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

    tool: WebSearchTool
    governor: BudgetGovernor
    limiter: ProviderRateLimiter
    sleeper: FakeSleeper
    clock: FakeClock
    cache: SqliteCache
    executor: ToolExecutor


@asynccontextmanager
async def make_rig(
    sleeper: FakeSleeper,
    *,
    settings: Settings | None = None,
    enable_gdelt: bool = False,
) -> AsyncIterator[Rig]:
    """Build the production wiring over injected clients.

    GDELT ships ``enabled: false``; a test may enable it on a *copy* to exercise the path.
    """
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = _budgets()
    if enable_gdelt:
        providers = dict(budgets.providers)
        providers["gdelt"] = providers["gdelt"].model_copy(update={"enabled": True})
        budgets = budgets.model_copy(update={"providers": providers})
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    with SqliteCache(":memory:", ttl_config=_ttl(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            tool = WebSearchTool.create(
                settings or search_settings(),
                limiter=limiter,
                governor=governor,
                clock=clock,
                http=http,
            )
            registry = ToolRegistry(manifest=load_manifest())
            registry.register(tool)
            executor = ToolExecutor(
                registry,
                cache=cache,
                governor=governor,
                limiter=limiter,
                clock=clock,
            )
            try:
                yield Rig(tool, governor, limiter, sleeper, clock, cache, executor)
            finally:
                store.close()
