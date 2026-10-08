"""Place the periods a query names on the calendar, using the company's own fiscal year (P21).

"Q3 2024" means July-September for a calendar-year filer and April-June for one whose year ends in
March (PRD §36, FA-3). So a quarter or fiscal year is converted to dates **only** when exactly one
company is in scope and its fiscal calendar is known; otherwise the period stays a note and a
:data:`~agent.query_models.FlagCode.FISCAL_CONVENTION_UNRESOLVED` flag, and the plan resolves it
once the calendar is fetched. The fiscal year-end is never assumed to be December
(:func:`ara.fiscal.parse_fiscal_year_end`).

Only ``CY2023`` / "calendar 2023" is unambiguous without a company, so only that becomes a period
unconditionally. A bare year is never converted: it does not say which calendar it is in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from agent.query_heuristics import Timeframe
from agent.query_models import FlagCode
from ara.errors import AraError
from ara.fiscal import FiscalCalendar, FiscalCalendarProvider, fiscal_quarter
from ara.models.enums import FiscalConvention
from ara.models.primitives import EntityRef, Period

__all__ = ["PeriodResolution", "resolve_periods"]


@dataclass(frozen=True, slots=True)
class PeriodResolution:
    """Periods placed on the calendar, the convention in force, and what stayed unresolved."""

    periods: tuple[Period, ...] = ()
    convention: FiscalConvention | None = None
    flags: list[tuple[FlagCode, str]] = field(default_factory=list)
    note: str | None = None


def _convention(calendar: FiscalCalendar) -> tuple[FiscalConvention, str | None]:
    """Map a calendar's convention string to the enum, noting any year-end the enum lacks."""
    try:
        return FiscalConvention(calendar.convention), None
    except ValueError:
        return FiscalConvention.OTHER, f"fiscal year ends in month {calendar.fye_month}"


def _calendar_year_period(year: int) -> Period:
    """Return January-December of ``year`` as a period."""
    return Period(
        start=date(year, 1, 1),
        end=date(year, 12, 31),
        fiscal_label=f"FY{year}",
        convention=FiscalConvention.CALENDAR_JAN_DEC,
    )


def _company_periods(
    calendar: FiscalCalendar, timeframe: Timeframe
) -> tuple[list[Period], FiscalConvention, str | None]:
    """Convert the named quarters and fiscal years using one company's calendar."""
    convention, note = _convention(calendar)
    periods: list[Period] = []
    for year, quarter in timeframe.quarters:
        fq = fiscal_quarter(calendar, year, quarter)
        periods.append(
            Period(
                start=fq.start,
                end=fq.end,
                fiscal_label=fq.label,
                convention=convention,
                convention_note=note,
            )
        )
    for year in timeframe.fiscal_years:
        periods.append(
            Period(
                start=fiscal_quarter(calendar, year, 1).start,
                end=fiscal_quarter(calendar, year, 4).end,
                fiscal_label=f"FY{year}",
                convention=convention,
                convention_note=note,
            )
        )
    return periods, convention, note


async def resolve_periods(
    timeframe: Timeframe,
    entities: tuple[EntityRef, ...],
    provider: FiscalCalendarProvider | None,
) -> PeriodResolution:
    """Convert a query's time references to periods where that can be done without guessing.

    Args:
        timeframe: What the query says about time.
        entities: The resolved entities; only companies with a ticker count.
        provider: Source of fiscal calendars, or None when none is available.
    """
    periods = [_calendar_year_period(y) for y in timeframe.calendar_years]
    flags: list[tuple[FlagCode, str]] = []
    convention = FiscalConvention.CALENDAR_JAN_DEC if periods else None
    if not timeframe.needs_fiscal_calendar:
        return PeriodResolution(tuple(periods), convention, flags, timeframe.describe())

    companies = [e for e in entities if e.ticker is not None]
    why = ""
    if len(companies) != 1:
        why = (
            "several companies are in scope and each has its own fiscal year"
            if len(companies) > 1
            else "no identified company to take a fiscal year from"
        )
    elif provider is None:
        why = "no fiscal-calendar source was available at analysis time"
    elif timeframe.bare_years and not (timeframe.quarters or timeframe.fiscal_years):
        why = "a bare year does not say whether it is a fiscal or a calendar year"
    else:
        ticker = companies[0].ticker or ""
        try:
            calendar = await provider.calendar_for(ticker)
            converted, convention, _ = _company_periods(calendar, timeframe)
        except (AraError, ValueError) as exc:
            why = f"the fiscal calendar for {ticker} could not be established ({exc})"
        else:
            periods += converted
            if timeframe.bare_years:
                flags.append(
                    (
                        FlagCode.FISCAL_CONVENTION_UNRESOLVED,
                        f"bare year(s) {', '.join(map(str, timeframe.bare_years))} were not "
                        "converted: calendar or fiscal is not stated",
                    )
                )
            return PeriodResolution(tuple(periods), convention, flags, timeframe.describe())
    flags.append(
        (
            FlagCode.FISCAL_CONVENTION_UNRESOLVED,
            f"{timeframe.describe()} was left as stated: {why}",
        )
    )
    return PeriodResolution(tuple(periods), convention, flags, timeframe.describe())
