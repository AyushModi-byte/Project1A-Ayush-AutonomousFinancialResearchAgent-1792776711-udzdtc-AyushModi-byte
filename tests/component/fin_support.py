"""Shared helpers for the ``financial_data_api`` tests (P08).

Cassettes live in two directories - T04's own (``financial_data_api``) and T01's
(``sec_filing_search``, which holds SEC's ticker file and Palantir's ``companyfacts``) - so a name
may be written ``"tool/name"`` to reach across; a bare name means T04's. :func:`replay` composes
them exactly as the T01 helper does, and records every request the code under test sent.

Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only here.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from functools import cache
from typing import Any, Final

import httpx
import respx
from pydantic import SecretStr

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.config import BudgetsConfig, Settings, TtlConfig, load_budgets_config, load_ttl_config
from ara.models.evidence import ToolResult
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.cassettes import Cassette, CassetteMissError, CassetteMode
from tests.component.sec_support import Replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_models import FinancialData, FinancialDataArgs
from tools.financial_api import FinancialDataApiTool
from tools.sec_client import EdgarClient

__all__ = [
    "REGISTRY",
    "Rig",
    "fin_settings",
    "make_rig",
    "replay",
    "run",
    "typed",
]

TOOL: Final[str] = "financial_data_api"
#: SEC's ticker file, recorded once by P07 and shared.
REGISTRY: Final[str] = "sec_filing_search/registry"


def fin_settings(**overrides: Any) -> Settings:
    """Settings with every credential a test needs, none of them real."""
    values: dict[str, Any] = {
        "sec_contact_email": "ara1-tests@example.com",
        "fmp_api_key": SecretStr("test-fmp-key"),
        "alphavantage_api_key": SecretStr("test-av-key"),
    }
    values.update(overrides)
    return Settings(**values)


@cache
def _budgets() -> BudgetsConfig:
    """The shipped budgets, parsed once: the models are frozen, so sharing them is safe."""
    return load_budgets_config()


@cache
def _ttl() -> TtlConfig:
    return load_ttl_config()


@contextmanager
def replay(*names: str, clock: FakeClock | None = None) -> Iterator[Replay]:
    """Answer httpx traffic from the named cassettes; ``"tool/name"`` reaches another tool's."""
    cassettes: list[Cassette] = []
    for name in names:
        tool, _, rest = name.rpartition("/")
        cassettes.append(Cassette(tool or TOOL, rest, mode=CassetteMode.REPLAY))
    state = Replay(cassettes=cassettes)

    def answer(request: httpx.Request) -> httpx.Response:
        state.requests.append(request)
        if clock is not None:
            state.stamps.append(clock.monotonic())
        misses: list[str] = []
        for cassette in state.cassettes:
            try:
                return cassette.match(request)
            except CassetteMissError as exc:
                misses.append(str(exc).split(". It holds")[0])
        raise CassetteMissError(
            f"no cassette in {list(names)} holds {request.method} {request.url}"
        )

    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=answer)
        yield state


@dataclass
class Rig:
    """A tool and the collaborators a test may want to inspect."""

    tool: FinancialDataApiTool
    governor: BudgetGovernor
    limiter: ProviderRateLimiter
    sleeper: FakeSleeper
    clock: FakeClock
    cache: SqliteCache


@asynccontextmanager
async def make_rig(
    clock: FakeClock,
    sleeper: FakeSleeper,
    *,
    settings: Settings | None = None,
    enable_alphavantage: bool = True,
) -> AsyncIterator[Rig]:
    """Build the production wiring over injected clients: real budgets, real limiter, real cache.

    Alpha Vantage ships ``enabled: false`` in ``config/budgets.yaml`` (no key is configured for the
    project); tests enable it on a *copy* so the adapter can be exercised without editing the file.
    """
    budgets = _budgets()
    if enable_alphavantage:
        providers = dict(budgets.providers)
        providers["alphavantage"] = providers["alphavantage"].model_copy(update={"enabled": True})
        budgets = budgets.model_copy(update={"providers": providers})
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    resolved = settings or fin_settings()
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    with SqliteCache(":memory:", ttl_config=_ttl(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            edgar = EdgarClient(resolved, http=http, limiter=limiter, cache=cache, clock=clock)
            tool = FinancialDataApiTool.create(
                resolved,
                limiter=limiter,
                governor=governor,
                cache=cache,
                clock=clock,
                http=http,
                edgar=edgar,
            )
            try:
                yield Rig(tool, governor, limiter, sleeper, clock, cache)
            finally:
                store.close()


async def run(tool: FinancialDataApiTool, **args: Any) -> ToolResult:
    """Validate ``args`` as the registry would, then run the tool."""
    return await tool.run(FinancialDataArgs.model_validate(args))


def typed(result: ToolResult) -> FinancialData:
    """Re-validate a result's payload: proof it survives the pipeline's own validation."""
    return FinancialData.model_validate(result.data)
