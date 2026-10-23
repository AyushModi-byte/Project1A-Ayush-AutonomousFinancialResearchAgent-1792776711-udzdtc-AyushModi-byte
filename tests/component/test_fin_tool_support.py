"""Shared helpers and fixtures for test_fin_tool and its parts (split in P57)."""

from __future__ import annotations

from datetime import date

from tests.component.fin_support import REGISTRY, make_rig, replay, run, typed
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.fin_models import DataPoint, FinancialData

ALL_THREE = ["fmp", "sec_xbrl", "yahoo"]
MSFT_INCOME = ["fmp__MSFT__income__A", "yahoo__MSFT__income__A", "sec_xbrl__MSFT"]


async def fetch(
    cassettes: list[str],
    clock: FakeClock,
    sleeper: FakeSleeper,
    **args: object,
) -> tuple[FinancialData, object]:
    """Run the tool over ``cassettes``; return its typed data and the raw ToolResult."""
    with replay(*cassettes):
        async with make_rig(clock, sleeper) as rig:
            result = await run(rig.tool, **args)
    return typed(result), result


def points(data: FinancialData, metric: str, provider: str) -> dict[date, DataPoint]:
    return {
        p.period_end: p for p in data.datapoints if p.metric == metric and p.provider == provider
    }


# =========================================================================== parity, per company
KNOWN_DIVERGENCES: dict[str, set[str]] = {
    # metrics whose cross-provider differences are real and understood (see docs/tools)
    "MSFT": {"DepreciationAndAmortization", "EBITDA"},
    "AAPL": {"EBITDA"},
    "NVDA": {"EPSBasic", "EPSDiluted", "OperatingExpenses", "OperatingIncome"},
    "PLTR": {"EBITDA", "EPSBasic", "EPSDiluted"},
}
PARITY_CASES = {
    "MSFT": (MSFT_INCOME, ALL_THREE),
    "AAPL": (["fmp__AAPL__income__A", "yahoo__AAPL__income__A"], ["fmp", "yahoo"]),
    "NVDA": (["fmp__NVDA__income__A", "yahoo__NVDA__income__A"], ["fmp", "yahoo"]),
    "PLTR": (
        [
            "fmp__PLTR__income__A",
            "yahoo__PLTR__income__A",
            "sec_filing_search/PLTR_facts",
            REGISTRY,
        ],
        ALL_THREE,
    ),
}

__all__ = ["ALL_THREE", "KNOWN_DIVERGENCES", "MSFT_INCOME", "PARITY_CASES", "fetch", "points"]
