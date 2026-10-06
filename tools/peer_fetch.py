"""Fetching the matrix's figures from ``financial_data_api`` (T09).

One call per company and statement.

FMP is asked first and SEC XBRL second (Blueprint T04 chain): if FMP fails for a company
(quota, plan, unknown symbol) the same statement is requested from SEC, and the cell's
``provider`` says which served it. A company both fail for is an error *value* (so its cells say
why), never an exception that loses the other companies.
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from pydantic import BaseModel

from ara.errors import AraError
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from tools.fin_models import FinancialData, FinancialDataArgs, StatementType
from tools.peer_matrix import MetricPlan

__all__ = ["fetch_matrix"]

CONCURRENCY = 3
PROVIDER_ORDER = ("fmp", "sec_xbrl")


class _Runner(Protocol):
    async def run(self, args: BaseModel) -> ToolResult:
        """Run ``financial_data_api``."""
        ...


async def fetch_matrix(
    financial: _Runner, tickers: list[str], plan: MetricPlan, period: str, years: int
) -> tuple[dict[str, dict[StatementType, FinancialData | AraError]], list[Provenance]]:
    """Fetch every (company, statement) the plan needs, a few at a time."""
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(
        ticker: str, statement: StatementType
    ) -> tuple[FinancialData | AraError, tuple[Provenance, ...]]:
        async with gate:
            first: AraError | None = None
            for provider in PROVIDER_ORDER:
                try:
                    result = await financial.run(
                        FinancialDataArgs.model_validate(
                            {
                                "ticker": ticker,
                                "statement_type": statement,
                                "period": period,
                                "years": years,
                                "providers": [provider],
                                "metrics": list(plan.by_statement[statement]),
                            }
                        )
                    )
                    return FinancialData.model_validate(result.data), result.provenance
                except AraError as exc:
                    first = first or exc
            return first or AraError("no provider answered"), ()

    jobs = [(t, s) for t in tickers for s in plan.by_statement]
    outcomes = await asyncio.gather(*(one(t, s) for t, s in jobs))
    fetched: dict[str, dict[StatementType, FinancialData | AraError]] = {t: {} for t in tickers}
    provenance: list[Provenance] = []
    for (ticker, statement), (outcome, prov) in zip(jobs, outcomes, strict=True):
        fetched[ticker][statement] = outcome
        provenance.extend(prov)
    return fetched, provenance
