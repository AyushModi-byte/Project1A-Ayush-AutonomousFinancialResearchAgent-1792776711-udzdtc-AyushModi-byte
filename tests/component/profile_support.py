"""Shared helpers for the ``company_profile`` tests (P12).

The recorded traffic is spread over two cassette directories, because P12 reuses what P07 already
recorded: the SEC ticker registry, each company's submissions file and its 10-K / DEF 14A
(``tests/fixtures/sec_filing_search``), and adds the FMP and XBRL-concept responses recorded in
``tests/fixtures/company_profile`` on 2026-10-06. :func:`replay` takes ``"<tool>/<name>"`` strings.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from typing import Final

import httpx
import respx
from pydantic import SecretStr

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.config import BudgetsConfig, Settings, TtlConfig, load_budgets_config, load_ttl_config
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.cassettes import Cassette, CassetteMissError, CassetteMode
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.company_profile import CompanyProfileTool
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.sec_client import EdgarClient
from tools.tool_registry import ToolRegistry

__all__ = [
    "CASSETTES",
    "RECORDED_AT",
    "Replay",
    "Rig",
    "make_rig",
    "profile_settings",
    "replay",
]

#: The fake clock's start: the day after the FMP and XBRL responses were recorded.
RECORDED_AT: Final[datetime] = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)
SEC: Final[str] = "sec_filing_search"
PROFILE: Final[str] = "company_profile"

#: Cassettes that answer one ticker's whole call, in the order they are consulted.
CASSETTES: Final[dict[str, tuple[str, ...]]] = {
    "MSFT": (f"{SEC}/MSFT", f"{PROFILE}/fmp_MSFT", f"{PROFILE}/concept_MSFT"),
    "AAPL": (
        f"{SEC}/registry",
        f"{SEC}/AAPL",
        f"{SEC}/AAPL_def14a",
        f"{PROFILE}/fmp_AAPL",
        f"{PROFILE}/concept_AAPL",
    ),
    "NVDA": (
        f"{SEC}/registry",
        f"{SEC}/NVDA",
        f"{PROFILE}/fmp_NVDA",
        f"{PROFILE}/concept_NVDA",
    ),
    "ACCV": (
        f"{SEC}/registry",
        f"{PROFILE}/ACCV_sec",
        f"{PROFILE}/fmp_ACCV",
        f"{PROFILE}/concept_ACCV",
    ),
    "PRIVATE": (f"{SEC}/registry",),
}


def profile_settings(**overrides: object) -> Settings:
    """Settings with an FMP key and contact address, neither real."""
    values: dict[str, object] = {
        "sec_contact_email": "ara1-tests@example.com",
        "fmp_api_key": SecretStr("test-fmp-key"),
        "sentiment_backend": "vader",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@dataclass
class Replay:
    """The cassettes in play and every request answered from them."""

    cassettes: list[Cassette]
    requests: list[httpx.Request] = field(default_factory=list)

    def urls(self) -> list[str]:
        """URLs requested, in order."""
        return [str(r.url) for r in self.requests]

    def hosts(self) -> list[str]:
        """Request hosts, in order."""
        return [r.url.host for r in self.requests]


@contextmanager
def replay(*names: str) -> Iterator[Replay]:
    """Answer httpx traffic from ``"<tool>/<name>"`` cassettes, in order of holding."""
    state = Replay(
        cassettes=[Cassette(*name.split("/", 1), mode=CassetteMode.REPLAY) for name in names]
    )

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


@cache
def _budgets() -> BudgetsConfig:
    return load_budgets_config()


@cache
def _ttl() -> TtlConfig:
    return load_ttl_config()


@dataclass
class Rig:
    """A tool and the collaborators a test may want to inspect."""

    tool: CompanyProfileTool
    governor: BudgetGovernor
    clock: FakeClock
    cache: SqliteCache
    executor: ToolExecutor


@asynccontextmanager
async def make_rig(
    sleeper: FakeSleeper, *, settings: Settings | None = None, budgets: BudgetsConfig | None = None
) -> AsyncIterator[Rig]:
    """Build the production wiring over injected clients: real budgets, limiter, quota and cache."""
    clock = sleeper.clock
    clock._now = RECORDED_AT
    use_budgets = budgets or _budgets()
    limiter = ProviderRateLimiter(use_budgets, clock=clock, sleeper=sleeper)
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=use_budgets, store=store, clock=clock)
    resolved = settings or profile_settings()
    with SqliteCache(":memory:", ttl_config=_ttl(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            edgar = EdgarClient(resolved, http=http, limiter=limiter, cache=cache, clock=clock)
            tool = CompanyProfileTool.create(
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
