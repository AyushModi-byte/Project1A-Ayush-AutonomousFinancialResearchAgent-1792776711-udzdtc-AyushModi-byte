"""Builders for ``peer_comparison`` unit tests (P13): real result types from literals.

Per the P10 lesson, doubles return the *real* models - ``FinancialData``, ``SecFilingData``,
``CompanyProfileData`` - so what is tested is this tool's reading of them, not of a stand-in.
Lives under ``tests/`` because CLAUDE.md section 0.2 permits fixtures and doubles only there.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from ara.models.enums import FiscalConvention, ToolStatus, Unit
from ara.models.evidence import ToolResult
from ara.models.primitives import Period, Quantity
from tools.fin_models import (
    DataPoint,
    FinancialData,
    PeriodRecord,
    ProviderReport,
    StatementType,
)

NOW = datetime(2026, 10, 6, 12, 0, tzinfo=UTC)


def period(end: date, label: str) -> PeriodRecord:
    return PeriodRecord(
        period=Period(
            start=end - timedelta(days=89 if "Q" in label else 364),
            end=end,
            fiscal_label=label,
            convention=FiscalConvention.CALENDAR_JAN_DEC,
        )
    )


def point(
    metric: str,
    value: str,
    end: date,
    label: str,
    *,
    provider: str = "fmp",
    unit: Unit = Unit.CURRENCY,
) -> DataPoint:
    return DataPoint(
        metric=metric,
        quantity=Quantity(
            value=Decimal(value), unit=unit, currency="USD" if unit is Unit.CURRENCY else None
        ),
        period_end=end,
        fiscal_label=label,
        provider=provider,  # type: ignore[arg-type]
        source_field=f"{provider}.{metric}",
    )


def report(provider: str = "fmp", tier: int = 2) -> ProviderReport:
    return ProviderReport(
        provider=provider,  # type: ignore[arg-type]
        label=provider,
        tier=tier,
        official=True,
        status="ok",
        periods_requested=2,
        periods_returned=2,
        url=f"https://{provider}.example/data",
        retrieved_at=NOW,
    )


def fin(
    ticker: str,
    statement: StatementType,
    periods: list[tuple[date, str]],
    values: dict[str, list[str]],
    *,
    provider: str = "fmp",
    units: dict[str, Unit] | None = None,
) -> FinancialData:
    """``values[metric]`` is one value per period, in the order of ``periods``."""
    points = [
        point(m, v, end, label, provider=provider, unit=(units or {}).get(m, Unit.CURRENCY))
        for m, vs in values.items()
        for (end, label), v in zip(periods, vs, strict=True)
        if v != ""
    ]
    return FinancialData(
        company={"ticker": ticker},  # type: ignore[arg-type]
        statement_type=statement,
        period_kind="annual",
        years_requested=2,
        retrieved_at=NOW,
        providers=(report(provider, 1 if provider == "sec_xbrl" else 2),),
        periods=tuple(period(e, lab) for e, lab in periods),
        datapoints=tuple(points),
    )


def result(data: Any, tool: str = "financial_data_api") -> ToolResult:
    return ToolResult(tool=tool, status=ToolStatus.OK, data=data.model_dump(mode="json"))


# ================================================================= profile and filing results
from tools.profile_models import (  # noqa: E402
    CompanyProfileData,
    FiscalYearEnd,
    ListingStatus,
    MarketCapInfo,
    Origin,
    SicInfo,
    Sourced,
)
from tools.sec_models import (  # noqa: E402
    CompanyInfo,
    FilingInfo,
    SecFilingData,
    SectionPayload,
    TextChunk,
)


def origin(source: str = "sec_submissions") -> Origin:
    return Origin(source=source, as_of=NOW.date(), url="https://x.example", retrieved_at=NOW)  # type: ignore[arg-type]


def profile_data(
    ticker: str = "MSFT",
    sic: str | None = "7372",
    cap: float | None = 3.9e12,
    fye: str | None = "0630",
) -> CompanyProfileData:
    return CompanyProfileData(
        ticker=ticker,
        retrieved_at=NOW,
        name=Sourced[str](value=f"{ticker} CORP", origin=origin()),
        cik=Sourced[str](value="0000789019", origin=origin()),
        sic=Sourced(value=SicInfo(code=sic, description="Software"), origin=origin())
        if sic
        else None,
        market_cap=MarketCapInfo(value=cap, currency="USD", origin=origin("fmp")) if cap else None,
        fiscal_year_end=(
            Sourced(
                value=FiscalYearEnd(mmdd=fye, month=int(fye[:2]), day=int(fye[2:]), label="x"),
                origin=origin(),
            )
            if fye
            else None
        ),
        listing=ListingStatus(status="established", has_annual_report=True),
        sources_used=("sec_submissions",),
    )


def segment_filing(
    ticker: str, note: str, *, period: date | None = date(2025, 12, 31), fye: str = "1231"
) -> SecFilingData:
    return SecFilingData(
        company=CompanyInfo(
            ticker=ticker, cik="0000000001", name=f"{ticker} CORP", fiscal_year_end=fye
        ),
        filing=FilingInfo(
            accession="0000000001-26-000001",
            form="10-K",
            filing_date=date(2026, 2, 1),
            period_of_report=period,
            url=f"https://www.sec.gov/Archives/{ticker}.htm",
        ),
        retrieved_at=NOW,
        section=SectionPayload(
            key="segment_note",
            title="Segment note",
            item="x",
            char_span=(0, len(note)),
            total_chars=len(note),
            returned_chars=len(note),
            truncated=False,
            total_chunks=1,
            split_method="whole",
            chunks=(TextChunk(index=0, kind="section", text=note, char_span=(0, len(note))),),
        ),
    )
