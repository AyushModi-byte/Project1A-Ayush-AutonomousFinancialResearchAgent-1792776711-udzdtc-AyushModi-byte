"""Temporal normalisation: label a period, say what it covers, say when two can be compared (P27).

The fiscal-calendar core (parse the SEC's ``fiscalYearEnd``, bound a fiscal quarter, locate a date)
lives in :mod:`ara.fiscal`, because the import contract (Blueprint §13) makes ``tools`` and
``synthesis`` independent siblings and ``earnings_transcript`` needed it first. This module is the
engine on top of it, and it is what turns the provider-specific period handling of the tools into
one convention (the private copy in ``tools.fin_normalize`` is TD-047; a test holds the two equal).

**What it decides, and how.**

* *Label* a period from a company's :class:`~ara.fiscal.FiscalCalendar` and a period end:
  Microsoft's year ending 30 June 2026 is ``FY2026``, Apple's quarter ending 27 June 2026 is
  ``FY2026Q3``, NVIDIA's ending 26 April 2026 is ``FY2027Q1``, Take-Two's ending 30 June 2026 is
  ``FY2027Q1``. A fiscal year is named for the calendar year in which it ends (the calendar's
  ``naming`` says otherwise for the few that differ).
* *Convention* per period, from the dates themselves: a period end that is not a month end (Apple's
  27 Sep, NVIDIA's 25 Jan) marks a 52/53-week year; otherwise the year-end month names the
  convention (December calendar, March April-March, June July-June, September October-September).
  Provider-snapped month ends cannot reveal a 52/53-week year, so ``exact=False`` says so.
* *As-of versus period of record*: a figure describes a period (its period of record); a market
  price or a headcount describes a day (its as-of date); a filing has a date it was filed. A
  :class:`TemporalStamp` keeps the three apart and says which one it is.
* *Comparability*: two periods are directly comparable only when label, convention and shape agree.
  A calendar "Q1 2026" and an NVIDIA "FY2026Q1" are different months; setting them side by side is
  the temporal-confusion failure PRD §36 names, so :func:`compare_periods` refuses.

Nothing here assumes a calendar quarter. If a fiscal year-end cannot be determined the answer is
:class:`~ara.errors.DataQualityError`, not December.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date
from typing import Final, Literal

from pydantic import Field

from ara.errors import DataQualityError
from ara.fiscal import (
    SLACK_DAYS,
    FiscalCalendar,
    FiscalCalendarProvider,
    FiscalQuarter,
    fiscal_quarter,
    has_ended,
    locate,
    parse_fiscal_year_end,
)
from ara.models.base import AraModel
from ara.models.enums import FiscalConvention
from ara.models.primitives import Period

__all__ = [
    "SLACK_DAYS",
    "CalendarOverlap",
    "FiscalCalendar",
    "FiscalCalendarProvider",
    "FiscalQuarter",
    "PeriodComparison",
    "PeriodShape",
    "TemporalStamp",
    "calendar_from_submissions",
    "calendar_quarter_overlaps",
    "compare_periods",
    "convention_for",
    "fiscal_quarter",
    "has_ended",
    "label_period",
    "locate",
    "parse_fiscal_year_end",
]

PeriodShape = Literal["annual", "half", "quarter"]

_MONTH_CONVENTION: Final[dict[int, FiscalConvention]] = {
    12: FiscalConvention.CALENDAR_JAN_DEC,
    3: FiscalConvention.FISCAL_APR_MAR,
    6: FiscalConvention.FISCAL_JUL_JUN,
    9: FiscalConvention.FISCAL_OCT_SEP,
}
_MONTH_NAMES: Final[tuple[str, ...]] = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
#: A period end this many days into a month, or fewer, belongs to the month before it (a 52/53-week
#: year that ends on 3 January is a December year end).
_EARLY_DAYS: Final[int] = SLACK_DAYS - 1


# ===================================================================================== calendars
def calendar_from_submissions(
    ticker: str,
    fiscal_year_end: str | None,
    *,
    naming: Literal["end_year", "start_year"] = "end_year",
) -> FiscalCalendar:
    """Build a company's calendar from the SEC's ``fiscalYearEnd`` (``"0630"``).

    Raises:
        ara.errors.DataQualityError: The value is missing or not a ``MMDD``. The calendar is never
            assumed to be December.
    """
    month = parse_fiscal_year_end(fiscal_year_end)
    return FiscalCalendar(ticker=ticker.strip().upper(), fye_month=month, naming=naming)


def _is_month_end(day: date) -> bool:
    return day.day == monthrange(day.year, day.month)[1]


def _near_month_boundary(end: date) -> bool:
    """True within six days before a month end, or in its first six days."""
    return monthrange(end.year, end.month)[1] - end.day <= 6 or end.day <= _EARLY_DAYS


def _snap_to_month(end: date) -> date:
    """Move an end that sits a few days into a month back to the end of the month before."""
    if end.day <= _EARLY_DAYS:
        year, month = (end.year, end.month - 1) if end.month > 1 else (end.year - 1, 12)
        return date(year, month, monthrange(year, month)[1])
    return end


def convention_for(
    calendar: FiscalCalendar, end: date, *, exact: bool = True
) -> tuple[FiscalConvention, str | None]:
    """Return the fiscal convention a period ending ``end`` is expressed in, and a note if any.

    Args:
        calendar: The company's calendar.
        end: The period end.
        exact: False when ``end`` may have been snapped to a month end by a provider; such a date
            cannot reveal a 52/53-week year, and the note says so rather than assert one.
    """
    if exact and not _is_month_end(end) and _near_month_boundary(end):
        month = _MONTH_NAMES[_snap_to_month(end).month - 1]
        return (
            FiscalConvention.FISCAL_52_53_WEEK,
            f"52/53-week year ending near the end of {month}",
        )
    convention = _MONTH_CONVENTION.get(calendar.fye_month)
    if convention is None:
        return (
            FiscalConvention.OTHER,
            f"fiscal year ends in {_MONTH_NAMES[calendar.fye_month - 1]}",
        )
    note = None if exact else "period end may be snapped to a month end by the provider"
    return convention, note


# ======================================================================================= labels
def label_period(
    calendar: FiscalCalendar,
    end: date,
    *,
    shape: PeriodShape,
    start: date | None = None,
    exact: bool = True,
) -> Period:
    """Label the period of ``shape`` that ends on ``end`` under ``calendar``.

    Args:
        calendar: The company's calendar.
        end: Last day of the period.
        shape: ``annual`` (a fiscal year), ``half`` (H1 or H2) or ``quarter``.
        start: First day, when the source states it. When it does not, the first day of the fiscal
            period is used, which is a month boundary and can differ by days from a 52/53-week
            filer's real start; comparisons key on the end date.
        exact: See :func:`convention_for`.

    Raises:
        ara.errors.DataQualityError: ``end`` is not where a ``shape`` period of this calendar
            ends, or the dates contradict the label.
    """
    located = locate(calendar, _snap_to_month(end))
    quarter = located.quarter
    if shape == "annual" and quarter != 4:
        raise _wrong_end(calendar, end, shape, located)
    if shape == "half" and quarter not in (2, 4):
        raise _wrong_end(calendar, end, shape, located)
    year = located.fiscal_year
    if shape == "quarter":
        label = f"FY{year}Q{quarter}"
        first = located.start
    elif shape == "half":
        label = f"FY{year}H{quarter // 2}"
        first = fiscal_quarter(calendar, year, quarter - 1).start
    else:
        label = f"FY{year}"
        first = fiscal_quarter(calendar, year, 1).start
    convention, note = convention_for(calendar, end, exact=exact)
    try:
        return Period(
            start=start or first,
            end=end,
            fiscal_label=label,
            convention=convention,
            convention_note=note,
        )
    except ValueError as exc:
        raise DataQualityError(
            f"{calendar.ticker}: dates {start or first}..{end} do not fit {label}: {exc}",
            context={"ticker": calendar.ticker, "label": label},
        ) from exc


def _wrong_end(
    calendar: FiscalCalendar, end: date, shape: PeriodShape, located: FiscalQuarter
) -> DataQualityError:
    return DataQualityError(
        f"{calendar.ticker}: {end} falls in {located.label}, which is not the end of a {shape} "
        f"period under this calendar",
        context={"ticker": calendar.ticker, "end": end.isoformat(), "shape": shape},
    )


# ================================================================== fiscal <-> calendar mapping
class CalendarOverlap(AraModel):
    """How much of one fiscal quarter a calendar quarter covers."""

    fiscal_label: str
    days: int = Field(ge=1)
    start: date
    end: date


def calendar_quarter_overlaps(
    calendar: FiscalCalendar, year: int, quarter: int
) -> tuple[CalendarOverlap, ...]:
    """Return the fiscal quarters that calendar quarter ``quarter`` of ``year`` overlaps.

    A company whose year ends in March, June, September or December has fiscal quarters that are
    exactly calendar quarters, so the answer is one entry covering every day. NVIDIA's (January)
    never are: calendar Q1 covers two months of one fiscal quarter and one of the next, and saying
    "calendar Q1 is fiscal Q4" would be false. The overlaps say it truthfully.

    Raises:
        ara.errors.DataQualityError: ``quarter`` is not 1-4.
    """
    if quarter not in (1, 2, 3, 4):
        raise DataQualityError(f"quarter {quarter!r} is not 1-4", context={"quarter": quarter})
    first_month = 3 * (quarter - 1) + 1
    cal_start = date(year, first_month, 1)
    last_month = first_month + 2
    cal_end = date(year, last_month, monthrange(year, last_month)[1])
    found: dict[str, CalendarOverlap] = {}
    for fy in (year - 1, year, year + 1, year + 2):
        for number in (1, 2, 3, 4):
            fq = fiscal_quarter(calendar, fy, number)
            lo, hi = max(fq.start, cal_start), min(fq.end, cal_end)
            if lo <= hi:
                found[fq.label] = CalendarOverlap(
                    fiscal_label=fq.label, days=(hi - lo).days + 1, start=lo, end=hi
                )
    return tuple(sorted(found.values(), key=lambda o: o.start))


# ================================================================= as-of vs period of record
class TemporalStamp(AraModel):
    """When a fact is true: a period it describes, or a day it is dated, and when it was filed.

    ``period`` is the *period of record* (revenue for FY2026Q3); ``as_of`` is a *point in time*
    (a share price, a headcount, a market capitalisation). They answer different questions and
    staleness is judged differently for each, so they are never merged into one date.
    """

    period: Period | None = None
    as_of: date | None = None
    filing_date: date | None = None

    @property
    def kind(self) -> Literal["period_of_record", "point_in_time", "undated"]:
        """Which of the two the stamp is."""
        if self.period is not None:
            return "period_of_record"
        return "point_in_time" if self.as_of is not None else "undated"

    @property
    def describes_until(self) -> date | None:
        """The last day the fact speaks about, which is what a staleness check measures from."""
        return self.period.end if self.period is not None else self.as_of

    def text(self) -> str:
        """Render the stamp for a disclosure, saying which kind of date each one is."""
        parts: list[str] = []
        if self.period is not None:
            parts.append(
                f"{self.period.fiscal_label} ({self.period.start} to {self.period.end}, "
                f"{self.period.convention.value}; period of record)"
            )
        if self.as_of is not None:
            parts.append(f"as of {self.as_of}")
        if self.filing_date is not None:
            parts.append(f"filed {self.filing_date}")
        return "; ".join(parts) or "undated"


class PeriodComparison(AraModel):
    """Whether two periods may be set side by side, and why not when they may not."""

    comparable: bool
    relation: Literal[
        "same_period",
        "different_period",
        "convention_mismatch",
        "shape_mismatch",
    ]
    end_gap_days: int
    time_aligned: bool
    """True when the two periods end within ``tolerance_days`` of each other, whatever they are
    called: Microsoft's FY2026Q4 and Apple's FY2026Q3 both end in late June."""
    reason: str | None = None


def _shape(period: Period) -> str:
    label = period.fiscal_label
    return "quarter" if "Q" in label else "half" if "H" in label else "annual"


def _same_calendar(a: Period, b: Period, tolerance_days: int) -> bool:
    """True when two periods with one label are expressed in compatible conventions.

    Equal conventions are compatible. A 52/53-week convention is an *exact-date* rendering of a
    month-based year (Apple's 27 June 2026 against another source's 30 June 2026 "October-September"
    quarter), so the two are compatible when the period ends fall within ``tolerance_days``. Any
    other pair - a calendar year against a fiscal one - cover different months and are not.
    """
    if a.convention is b.convention:
        return True
    week_based = FiscalConvention.FISCAL_52_53_WEEK
    one_is_week_based = week_based in (a.convention, b.convention)
    return one_is_week_based and abs((a.end - b.end).days) <= tolerance_days


def compare_periods(a: Period, b: Period, *, tolerance_days: int = SLACK_DAYS) -> PeriodComparison:
    """Decide whether ``a`` and ``b`` are the same period, a different one, or not comparable.

    ``comparable`` is True only for the same label under compatible conventions (the same, or a
    52/53-week rendering of a month-based one ending within ``tolerance_days``). A fiscal period set
    beside a calendar one with the same name covers different months, and an annual figure set
    beside a quarterly one measures different spans; both come back with the reason.
    """
    gap = abs((a.end - b.end).days)
    aligned = gap <= tolerance_days
    if _shape(a) != _shape(b):
        return PeriodComparison(
            comparable=False,
            relation="shape_mismatch",
            end_gap_days=gap,
            time_aligned=aligned,
            reason=f"{a.fiscal_label} and {b.fiscal_label} span different lengths of time",
        )
    if a.fiscal_label == b.fiscal_label and not _same_calendar(a, b, tolerance_days):
        return PeriodComparison(
            comparable=False,
            relation="convention_mismatch",
            end_gap_days=gap,
            time_aligned=aligned,
            reason=(
                f"both are called {a.fiscal_label} but under {a.convention.value} and "
                f"{b.convention.value}, which cover different months"
            ),
        )
    same = a.fiscal_label == b.fiscal_label
    return PeriodComparison(
        comparable=same,
        relation="same_period" if same else "different_period",
        end_gap_days=gap,
        time_aligned=aligned,
        reason=None if same else f"{a.fiscal_label} is not {b.fiscal_label}",
    )
