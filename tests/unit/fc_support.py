"""Builders and fakes for the ``fact_checker`` tests (P16). Fixtures live under ``tests/`` only.

The figures are Microsoft's reported annual revenue for FY2024 and FY2025 (fiscal year ending 30
June), used as realistic magnitudes; they are test data, not values the product relies on.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel

from ara.errors import ToolUnavailableError
from ara.models.enums import DocType, EvidenceKind, FiscalConvention, Scale, ToolStatus, Unit
from ara.models.evidence import Evidence, ToolResult
from ara.models.primitives import Period, Provenance, Quantity
from tools.fc_parse import WireClaim
from tools.fin_models import (
    CompanyRef,
    DataPoint,
    FinancialData,
    FinancialDataArgs,
    PeriodKind,
    ProviderName,
    ProviderReport,
)
from tools.search_models import SearchResult, WebSearchArgs, WebSearchData

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
FY24_END = date(2024, 6, 30)
FY25_END = date(2025, 6, 30)
REV24 = Decimal(245_122_000_000)
REV25 = Decimal(281_724_000_000)

_PROVIDERS: dict[str, tuple[str, int, bool]] = {
    "sec_xbrl": ("SEC EDGAR XBRL", 1, True),
    "fmp": ("Financial Modeling Prep", 2, True),
    "yahoo": ("Yahoo Finance", 2, False),
    "alphavantage": ("Alpha Vantage", 2, True),
}


class FakeClock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def point(
    provider: str,
    label: str,
    end: date,
    value: Decimal,
    *,
    metric: str = "Revenue",
    unit: Unit = Unit.CURRENCY,
    currency: str | None = "USD",
) -> DataPoint:
    return DataPoint(
        metric=metric,
        quantity=Quantity(
            value=value, unit=unit, currency=currency if unit is not Unit.RATIO else None
        ),
        period_end=end,
        fiscal_label=label,
        provider=provider,  # type: ignore[arg-type]
        source_field="revenue",
        accession="0000950170-25-100235" if provider == "sec_xbrl" else None,
    )


def standard_points(
    provider: str, *, fy24: Decimal = REV24, fy25: Decimal = REV25
) -> list[DataPoint]:
    return [
        point(provider, "FY2024", FY24_END, fy24),
        point(provider, "FY2025", FY25_END, fy25),
    ]


def report(provider: str, *, status: str = "ok", error: str | None = None) -> ProviderReport:
    label, tier, official = _PROVIDERS[provider]
    return ProviderReport(
        provider=provider,  # type: ignore[arg-type]
        label=label,
        tier=tier,
        official=official,
        status=status,  # type: ignore[arg-type]
        periods_requested=3,
        periods_returned=0 if status == "error" else 2,
        url=f"https://{provider}.example/api",
        error=error,
        error_class="ToolUnavailableError" if error else None,
    )


class FakeFinancial:
    """A stand-in for ``financial_data_api`` that records the arguments it was given."""

    def __init__(
        self, points: Sequence[DataPoint], *, down: Sequence[str] = (), fail: bool = False
    ) -> None:
        self.points = list(points)
        self.down = set(down)
        self.fail = fail
        self.calls: list[FinancialDataArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, FinancialDataArgs)
        self.calls.append(args)
        if self.fail:
            raise ToolUnavailableError("every provider is down", tool="financial_data_api")
        providers: list[ProviderName] = list(args.providers)
        period: PeriodKind = args.period
        data = FinancialData(
            company=CompanyRef(ticker=args.ticker, name="Microsoft Corp"),
            statement_type=args.statement_type,
            period_kind=period,
            years_requested=args.years,
            retrieved_at=NOW,
            providers=tuple(
                report(p, status="error", error="provider down") if p in self.down else report(p)
                for p in providers
            ),
            datapoints=tuple(
                d for d in self.points if d.provider in providers and d.provider not in self.down
            ),
        )
        return ToolResult(
            tool="financial_data_api", status=ToolStatus.OK, data=data.model_dump(mode="json")
        )


def wire(**overrides: Any) -> WireClaim:
    base: dict[str, Any] = {
        "kind": "numeric",
        "ticker": "MSFT",
        "company": "Microsoft",
        "metric": "Revenue",
        "fiscal_year": 2025,
        "value": Decimal("281.7"),
        "scale": Scale.BILLIONS,
        "unit": "currency",
        "currency": "USD",
    }
    base.update(overrides)
    return WireClaim.model_validate(base)


class FakeParser:
    """Returns a fixed reading for any claim: the model is not what these tests exercise."""

    def __init__(self, reading: WireClaim) -> None:
        self.reading = reading
        self.seen_metrics: tuple[str, ...] = ()

    async def parse(self, claim: str, metrics: tuple[str, ...]) -> WireClaim:
        self.seen_metrics = metrics
        return self.reading


def store_record(
    evidence_id: str,
    value: Decimal,
    *,
    url: str
    | None = "https://www.sec.gov/Archives/edgar/data/789019/000095017025100235/msft-10k.htm",
    accession: str | None = None,
    entity: str = "MSFT",
    metric: str = "Revenue",
    label: str = "FY2025",
    end: date = FY25_END,
    tier: int = 1,
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.NUMERIC,
        entity_id=entity,
        metric=metric,
        quantity=Quantity(value=value, unit=Unit.CURRENCY, currency="USD"),
        period=Period(
            start=date(end.year - 1, 7, 1),
            end=end,
            fiscal_label=label,
            convention=FiscalConvention.FISCAL_JUL_JUN,
        ),
        source=Provenance(
            tool="sec_filing_search",
            doc_type=DocType.FILING_10K,
            tier=tier,
            url=url,
            accession=accession,
            retrieved_at=NOW,
        ),
        extraction_confidence=0.95,
    )


def text_record(evidence_id: str, text: str, url: str, *, tier: int = 4) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.TEXTUAL,
        entity_id="MSFT",
        text=text,
        as_of=NOW,
        source=Provenance(
            tool="web_search", doc_type=DocType.NEWS_ARTICLE, tier=tier, url=url, retrieved_at=NOW
        ),
        extraction_confidence=0.9,
    )


class FakeStore:
    def __init__(self, numeric: Sequence[Evidence] = (), passages: Sequence[Evidence] = ()) -> None:
        self._numeric = list(numeric)
        self._passages = list(passages)

    async def numeric(self, *, ticker: str, metric: str) -> Sequence[Evidence]:
        return self._numeric

    async def passages(self, *, ticker: str | None, query: str) -> Sequence[Evidence]:
        return self._passages


def hit(rank: int, url: str, title: str, snippet: str, *, tier: int = 4) -> SearchResult:
    return SearchResult(
        rank=rank,
        title=title,
        url=url,
        canonical_url=url,
        publisher=url.split("/")[2].removeprefix("www."),
        tier=tier,
        tier_basis="mapped",
        snippet=snippet,
        retrieved_at=NOW,
        provider="tavily",
    )


class FakeSearch:
    def __init__(self, results: Sequence[SearchResult]) -> None:
        self.results = list(results)
        self.queries: list[str] = []

    async def run(self, args: BaseModel) -> ToolResult:
        assert isinstance(args, WebSearchArgs)
        self.queries.append(args.query)
        data = WebSearchData(
            query=args.query,
            effective_query=args.query,
            broadened=False,
            retrieved_at=NOW,
            results=tuple(self.results),
            attempts=(),
        )
        return ToolResult(
            tool="web_search", status=ToolStatus.OK, data=data.model_dump(mode="json")
        )
