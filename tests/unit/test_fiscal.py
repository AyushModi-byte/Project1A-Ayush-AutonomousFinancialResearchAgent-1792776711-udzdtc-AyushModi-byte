"""Fiscal-quarter mapping: never a calendar quarter (P10 req. 3; PRD §36).

The expected dates for Microsoft, Apple and NVIDIA are checked against the real calendars: the SEC
reports ``fiscalYearEnd`` of ``0630``, ``0926`` and ``0131`` (recorded 2026-10-05), and the real
earnings 8-Ks they filed sit in the quarter this module names (see
``tests/component/test_transcript_tool.py``).
"""

from __future__ import annotations

from datetime import date

import pytest

from ara.errors import ConfigError, DataQualityError
from ara.fiscal import (
    SLACK_DAYS,
    FiscalCalendar,
    fiscal_quarter,
    has_ended,
    locate,
    parse_fiscal_year_end,
)
from synthesis import temporal

MSFT = FiscalCalendar("MSFT", 6)
AAPL = FiscalCalendar("AAPL", 9)
NVDA = FiscalCalendar("NVDA", 1)
CALENDAR = FiscalCalendar("XYZ", 12)


@pytest.mark.parametrize(
    ("calendar", "year", "quarter", "start", "end", "months"),
    [
        # Microsoft: July-June, named for the year it ends
        (MSFT, 2026, 1, date(2025, 7, 1), date(2025, 9, 30), "Jul 2025 - Sep 2025"),
        (MSFT, 2026, 2, date(2025, 10, 1), date(2025, 12, 31), "Oct 2025 - Dec 2025"),
        (MSFT, 2026, 3, date(2026, 1, 1), date(2026, 3, 31), "Jan 2026 - Mar 2026"),
        (MSFT, 2026, 4, date(2026, 4, 1), date(2026, 6, 30), "Apr 2026 - Jun 2026"),
        # Apple: October-September, so Q1 is the *holiday* quarter of the previous calendar year
        (AAPL, 2026, 1, date(2025, 10, 1), date(2025, 12, 31), "Oct 2025 - Dec 2025"),
        (AAPL, 2026, 3, date(2026, 4, 1), date(2026, 6, 30), "Apr 2026 - Jun 2026"),
        (AAPL, 2026, 4, date(2026, 7, 1), date(2026, 9, 30), "Jul 2026 - Sep 2026"),
        # NVIDIA: February-January; FY2026 *ended* in January 2026, so Q1 is early 2025
        (NVDA, 2026, 1, date(2025, 2, 1), date(2025, 4, 30), "Feb 2025 - Apr 2025"),
        (NVDA, 2026, 2, date(2025, 5, 1), date(2025, 7, 31), "May 2025 - Jul 2025"),
        (NVDA, 2026, 4, date(2025, 11, 1), date(2026, 1, 31), "Nov 2025 - Jan 2026"),
        # a calendar-year filer really is calendar quarters
        (CALENDAR, 2026, 1, date(2026, 1, 1), date(2026, 3, 31), "Jan 2026 - Mar 2026"),
        (CALENDAR, 2026, 4, date(2026, 10, 1), date(2026, 12, 31), "Oct 2026 - Dec 2026"),
    ],
)
def test_the_fiscal_quarter_covers_the_months_the_companys_calendar_says(
    calendar: FiscalCalendar,
    year: int,
    quarter: int,
    start: date,
    end: date,
    months: str,
) -> None:
    fq = fiscal_quarter(calendar, year, quarter)
    assert (fq.start, fq.end, fq.calendar_months) == (start, end, months)
    assert fq.label == f"FY{year}Q{quarter}"
    assert fq.convention == calendar.convention


def test_the_same_label_is_a_different_period_for_each_company() -> None:
    """The point of the module: 'FY2026Q1' is not one date range."""
    ranges = {fiscal_quarter(c, 2026, 1).start for c in (MSFT, AAPL, NVDA, CALENDAR)}
    assert len(ranges) == 4


@pytest.mark.parametrize(
    ("month", "convention"),
    [
        (6, "fiscal_jul_jun"),
        (9, "fiscal_oct_sep"),
        (1, "fiscal_feb_jan"),
        (3, "fiscal_apr_mar"),
        (12, "calendar_jan_dec"),
    ],
)
def test_the_convention_names_the_months_it_spans(month: int, convention: str) -> None:
    assert FiscalCalendar("X", month).convention == convention


