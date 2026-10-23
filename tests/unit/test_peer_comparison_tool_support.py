"""Shared helpers and fixtures for test_peer_comparison_tool and its parts (split in P57)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any, cast

from pydantic import BaseModel

from ara.errors import (
    AraError,
    EntityNotFoundError,
)
from ara.models.enums import Unit
from ara.models.evidence import ToolResult
from tests.fixtures.tools import FakeClock
from tests.unit.peer_support import NOW, fin, profile_data, result, segment_filing
from tests.unit.test_peer_candidates import FakeSec
from tools.fin_models import FinancialData, FinancialDataArgs
from tools.peer_comparison import PeerComparisonTool
from tools.peer_models import PeerComparisonArgs, PeerComparisonData
from tools.sec_client import EdgarClient
from tools.sec_models import SecFilingArgs

FY26 = (date(2026, 6, 30), "FY2026")
FY25 = (date(2025, 6, 30), "FY2025")
DEC25, DEC24 = (date(2025, 12, 31), "FY2025"), (date(2024, 12, 31), "FY2024")
SEP25, SEP24 = (date(2025, 9, 27), "FY2025"), (date(2024, 9, 28), "FY2024")


class Profile:
    def __init__(self, outcome: Any = None) -> None:
        self.outcome = outcome or profile_data()
        self.calls: list[str] = []

    async def run(self, args: BaseModel) -> ToolResult:
        self.calls.append(getattr(args, "ticker", "?"))
        if isinstance(self.outcome, AraError):
            raise self.outcome
        return result(self.outcome, "company_profile")


class Financial:
    """Serves ``financial_data_api`` from ``(ticker, statement, provider) -> data | error``."""

    def __init__(self, table: Mapping[tuple[str, str, str], Any]) -> None:
        self.table = table
        self.calls: list[FinancialDataArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, FinancialDataArgs)
        self.calls.append(args)
        outcome = self.table.get((args.ticker, args.statement_type, args.providers[0]))
        if outcome is None:
            raise EntityNotFoundError(f"{args.ticker} unknown", tool="financial_data_api")
        if isinstance(outcome, AraError):
            raise outcome
        return result(outcome)


class Filings:
    def __init__(self, notes: Mapping[str, Any]) -> None:
        self.notes = notes
        self.calls: list[SecFilingArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, SecFilingArgs)
        self.calls.append(args)
        outcome = self.notes[args.ticker]
        if isinstance(outcome, AraError):
            raise outcome
        return result(outcome, "sec_filing_search")


class Engine:
    async def compute(self, operation: str, inputs: Mapping[str, Decimal]) -> Decimal | None:
        if operation == "growth":
            return inputs["current"] / inputs["prior"] - 1
        return inputs["numerator"] / inputs["denominator"]


def statements() -> dict[tuple[str, str, str], Any]:
    """MSFT (June), GOOGL (December), AAPL (September): Revenue and OperatingMargin, two years."""

    def inc(t: str, periods: list[tuple[date, str]], vals: list[str]) -> FinancialData:
        return fin(t, "income", periods, {"Revenue": vals})

    def rat(t: str, periods: list[tuple[date, str]], vals: list[str]) -> FinancialData:
        return fin(
            t, "ratios", periods, {"OperatingMargin": vals}, units={"OperatingMargin": Unit.RATIO}
        )

    return {
        ("MSFT", "income", "fmp"): inc("MSFT", [FY26, FY25], ["331", "281"]),
        ("MSFT", "ratios", "fmp"): rat("MSFT", [FY26, FY25], ["0.46", "0.45"]),
        ("GOOGL", "income", "fmp"): inc("GOOGL", [DEC25, DEC24], ["402", "350"]),
        ("GOOGL", "ratios", "fmp"): rat("GOOGL", [DEC25, DEC24], ["0.32", "0.32"]),
        ("AAPL", "income", "fmp"): inc("AAPL", [SEP25, SEP24], ["416", "391"]),
        ("AAPL", "ratios", "fmp"): rat("AAPL", [SEP25, SEP24], ["0.32", "0.31"]),
    }


SEC_COMPANIES: dict[str, tuple[str, str | None]] = {
    "GOOGL": ("Alphabet Inc.", "7370"),
    "AAPL": ("Apple Inc.", "3571"),
    "ORCL": ("ORACLE CORP", "7372"),
    "CRM": ("Salesforce, Inc.", "7372"),
}


def tool(
    *,
    profile: Profile | None = None,
    financial: Financial | None = None,
    filings: Filings | None = None,
    fmp: Any = None,
    proposer: Any = None,
    calculator: Any = None,
) -> PeerComparisonTool:
    return PeerComparisonTool(
        profile or Profile(),
        financial or Financial(statements()),
        filings or Filings({}),
        cast(EdgarClient, FakeSec(SEC_COMPANIES)),
        fmp=fmp,
        proposer=proposer,
        calculator=calculator,
        clock=FakeClock(NOW),
    )


async def run(t: PeerComparisonTool, **args: Any) -> tuple[ToolResult, PeerComparisonData]:
    args.setdefault("ticker", "MSFT")
    out = await t.run(PeerComparisonArgs.model_validate(args))
    return out, PeerComparisonData.model_validate(out.data)


USER = {"peers": ["GOOGL", "AAPL"], "metrics": ["Revenue", "OperatingMargin"]}


# ============================================================================== segment mode
AMZN = """\
Information on reportable segments (in millions):
Year Ended December 31,
2023 | | 2024 | | 2025
North America
Net sales | $ | 352,828 | | | $ | 387,497 | | | $ | 426,305
Operating income | $ | 14,877 | | | $ | 24,967 | | | $ | 29,619
AWS
Net sales | $ | 90,757 | | | $ | 107,556 | | | $ | 128,725
Operating income | $ | 24,631 | | | $ | 39,834 | | | $ | 45,606
Consolidated
"""
MSFT = """\
(In millions)
Year Ended June 30, | | | 2026 | | | | 2025 | | | | 2024
Intelligent Cloud
Revenue | | $ | 137,791 | | | $ | 106,265 | | | $ | 87,464
Operating income | | $ | 56,972 | | | $ | 44,589 | | | $ | 37,813
"""
GOOGL = """\
The following table presents revenue and profit (in millions):
2023 | | 2024 | | 2025
Revenues:
Google Services | $ | 272,543 | | | $ | 304,930 | | | $ | 342,721
Google Cloud | 33,088 | | | 43,229 | | | 58,705
Total revenues | $ | 307,394
Operating income (loss):
Google Services | $ | 95,858 | | | $ | 121,263 | | | $ | 139,404
Google Cloud | 1,716 | | | 6,112 | | | 13,910
"""


def notes() -> dict[str, Any]:
    return {
        "AMZN": segment_filing("AMZN", AMZN),
        "MSFT": segment_filing("MSFT", MSFT, period=date(2026, 6, 30), fye="0630"),
        "GOOGL": segment_filing("GOOGL", GOOGL),
    }


SEGMENT = {"mode": "segment", "segment_group": "cloud_infrastructure", "ticker": ""}

__all__ = [
    "AMZN",
    "DEC24",
    "DEC25",
    "FY25",
    "FY26",
    "GOOGL",
    "MSFT",
    "SEC_COMPANIES",
    "SEGMENT",
    "SEP24",
    "SEP25",
    "USER",
    "Engine",
    "Filings",
    "Financial",
    "Profile",
    "notes",
    "run",
    "statements",
    "tool",
]
