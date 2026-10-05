"""Fiscal calendars: which dates a company's "Q4 of FY2026" actually covers (PRD §36; P10 req. 3).

Apple's fiscal 2026 ended on 26 September 2026, Microsoft's on 30 June 2026 and NVIDIA's on 25
January 2026. "Q1 2026" is therefore October-December 2025 for Apple, July-September 2025 for
Microsoft and February-April 2025 for NVIDIA. Treating a quarter as a calendar quarter silently
retrieves the wrong earnings call, so nothing in ARA-1 may assume one: every quarter lookup goes
through a :class:`FiscalCalendar`.

**What this module is.** The pure, dependency-free core: parse the SEC's ``fiscalYearEnd``
(``"0630"``), name a fiscal year, bound a fiscal quarter, and place a date in a quarter.
``synthesis/temporal.py`` re-exports it as the interface the full temporal engine (P27) will
extend; the logic lives here, in ``ara``, because the import contract makes ``tools`` and
``synthesis`` independent siblings and a tool needs it now.

**Conventions, stated rather than assumed.**

* A fiscal year is named for the calendar year in which it **ends** (Microsoft FY2026 ends June
  2026; NVIDIA FY2026 ends January 2026). Some retailers name theirs by the year it *starts*; that
  is the ``naming`` of the calendar, and a caller that knows better can say so (TD-037).
* Quarter boundaries are **month ends**. A 52/53-week filer (Apple, NVIDIA) ends within a few
  days of one, so every :class:`FiscalQuarter` says ``exact_dates=False``; code that matches real
  dates against it allows :data:`SLACK_DAYS` rather than demanding equality.
"""

from __future__ import annotations

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final, Literal, Protocol

from ara.errors import ConfigError, DataQualityError
from ara.models.base import AraModel

__all__ = [
    "SLACK_DAYS",
    "FiscalCalendar",
    "FiscalCalendarProvider",
    "FiscalQuarter",
    "fiscal_quarter",
    "has_ended",
    "locate",
    "parse_fiscal_year_end",
]

#: Days of slack when matching a real date to a month-end boundary (52/53-week calendars).
SLACK_DAYS: Final[int] = 7
_MONTHS: Final[tuple[str, ...]] = (
    "jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec",
)  # fmt: skip
_FYE = re.compile(r"^(\d{2})(\d{2})$")


@dataclass(frozen=True, slots=True)
class FiscalCalendar:
    """A company's fiscal year-end and how its years are named.

    Args:
        ticker: Upper-case ticker.
        fye_month: Month (1-12) in which the fiscal year ends.
        naming: ``"end_year"``: a fiscal year takes the calendar year it ends in (the default and
            the convention of the SEC filers ARA-1 meets); ``"start_year"`` for those that do not.
        source: Where ``fye_month`` came from (``sec_submissions`` or ``caller``).
    """

    ticker: str
    fye_month: int
    naming: Literal["end_year", "start_year"] = "end_year"
    source: str = "sec_submissions"

    def __post_init__(self) -> None:
        """Reject a month that is not 1-12."""
        if not 1 <= self.fye_month <= 12:
            raise ConfigError(
                f"fiscal year-end month {self.fye_month} is not 1-12",
                context={"ticker": self.ticker},
            )

    @property
    def convention(self) -> str:
        """Return ``calendar_jan_dec`` or ``fiscal_<start>_<end>`` (e.g. ``fiscal_jul_jun``)."""
        start = _MONTHS[self.fye_month % 12]
        end = _MONTHS[self.fye_month - 1]
        return "calendar_jan_dec" if self.fye_month == 12 else f"fiscal_{start}_{end}"


class FiscalCalendarProvider(Protocol):
    """Anything that can say what a company's fiscal calendar is.

    The SEC-backed implementation lives with the tools that already hold an EDGAR client; P27's
    temporal engine will add others (e.g. from XBRL ``dei`` facts) behind this same interface.
    """

    async def calendar_for(self, ticker: str) -> FiscalCalendar:
        """Return the calendar for ``ticker``.

        Raises:
            ara.errors.EntityNotFoundError: The company is unknown.
            ara.errors.DataQualityError: The company's fiscal year-end could not be determined.
        """
        ...


class FiscalQuarter(AraModel):
    """One fiscal quarter, with the dates it covers and the convention that produced them."""

    ticker: str
    fiscal_year: int
    quarter: int
    label: str
    start: date
    end: date
    convention: str
    exact_dates: bool = False
    calendar_months: str


def parse_fiscal_year_end(value: str | None) -> int:
    """Return the fiscal year-end *month* from the SEC's ``fiscalYearEnd`` (``MMDD``).

    Raises:
        ara.errors.DataQualityError: ``value`` is missing or not a valid ``MMDD``. An unknown
            fiscal year-end must be reported, never replaced by December.
    """
    match = _FYE.match((value or "").strip())
    if match is None or not 1 <= int(match.group(1)) <= 12 or not 1 <= int(match.group(2)) <= 31:
        raise DataQualityError(
            f"cannot read a fiscal year-end from {value!r}; the calendar is not assumed",
            context={"value": value},
        )
    return int(match.group(1))


def _month_end(year: int, month: int) -> date:
    return date(year, month, monthrange(year, month)[1])


def _shift(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    return index // 12, index % 12 + 1


def fiscal_quarter(calendar: FiscalCalendar, fiscal_year: int, quarter: int) -> FiscalQuarter:
    """Return the dates of ``quarter`` (1-4) of ``fiscal_year`` under ``calendar``.

    Raises:
        ara.errors.DataQualityError: ``quarter`` is not 1-4.
    """
    if quarter not in (1, 2, 3, 4):
        raise DataQualityError(f"quarter {quarter!r} is not 1-4", context={"quarter": quarter})
    end_year = fiscal_year if calendar.naming == "end_year" else fiscal_year + 1
    end_y, end_m = _shift(end_year, calendar.fye_month, -3 * (4 - quarter))
    prev_y, prev_m = _shift(end_y, end_m, -3)
    start_y, start_m = _shift(prev_y, prev_m, 1)
    first = date(start_y, start_m, 1)
    last = _month_end(end_y, end_m)
    return FiscalQuarter(
        ticker=calendar.ticker,
        fiscal_year=fiscal_year,
        quarter=quarter,
        label=f"FY{fiscal_year}Q{quarter}",
        start=first,
        end=last,
        convention=calendar.convention,
        calendar_months=f"{first.strftime('%b %Y')} - {last.strftime('%b %Y')}",
    )


def has_ended(quarter: FiscalQuarter, today: date) -> bool:
    """Return True when the quarter's last day (less matching slack) is on or before ``today``."""
    return quarter.end - timedelta(days=SLACK_DAYS) <= today


def locate(calendar: FiscalCalendar, day: date) -> FiscalQuarter:
    """Return the fiscal quarter whose month-end bounds contain ``day``.

    Raises:
        ara.errors.DataQualityError: ``day`` falls in no quarter (cannot happen for a valid date,
            kept so a future calendar rule that leaves a gap fails loudly).
    """
    for year in (day.year - 1, day.year, day.year + 1):
        for number in (1, 2, 3, 4):
            candidate = fiscal_quarter(calendar, year, number)
            if candidate.start <= day <= candidate.end:
                return candidate
    raise DataQualityError(f"{day} falls in no fiscal quarter of {calendar.ticker}")
