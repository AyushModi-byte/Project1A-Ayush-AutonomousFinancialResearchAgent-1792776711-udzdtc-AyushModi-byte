"""The temporal engine: fiscal labels, conventions, comparability, as-of vs. period (P27).

The golden tests use **real** data: the SEC submissions index of Apple (fiscal year ends late
September), Microsoft (30 June), NVIDIA (last Sunday of January) and Palantir (31 December),
recorded in P07, and of Take-Two Interactive (31 March - an April-March filer), recorded for this
prompt by ``scripts/record_normalization_fixtures.py``. Each periodic filing's ``reportDate`` is a
real period end; the expected labels are written out by hand from each company's published fiscal
calendar, and a second, independent month-arithmetic reference is run over every filing.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from ara.errors import DataQualityError
from ara.models.enums import FiscalConvention
from ara.models.primitives import Period
from synthesis.temporal import (
    FiscalCalendar,
    PeriodShape,
    TemporalStamp,
    calendar_from_submissions,
    calendar_quarter_overlaps,
    compare_periods,
    convention_for,
    label_period,
)
from tests.unit.norm_support import submissions

D = date.fromisoformat


def _cal(ticker: str) -> FiscalCalendar:
    return calendar_from_submissions(ticker, submissions(ticker)["fiscalYearEnd"])


# ============================================================ golden labels on real period ends
GOLDEN_QUARTERS = [
    # Apple: fiscal year ends the last Saturday of September; Q1 is Oct-Dec.
    ("AAPL", "2026-06-27", "FY2026Q3", FiscalConvention.FISCAL_52_53_WEEK),
    ("AAPL", "2026-03-28", "FY2026Q2", FiscalConvention.FISCAL_52_53_WEEK),
    ("AAPL", "2025-12-27", "FY2026Q1", FiscalConvention.FISCAL_52_53_WEEK),
    # Microsoft: 30 June year end; Q1 is Jul-Sep.
    ("MSFT", "2026-03-31", "FY2026Q3", FiscalConvention.FISCAL_JUL_JUN),
    ("MSFT", "2025-12-31", "FY2026Q2", FiscalConvention.FISCAL_JUL_JUN),
    ("MSFT", "2025-09-30", "FY2026Q1", FiscalConvention.FISCAL_JUL_JUN),
    ("MSFT", "2026-06-30", "FY2026Q4", FiscalConvention.FISCAL_JUL_JUN),
    # NVIDIA: year ends the last Sunday of January; FY2026 ended 25 Jan 2026, Q1 is Feb-Apr.
    ("NVDA", "2026-07-26", "FY2027Q2", FiscalConvention.FISCAL_52_53_WEEK),
    ("NVDA", "2026-04-26", "FY2027Q1", FiscalConvention.FISCAL_52_53_WEEK),
    ("NVDA", "2026-01-25", "FY2026Q4", FiscalConvention.FISCAL_52_53_WEEK),
    # Take-Two: 31 March year end (April-March); Q1 is Apr-Jun.
    ("TTWO", "2026-06-30", "FY2027Q1", FiscalConvention.FISCAL_APR_MAR),
    ("TTWO", "2025-12-31", "FY2026Q3", FiscalConvention.FISCAL_APR_MAR),
    ("TTWO", "2026-03-31", "FY2026Q4", FiscalConvention.FISCAL_APR_MAR),
    # Palantir: a calendar year.
    ("PLTR", "2026-06-30", "FY2026Q2", FiscalConvention.CALENDAR_JAN_DEC),
    ("PLTR", "2026-03-31", "FY2026Q1", FiscalConvention.CALENDAR_JAN_DEC),
]


@pytest.mark.parametrize(("ticker", "end", "label", "convention"), GOLDEN_QUARTERS)
def test_real_quarter_ends_get_the_label_the_company_itself_uses(
    ticker: str, end: str, label: str, convention: FiscalConvention
) -> None:
    filed = {report for _, report, _ in submissions(ticker)["filings"]}
    assert end in filed, f"{ticker} {end} is not a real period end in the recorded submissions"
    period = label_period(_cal(ticker), D(end), shape="quarter")
    assert period.fiscal_label == label
    assert period.convention is convention
    assert period.end == D(end)


GOLDEN_YEARS = [
    ("MSFT", "2026-06-30", "FY2026"),
    ("MSFT", "2025-06-30", "FY2025"),
    ("NVDA", "2026-01-25", "FY2026"),
    ("TTWO", "2026-03-31", "FY2026"),
    ("TTWO", "2025-03-31", "FY2025"),
    ("PLTR", "2025-12-31", "FY2025"),
    ("TSLA", "2025-12-31", "FY2025"),
]


@pytest.mark.parametrize(("ticker", "end", "label"), GOLDEN_YEARS)
def test_real_fiscal_year_ends_get_an_annual_label(ticker: str, end: str, label: str) -> None:
    assert end in {report for form, report, _ in submissions(ticker)["filings"] if form == "10-K"}
    assert label_period(_cal(ticker), D(end), shape="annual").fiscal_label == label


def test_the_four_calendars_label_the_same_calendar_quarter_differently() -> None:
    """30 June 2026 is Microsoft's Q4, Take-Two's Q1 of the next year, Palantir's Q2 and Apple's Q3
    (Apple's quarter ended 27 June). That is why no code may assume a calendar quarter."""
    labels = {
        "MSFT": label_period(_cal("MSFT"), D("2026-06-30"), shape="quarter").fiscal_label,
        "TTWO": label_period(_cal("TTWO"), D("2026-06-30"), shape="quarter").fiscal_label,
        "PLTR": label_period(_cal("PLTR"), D("2026-06-30"), shape="quarter").fiscal_label,
        "AAPL": label_period(_cal("AAPL"), D("2026-06-27"), shape="quarter").fiscal_label,
    }
    assert labels == {
        "MSFT": "FY2026Q4",
        "TTWO": "FY2027Q1",
        "PLTR": "FY2026Q2",
        "AAPL": "FY2026Q3",
    }


# ===================================== independent reference over EVERY recorded periodic filing
def _reference(fye_month: int, end: date, kind: str) -> str:
    """Label by plain month arithmetic, written separately from the code under test."""
    month, year = end.month, end.year
    if end.day <= 6:  # a 52/53-week end a few days into the next month belongs to the one before
        month, year = (12, year - 1) if month == 1 else (month - 1, year)
    after = (month - fye_month) % 12
    quarter = (after or 12) // 3
    fiscal_year = year if month <= fye_month else year + 1
    if kind == "10-K":
        assert quarter == 4, (end, fye_month)
        return f"FY{fiscal_year}"
    return f"FY{fiscal_year}Q{quarter}"


@pytest.mark.parametrize("ticker", ["AAPL", "MSFT", "NVDA", "PLTR", "TSLA", "TTWO"])
def test_every_recorded_periodic_filing_is_labelled_as_plain_month_arithmetic_says(
    ticker: str,
) -> None:
    data = submissions(ticker)
    fye_month = int(data["fiscalYearEnd"][:2])
    cal = _cal(ticker)
    checked = 0
    for form, report, _filed in data["filings"]:
        shape: PeriodShape = "annual" if form == "10-K" else "quarter"
        period = label_period(cal, D(report), shape=shape)
        assert period.fiscal_label == _reference(fye_month, D(report), form), (ticker, report)
        checked += 1
    assert checked >= 10  # the loop really ran over real filings


def test_the_label_agrees_with_the_private_copy_in_financial_data_api() -> None:
    """TD-047: ``tools.fin_normalize.derive_label`` is a private copy of this convention (tools
    cannot import synthesis), so a test holds the two together over every real period end."""
    from tools.fin_models import PeriodKind
    from tools.fin_normalize import derive_label

    for ticker in ("AAPL", "MSFT", "NVDA", "PLTR", "TSLA", "TTWO"):
        data = submissions(ticker)
        fye_month = int(data["fiscalYearEnd"][:2])
        cal = _cal(ticker)
        for form, report, _ in data["filings"]:
            kind: PeriodKind = "annual" if form == "10-K" else "quarterly"
            shape: PeriodShape = "annual" if form == "10-K" else "quarter"
            ours = label_period(cal, D(report), shape=shape).fiscal_label
            assert derive_label(D(report), kind, fye_month) == ours, (ticker, report)


# ================================================================================ conventions
def test_a_week_based_year_end_is_flagged_52_53_week_with_its_month() -> None:
    convention, note = convention_for(_cal("NVDA"), D("2026-01-25"))
    assert convention is FiscalConvention.FISCAL_52_53_WEEK
    assert note == "52/53-week year ending near the end of January"


def test_a_month_end_uses_the_year_end_months_convention() -> None:
    assert convention_for(_cal("MSFT"), D("2026-06-30"))[0] is FiscalConvention.FISCAL_JUL_JUN
    assert convention_for(_cal("TTWO"), D("2026-03-31"))[0] is FiscalConvention.FISCAL_APR_MAR
    assert convention_for(_cal("PLTR"), D("2026-12-31"))[0] is FiscalConvention.CALENDAR_JAN_DEC
    oct_sep = calendar_from_submissions("DIS", "0930")
    assert convention_for(oct_sep, D("2026-09-30"))[0] is FiscalConvention.FISCAL_OCT_SEP


def test_an_unusual_year_end_month_is_described_not_mislabelled() -> None:
    may = calendar_from_submissions("NKE", "0531")
    convention, note = convention_for(may, D("2026-05-31"))
    assert convention is FiscalConvention.OTHER
    assert note == "fiscal year ends in May"
    period = label_period(may, D("2026-05-31"), shape="annual")
    assert period.convention_note == "fiscal year ends in May"


def test_provider_snapped_dates_cannot_reveal_a_52_53_week_year_and_say_so() -> None:
    """Yahoo snaps Apple's 27 Sep to 30 Sep: an inexact date asserts nothing about weeks."""
    convention, note = convention_for(_cal("AAPL"), D("2025-09-30"), exact=False)
    assert convention is FiscalConvention.FISCAL_OCT_SEP
    assert note == "period end may be snapped to a month end by the provider"


def test_a_year_end_a_few_days_into_the_next_month_belongs_to_the_month_before() -> None:
    """A 52/53-week December filer's year can end on 3 January (e.g. 3 Jan 2027)."""
    cal = calendar_from_submissions("RET", "1231")
    period = label_period(cal, D("2027-01-02"), shape="annual")
    assert period.fiscal_label == "FY2026"
    assert period.convention is FiscalConvention.FISCAL_52_53_WEEK


# ===================================================================================== errors
@pytest.mark.parametrize("bad", [None, "", "630", "1301", "0030", "ab12", "0631x"])
def test_an_unknown_or_malformed_fiscal_year_end_is_an_error_never_december(
    bad: str | None,
) -> None:
    with pytest.raises(DataQualityError):
        calendar_from_submissions("XYZ", bad)


def test_an_end_that_is_not_a_year_end_cannot_be_labelled_annual() -> None:
    with pytest.raises(DataQualityError, match="not the end of a annual period"):
        label_period(_cal("MSFT"), D("2026-03-31"), shape="annual")


def test_an_end_that_is_not_a_half_year_end_cannot_be_labelled_a_half() -> None:
    with pytest.raises(DataQualityError, match="half"):
        label_period(_cal("MSFT"), D("2025-09-30"), shape="half")


def test_halves_are_labelled_from_the_second_and_fourth_quarter_ends() -> None:
    h1 = label_period(_cal("MSFT"), D("2025-12-31"), shape="half")
    h2 = label_period(_cal("MSFT"), D("2026-06-30"), shape="half")
    assert (h1.fiscal_label, h2.fiscal_label) == ("FY2026H1", "FY2026H2")
    assert h1.start == D("2025-07-01")
    assert h2.start == D("2026-01-01")


def test_dates_that_contradict_the_label_are_refused() -> None:
    with pytest.raises(DataQualityError, match="do not fit"):
        label_period(_cal("MSFT"), D("2026-06-30"), shape="quarter", start=D("2025-07-01"))


def test_a_stated_start_is_kept_over_the_month_boundary_estimate() -> None:
    period = label_period(_cal("AAPL"), D("2026-06-27"), shape="quarter", start=D("2026-03-29"))
    assert period.start == D("2026-03-29")
    estimated = label_period(_cal("AAPL"), D("2026-06-27"), shape="quarter")
    assert estimated.start == D("2026-04-01")


def test_a_start_year_naming_calendar_names_the_year_it_starts_in() -> None:
    cal = calendar_from_submissions("RET", "0131", naming="start_year")
    assert cal.naming == "start_year"
    # With start-year naming, FY2025 ends 31 Jan 2026.
    assert label_period(cal, D("2026-01-31"), shape="annual").fiscal_label == "FY2025"


# ========================================================== fiscal <-> calendar quarter mapping
def test_calendar_quarters_map_exactly_for_a_march_june_september_december_year() -> None:
    overlaps = calendar_quarter_overlaps(_cal("MSFT"), 2026, 2)
    assert [(o.fiscal_label, o.days) for o in overlaps] == [("FY2026Q4", 91)]


def test_calendar_quarters_for_a_january_year_split_across_two_fiscal_quarters() -> None:
    """NVIDIA's calendar Q1 2025 is one month of fiscal Q4 and two of the next fiscal Q1: it does
    not equal either, and the mapping says so instead of picking one."""
    overlaps = calendar_quarter_overlaps(_cal("NVDA"), 2025, 1)
    assert [(o.fiscal_label, o.days) for o in overlaps] == [
        ("FY2025Q4", 31),
        ("FY2026Q1", 59),
    ]
    assert sum(o.days for o in overlaps) == 90


def test_calendar_quarter_must_be_one_to_four() -> None:
    with pytest.raises(DataQualityError):
        calendar_quarter_overlaps(_cal("MSFT"), 2026, 5)


# ================================================== as-of versus period of record, comparability
def test_a_stamp_says_whether_it_is_a_period_or_a_point_in_time() -> None:
    period = label_period(_cal("MSFT"), D("2026-06-30"), shape="quarter")
    record = TemporalStamp(period=period, filing_date=D("2026-07-29"))
    point = TemporalStamp(as_of=D("2026-10-05"))
    assert record.kind == "period_of_record"
    assert record.describes_until == D("2026-06-30")
    assert point.kind == "point_in_time"
    assert point.describes_until == D("2026-10-05")
    assert TemporalStamp().kind == "undated"
    assert TemporalStamp().describes_until is None
    assert "period of record" in record.text()
    assert "filed 2026-07-29" in record.text()
    assert point.text() == "as of 2026-10-05"
    assert TemporalStamp().text() == "undated"


def test_the_same_label_under_different_conventions_is_refused() -> None:
    nvidia = label_period(_cal("NVDA"), D("2026-04-26"), shape="quarter")  # FY2027Q1, Feb-Apr
    other = Period(
        start=D("2027-01-01"),
        end=D("2027-03-31"),
        fiscal_label="FY2027Q1",
        convention=FiscalConvention.CALENDAR_JAN_DEC,
    )
    result = compare_periods(nvidia, other)
    assert not result.comparable
    assert result.relation == "convention_mismatch"
    assert "different months" in (result.reason or "")


def test_an_annual_figure_is_not_comparable_with_a_quarterly_one() -> None:
    year = label_period(_cal("MSFT"), D("2026-06-30"), shape="annual")
    quarter = label_period(_cal("MSFT"), D("2026-06-30"), shape="quarter")
    result = compare_periods(year, quarter)
    assert not result.comparable
    assert result.relation == "shape_mismatch"
    assert result.time_aligned  # they end the same day, which is exactly the trap


def test_the_same_period_is_comparable_and_different_periods_are_not() -> None:
    q3 = label_period(_cal("MSFT"), D("2026-03-31"), shape="quarter")
    q4 = label_period(_cal("MSFT"), D("2026-06-30"), shape="quarter")
    assert compare_periods(q3, q3).comparable
    assert compare_periods(q3, q3).relation == "same_period"
    different = compare_periods(q3, q4)
    assert not different.comparable
    assert different.relation == "different_period"
    assert different.end_gap_days == 91
    assert not different.time_aligned


def test_periods_that_end_within_a_week_are_time_aligned_whatever_they_are_called() -> None:
    """Microsoft FY2026Q4 (30 Jun) and Apple FY2026Q3 (27 Jun) cover nearly the same weeks."""
    msft = label_period(_cal("MSFT"), D("2026-06-30"), shape="quarter")
    apple = label_period(_cal("AAPL"), D("2026-06-27"), shape="quarter")
    result = compare_periods(msft, apple)
    assert not result.comparable  # the labels differ...
    assert result.time_aligned  # ...but the calendar time does not
    assert result.end_gap_days == 3
    assert not compare_periods(msft, apple, tolerance_days=2).time_aligned


@pytest.mark.parametrize("offset", range(-6, 7))
def test_labels_are_stable_across_the_52_53_week_slack_around_a_month_end(offset: int) -> None:
    """Apple's fiscal year ends the last Saturday of September: 24-30 Sep, in practice. Any end
    within a week of 30 September is Q4 of that fiscal year, not of the next or the previous."""
    end = D("2025-09-30") + timedelta(days=offset)
    period = label_period(_cal("AAPL"), end, shape="quarter")
    assert period.fiscal_label == "FY2025Q4"


def test_a_52_53_week_rendering_is_compatible_with_the_month_based_one_for_the_same_quarter() -> (
    None
):
    """The transcript tool calls Apple's FY2026Q3 "fiscal_oct_sep" with month-end dates (30 June),
    financial_data_api calls it 52/53-week with the real date (27 June). They are the same quarter,
    and refusing to compare them would break every cross-source check on Apple."""
    exact = label_period(_cal("AAPL"), D("2026-06-27"), shape="quarter")
    month_based = Period(
        start=D("2026-04-01"),
        end=D("2026-06-30"),
        fiscal_label="FY2026Q3",
        convention=FiscalConvention.FISCAL_OCT_SEP,
    )
    result = compare_periods(exact, month_based)
    assert result.comparable
    assert result.relation == "same_period"
    # ...but not if the ends are further apart than the 52/53-week slack allows
    far = month_based.model_copy(update={"end": D("2026-07-30")})
    assert compare_periods(exact, far).relation == "convention_mismatch"
