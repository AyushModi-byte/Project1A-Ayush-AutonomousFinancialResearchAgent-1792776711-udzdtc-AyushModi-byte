"""Placing a query's periods on the calendar with the company's own fiscal year (P21; FA-3)."""

from __future__ import annotations

from datetime import date

from agent.query_heuristics import parse_timeframe
from agent.query_models import FlagCode
from agent.query_timeframe import resolve_periods
from ara.errors import DataQualityError, EntityNotFoundError
from ara.fiscal import FiscalCalendar
from ara.models.enums import EntityKind, FiscalConvention
from ara.models.primitives import EntityRef

APPLE = EntityRef(name="Apple Inc.", kind=EntityKind.COMPANY, ticker="AAPL", cik="0000320193")
MSFT = EntityRef(name="MICROSOFT CORP", kind=EntityKind.COMPANY, ticker="MSFT", cik="0000789019")
TESLA = EntityRef(name="Tesla, Inc.", kind=EntityKind.COMPANY, ticker="TSLA", cik="0001318605")


class Calendars:
    """A fiscal-calendar source over a fixed table (a test double for the SEC-backed provider)."""

    def __init__(self, **months: int | Exception) -> None:
        self.months = months
        self.asked: list[str] = []

    async def calendar_for(self, ticker: str) -> FiscalCalendar:
        self.asked.append(ticker)
        month = self.months[ticker]
        if isinstance(month, Exception):
            raise month
        return FiscalCalendar(ticker=ticker, fye_month=month)


async def test_a_quarter_is_placed_with_the_companys_own_year_end() -> None:
    """Apple's year ends in September, so its fiscal Q3 2024 is April-June 2024."""
    result = await resolve_periods(parse_timeframe("Apple Q3 2024"), (APPLE,), Calendars(AAPL=9))
    [period] = result.periods
    assert (period.start, period.end) == (date(2024, 4, 1), date(2024, 6, 30))
    assert period.fiscal_label == "FY2024Q3"
    assert period.convention is FiscalConvention.FISCAL_OCT_SEP
    assert result.flags == []


async def test_the_same_label_lands_elsewhere_for_a_calendar_year_filer() -> None:
    result = await resolve_periods(parse_timeframe("Tesla Q3 2024"), (TESLA,), Calendars(TSLA=12))
    [period] = result.periods
    assert (period.start, period.end) == (date(2024, 7, 1), date(2024, 9, 30))
    assert period.convention is FiscalConvention.CALENDAR_JAN_DEC


async def test_a_fiscal_year_spans_four_quarters_of_that_calendar() -> None:
    result = await resolve_periods(parse_timeframe("Microsoft FY2023"), (MSFT,), Calendars(MSFT=6))
    [period] = result.periods
    assert (period.start, period.end) == (date(2022, 7, 1), date(2023, 6, 30))
    assert period.convention is FiscalConvention.FISCAL_JUL_JUN


async def test_a_year_end_the_enum_lacks_is_described_not_misfiled() -> None:
    result = await resolve_periods(parse_timeframe("Q1 2024"), (APPLE,), Calendars(AAPL=8))
    [period] = result.periods
    assert period.convention is FiscalConvention.OTHER
    assert period.convention_note
    assert "month 8" in period.convention_note


async def test_a_calendar_year_needs_no_company() -> None:
    result = await resolve_periods(parse_timeframe("calendar 2023 results"), (), None)
    [period] = result.periods
    assert (period.start, period.end) == (date(2023, 1, 1), date(2023, 12, 31))
    assert result.convention is FiscalConvention.CALENDAR_JAN_DEC
    assert result.flags == []


async def test_without_a_calendar_source_the_period_stays_a_note_and_is_flagged() -> None:
    result = await resolve_periods(parse_timeframe("Apple Q3 2024"), (APPLE,), None)
    assert result.periods == ()
    assert result.flags[0][0] is FlagCode.FISCAL_CONVENTION_UNRESOLVED
    assert "no fiscal-calendar source" in result.flags[0][1]
    assert result.note == "Q3 2024"


async def test_several_companies_are_not_forced_onto_one_calendar() -> None:
    calendars = Calendars(AAPL=9, MSFT=6)
    result = await resolve_periods(parse_timeframe("Q3 2024"), (APPLE, MSFT), calendars)
    assert result.periods == ()
    assert calendars.asked == []
    assert "several companies" in result.flags[0][1]


async def test_no_company_means_no_calendar_to_take() -> None:
    result = await resolve_periods(parse_timeframe("FY2023"), (), Calendars())
    assert result.periods == ()
    assert "no identified company" in result.flags[0][1]


async def test_a_bare_year_is_never_converted() -> None:
    calendars = Calendars(AAPL=9)
    result = await resolve_periods(parse_timeframe("Apple 2023"), (APPLE,), calendars)
    assert result.periods == ()
    assert calendars.asked == []
    assert "bare year" in result.flags[0][1]


async def test_a_bare_year_beside_a_quarter_is_flagged_but_the_quarter_is_placed() -> None:
    result = await resolve_periods(
        parse_timeframe("Q2 2024 versus 2022"), (APPLE,), Calendars(AAPL=9)
    )
    assert len(result.periods) == 1
    assert any("bare year" in detail for _, detail in result.flags)


async def test_a_calendar_that_cannot_be_established_is_flagged_not_assumed() -> None:
    for failure in (
        EntityNotFoundError("unknown", tool="sec_filing_search"),
        DataQualityError("no fiscalYearEnd"),
    ):
        result = await resolve_periods(
            parse_timeframe("Apple Q3 2024"), (APPLE,), Calendars(AAPL=failure)
        )
        assert result.periods == ()
        assert result.flags[0][0] is FlagCode.FISCAL_CONVENTION_UNRESOLVED
        assert "could not be established" in result.flags[0][1]


async def test_a_relative_window_needs_no_calendar() -> None:
    result = await resolve_periods(parse_timeframe("the last quarter"), (APPLE,), None)
    assert result.periods == ()
    assert result.flags == []
    assert result.note == "last quarter"