def test_a_start_year_naming_shifts_the_fiscal_year_by_one() -> None:
    """Some retailers name a year by the year it *starts* (TD-037)."""
    retailer = FiscalCalendar("RTL", 1, naming="start_year")
    assert fiscal_quarter(retailer, 2025, 1).start == date(2025, 2, 1)
    assert fiscal_quarter(retailer, 2025, 4).end == date(2026, 1, 31)


@pytest.mark.parametrize("quarter", [0, 5, -1])
def test_a_quarter_outside_one_to_four_is_a_typed_error(quarter: int) -> None:
    with pytest.raises(DataQualityError, match="not 1-4"):
        fiscal_quarter(MSFT, 2026, quarter)


@pytest.mark.parametrize("month", [0, 13, -3])
def test_a_fiscal_year_end_month_outside_one_to_twelve_is_refused(month: int) -> None:
    with pytest.raises(ConfigError, match="not 1-12"):
        FiscalCalendar("X", month)


# =========================================================================== SEC fiscalYearEnd
@pytest.mark.parametrize(("value", "month"), [("0630", 6), ("0926", 9), ("0131", 1), ("1231", 12)])
def test_the_sec_fiscal_year_end_gives_its_month(value: str, month: int) -> None:
    assert parse_fiscal_year_end(value) == month


@pytest.mark.parametrize("value", [None, "", "630", "ABCD", "1331", "0032", "06-30", "0630 "[:3]])
def test_an_unreadable_fiscal_year_end_is_an_error_never_december(value: str | None) -> None:
    with pytest.raises(DataQualityError, match="not assumed"):
        parse_fiscal_year_end(value)


# =========================================================================== has_ended / locate
def test_a_quarter_has_ended_only_when_its_last_day_has_passed_within_the_52_53_week_slack() -> (
    None
):
    fq = fiscal_quarter(AAPL, 2026, 4)  # ends 2026-09-30 by month-end; Apple's real end is 09-26
    assert not has_ended(fq, date(2026, 9, 1))
    assert has_ended(fq, date(2026, 9, 30 - SLACK_DAYS))
    assert has_ended(fq, date(2026, 10, 5))


def test_a_quarter_in_the_future_has_not_ended() -> None:
    assert not has_ended(fiscal_quarter(MSFT, 2027, 2), date(2026, 10, 5))


@pytest.mark.parametrize(
    ("calendar", "day", "label"),
    [
        (MSFT, date(2026, 7, 29), "FY2027Q1"),  # the day Microsoft reported FY26 Q4 is in FY27 Q1
        (MSFT, date(2026, 6, 30), "FY2026Q4"),
        (AAPL, date(2026, 7, 30), "FY2026Q4"),
        (AAPL, date(2025, 10, 1), "FY2026Q1"),
        (NVDA, date(2026, 1, 25), "FY2026Q4"),
        (NVDA, date(2026, 2, 1), "FY2027Q1"),
        (CALENDAR, date(2026, 5, 14), "FY2026Q2"),
    ],
)
def test_locate_places_a_date_in_the_fiscal_quarter_containing_it(
    calendar: FiscalCalendar, day: date, label: str
) -> None:
    assert locate(calendar, day).label == label


def test_every_day_of_a_year_falls_in_exactly_one_quarter() -> None:
    for calendar in (MSFT, AAPL, NVDA):
        seen: dict[str, list[date]] = {}
        day = date(2026, 1, 1)
        while day.year == 2026:
            seen.setdefault(locate(calendar, day).label, []).append(day)
            day = date.fromordinal(day.toordinal() + 1)
        assert sum(len(v) for v in seen.values()) == 365


# =========================================================================== the stub interface
def test_the_temporal_stub_re_exports_the_same_objects() -> None:
    """P27's engine extends ``synthesis.temporal``; tools import from ``ara.fiscal``."""
    import ara.fiscal as core

    shared = [name for name in temporal.__all__ if hasattr(core, name)]
    assert {"FiscalCalendar", "FiscalQuarter"} <= set(shared)
    for name in shared:
        assert getattr(temporal, name) is getattr(core, name)
