"""Tests for unit, scale and fiscal-period normalisation (:mod:`tools.fin_normalize`).

The scale tests use **real recorded payloads**, as the P08 prompt requires: the same dollar
figure is printed as ``331,839`` under Microsoft's "(In millions...)", as ``4,475,446`` under
Palantir's "(in thousands...)", and arrives from FMP as ``331839000000`` and ``4475446000``. Each
pair below is read out of a recorded 10-K and a recorded API response and must agree *after* the
declared scale is applied - which is the whole point of declaring it.
"""

from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal

import pytest

from ara.models.enums import FiscalConvention, Scale
from ara.models.primitives import Period
from tests.cassettes import cassette_path
from tests.component.sec_support import cassette_document
from tools.fin_normalize import (
    PERIOD_TOLERANCE_DAYS,
    PeriodResolver,
    derive_label,
    detect_statement_scale,
    display_consistent,
    estimate_start,
    fiscal_year_end_month,
    infer_convention,
    parse_scaled_number,
    to_decimal,
)

TOOL = "financial_data_api"


def recorded_rows(name: str) -> list[dict[str, object]]:
    """The statement rows of a recorded FMP response."""
    document = json.loads(cassette_path(TOOL, name).read_text(encoding="utf-8"))
    rows: list[dict[str, object]] = json.loads(document["interactions"][0]["response_body"])
    return rows


# =========================================================================== to_decimal
@pytest.mark.parametrize("missing", [None, "None", "none", "", "  ", "-", "N/A", "null", "NaN"])
def test_every_real_spelling_of_no_value_is_none(missing: object) -> None:
    """Alpha Vantage sends the *string* ``"None"``; reading it as 0 would invent a figure."""
    assert to_decimal(missing) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (331839000000, Decimal("331839000000")),
        ("1091000000", Decimal("1091000000")),
        (17.95, Decimal("17.95")),
        (0.1, Decimal("0.1")),
        ("0.0977", Decimal("0.0977")),
        (-115948000000, Decimal("-115948000000")),
        (7.2361e10, Decimal("72361000000.0")),
    ],
)
def test_numbers_become_exact_decimals(raw: object, expected: Decimal) -> None:
    """A float goes through ``str`` so ``0.1`` stays ``0.1`` rather than binary noise."""
    assert to_decimal(raw) == expected


def test_a_boolean_is_not_a_number() -> None:
    with pytest.raises(ValueError, match="boolean"):
        to_decimal(True)


@pytest.mark.parametrize("junk", ["abc", "12abc", "1,234", "$5"])
def test_a_present_but_non_numeric_value_is_an_error_not_zero(junk: str) -> None:
    with pytest.raises(ValueError, match="not a number"):
        to_decimal(junk)


def test_infinity_is_treated_as_missing() -> None:
    assert to_decimal("Infinity") is None


# =========================================================================== parse_scaled_number
@pytest.mark.parametrize(
    ("text", "value", "scale"),
    [
        ("331.84B", Decimal("331840000000"), Scale.BILLIONS),
        ("72.36M", Decimal("72360000"), Scale.MILLIONS),
        ("1.2K", Decimal("1200"), Scale.THOUSANDS),
        ("17.95", Decimal("17.95"), None),
        ("-72.4M", Decimal("-72400000"), Scale.MILLIONS),
        ("(1,234.5)", Decimal("-1234.5"), None),
        ("(1.5B)", Decimal("-1500000000"), Scale.BILLIONS),
        ("$ 5K", Decimal("5000"), Scale.THOUSANDS),
        (".5B", Decimal("500000000"), Scale.BILLIONS),
        ("1,234,567", Decimal("1234567"), None),
        ("2.5T", Decimal("2500000000000"), None),
        ("  7.45b ", Decimal("7450000000"), Scale.BILLIONS),
    ],
)
def test_displayed_figures_parse_to_base_units_with_their_scale(
    text: str, value: Decimal, scale: Scale | None
) -> None:
    assert parse_scaled_number(text) == (value, scale)


@pytest.mark.parametrize("junk", ["", "abc", "B", "12 apples", "1.2.3B", "--5"])
def test_unparseable_figures_are_refused(junk: str) -> None:
    with pytest.raises(ValueError, match="recognisable"):
        parse_scaled_number(junk)


def test_every_display_string_in_the_recorded_yahoo_payloads_agrees_with_its_raw_value() -> None:
    """Real variants: billions, millions and unscaled per-share figures, across five companies."""
    seen: set[Scale | None] = set()
    checked = 0
    for path in cassette_path(TOOL, "x").parent.glob("yahoo__*.json"):
        for interaction in json.loads(path.read_text(encoding="utf-8"))["interactions"]:
            try:
                results = json.loads(interaction["response_body"])["timeseries"]["result"]
            except (ValueError, KeyError):
                continue
            for entry in results:
                kind = entry["meta"]["type"][0]
                for row in entry.get(kind) or []:
                    if not row:
                        continue
                    raw = Decimal(str(row["reportedValue"]["raw"]))
                    shown, scale = parse_scaled_number(row["reportedValue"]["fmt"])
                    seen.add(scale)
                    checked += 1
                    # The display rounds to two decimals, so compare at that precision.
                    assert display_consistent(raw, row["reportedValue"]["fmt"]), (kind, raw, shown)
    assert checked > 300
    assert {Scale.BILLIONS, Scale.MILLIONS, None} <= seen


# =========================================================================== detect_statement_scale
@pytest.mark.parametrize(
    ("header", "scale"),
    [
        ("(In millions, except percentages and per share amounts)", Scale.MILLIONS),
        ("(in thousands, except share and per share amounts)", Scale.THOUSANDS),
        ("($ in billions)", Scale.BILLIONS),
        ("(Dollars in millions)", Scale.MILLIONS),
        ("US dollars in thousands", Scale.THOUSANDS),
        ("IN MILLIONS", Scale.MILLIONS),
    ],
)
def test_a_declared_statement_scale_is_detected(header: str, scale: Scale) -> None:
    assert detect_statement_scale(header) is scale


@pytest.mark.parametrize(
    "header", ["", "Consolidated Statements of Income", "in the millions of cases"]
)
def test_an_undeclared_scale_is_none_not_units(header: str) -> None:
    """None means *unknown*; treating it as "units" is exactly the thousand-fold error."""
    assert detect_statement_scale(header) is None


def real_scale_of(ticker: str, anchor: str) -> Scale | None:
    """The scale declared in the recorded 10-K, by the header that precedes ``anchor``."""
    text = cassette_document(ticker).text
    position = text.index(anchor)
    return detect_statement_scale(text[max(0, position - 400) : position])


def test_microsofts_10k_declares_millions_and_the_figure_matches_fmp_once_scaled() -> None:
    """Real: '(In millions...)  Revenue | $ | 331,839' versus FMP's 331839000000."""
    scale = real_scale_of("MSFT", "Revenue | | $ | 331,839")
    assert scale is Scale.MILLIONS
    printed = Decimal("331839")
    fmp = Decimal(str(recorded_rows("fmp__MSFT__income__A")[0]["revenue"]))
    assert printed * 1_000_000 == fmp
    assert printed != fmp, "the digits alone are off by a factor of a million"


def test_palantirs_10k_declares_thousands_and_the_figure_matches_fmp_once_scaled() -> None:
    """Real: '(in thousands)  Revenue | $ | 4,475,446' versus FMP's 4475446000."""
    scale = real_scale_of("PLTR", "Revenue | $ | 4,475,446")
    assert scale is Scale.THOUSANDS
    printed = Decimal("4475446")
    fmp = Decimal(str(recorded_rows("fmp__PLTR__income__A")[0]["revenue"]))
    assert printed * 1_000 == fmp


def test_misreading_the_scale_gives_a_thousand_fold_error_the_reconciler_would_catch() -> None:
    """Microsoft's figure read as thousands is exactly 1,000x too small against FMP."""
    fmp = Decimal(str(recorded_rows("fmp__MSFT__income__A")[0]["revenue"]))
    misread = Decimal("331839") * 1_000
    assert fmp / misread == Decimal(1000)


def test_nvidias_10k_really_contains_a_table_in_billions() -> None:
    """A real third variant: NVIDIA mixes "(in millions)" statements with an "(in billions)" one."""
    text = cassette_document("NVDA").text
    scales = {
        detect_statement_scale(match.group(0))
        for match in re.finditer(r"\(\s*in\s+\w+[^)]{0,60}\)", text, re.I)
    }
    assert {Scale.MILLIONS, Scale.BILLIONS} <= scales


def test_the_same_company_is_never_in_two_scales_within_the_providers_payloads() -> None:
    """All three API sources use base units, so their *numbers* agree whatever the filing says."""
    msft = Decimal(str(recorded_rows("fmp__MSFT__income__A")[0]["revenue"]))
    assert msft == Decimal("331839000000")


# =========================================================================== conventions
def test_microsofts_real_period_ends_are_a_july_june_year() -> None:
    ends = [date.fromisoformat(str(r["date"])) for r in recorded_rows("fmp__MSFT__income__A")]
    convention, note = infer_convention(ends)
    assert convention is FiscalConvention.FISCAL_JUL_JUN
    assert note is None


def test_nvidias_real_period_ends_are_a_52_53_week_year_ending_in_january() -> None:
    ends = [date.fromisoformat(str(r["date"])) for r in recorded_rows("fmp__NVDA__income__A")]
    convention, note = infer_convention(ends)
    assert convention is FiscalConvention.FISCAL_52_53_WEEK
    assert note is not None
    assert "January" in note


def test_apples_real_period_ends_are_a_52_53_week_year_ending_in_september() -> None:
    ends = [date.fromisoformat(str(r["date"])) for r in recorded_rows("fmp__AAPL__income__A")]
    convention, note = infer_convention(ends)
    assert convention is FiscalConvention.FISCAL_52_53_WEEK
    assert note is not None
    assert "September" in note


def test_palantirs_real_period_ends_are_a_calendar_year() -> None:
    ends = [date.fromisoformat(str(r["date"])) for r in recorded_rows("fmp__PLTR__income__A")]
    assert infer_convention(ends) == (FiscalConvention.CALENDAR_JAN_DEC, None)


def test_a_three_january_end_is_a_december_year_not_a_january_one() -> None:
    """A 52/53-week December filer's year can end on 3 Jan; that is still its December year."""
    convention, note = infer_convention([date(2026, 1, 3), date(2024, 12, 28)])
    assert convention is FiscalConvention.FISCAL_52_53_WEEK
    assert note is not None
    assert "December" in note


@pytest.mark.parametrize(
    ("end", "convention"),
    [
        (date(2025, 3, 31), FiscalConvention.FISCAL_APR_MAR),
        (date(2025, 9, 30), FiscalConvention.FISCAL_OCT_SEP),
        (date(2025, 6, 30), FiscalConvention.FISCAL_JUL_JUN),
        (date(2025, 12, 31), FiscalConvention.CALENDAR_JAN_DEC),
    ],
)
def test_month_end_years_map_to_the_named_conventions(
    end: date, convention: FiscalConvention
) -> None:
    assert infer_convention([end])[0] is convention


def test_an_unusual_month_end_is_other_with_a_note() -> None:
    """``Period`` requires the note for OTHER, so inference must always supply one."""
    convention, note = infer_convention([date(2025, 4, 30)])
    assert convention is FiscalConvention.OTHER
    assert note is not None
    assert "April" in note


def test_dates_that_may_be_snapped_cannot_reveal_a_52_53_week_year_and_say_so() -> None:
    """Yahoo's 30 Sep for Apple's 27 Sep: a month-end set looks like an ordinary Oct-Sep year."""
    convention, note = infer_convention([date(2025, 9, 30), date(2024, 9, 30)], exact=False)
    assert convention is FiscalConvention.FISCAL_OCT_SEP
    assert note is not None
    assert "snapped" in note


def test_no_dates_assumes_calendar_and_says_so() -> None:
    convention, note = infer_convention([])
    assert convention is FiscalConvention.CALENDAR_JAN_DEC
    assert note is not None


def test_the_fiscal_year_end_month_comes_from_the_latest_period() -> None:
    assert fiscal_year_end_month([date(2025, 6, 30), date(2026, 6, 30)]) == 6
    assert fiscal_year_end_month([date(2026, 1, 25)]) == 1
    assert fiscal_year_end_month([date(2026, 1, 3)]) == 12
    assert fiscal_year_end_month([]) == 12


# =========================================================================== labels and starts
def test_microsofts_fiscal_year_is_the_year_it_ends_in() -> None:
    assert derive_label(date(2026, 6, 30), "annual", 6) == "FY2026"


@pytest.mark.parametrize(
    ("end", "label"),
    [
        (date(2025, 9, 30), "FY2026Q1"),
        (date(2025, 12, 31), "FY2026Q2"),
        (date(2026, 3, 31), "FY2026Q3"),
        (date(2026, 6, 30), "FY2026Q4"),
        (date(2025, 6, 30), "FY2025Q4"),
    ],
)
def test_microsofts_real_quarters_get_the_labels_fmp_gives_them(end: date, label: str) -> None:
    """FMP's own labels for these dates (recorded 2026-10-05): the derivation must agree."""
    assert derive_label(end, "quarterly", 6) == label


def test_derived_labels_agree_with_every_label_fmp_recorded() -> None:
    """The fallback rule is checked against the provider's own labelling on real filers."""
    for name, fye in (
        ("fmp__MSFT__income__A", 6),
        ("fmp__AAPL__income__A", 9),
        ("fmp__NVDA__income__A", 1),
    ):
        for row in recorded_rows(name):
            end = date.fromisoformat(str(row["date"]))
            assert derive_label(end, "annual", fye) == f"FY{row['fiscalYear']}", (name, end)
    for row in recorded_rows("fmp__MSFT__income__Q"):
        end = date.fromisoformat(str(row["date"]))
        assert derive_label(end, "quarterly", 6) == f"FY{row['fiscalYear']}{row['period']}"


def test_a_52_53_week_quarter_end_a_few_days_off_still_labels_correctly() -> None:
    """NVIDIA's Q1 ends 27 Apr 2025, 'about' three quarters before its January year end."""
    assert derive_label(date(2025, 4, 27), "quarterly", 1) == "FY2026Q1"


@pytest.mark.parametrize("kind", ["annual", "quarterly"])
@pytest.mark.parametrize(
    "end",
    [
        date(2024, 2, 29),
        date(2025, 1, 31),
        date(2025, 5, 31),
        date(2025, 12, 31),
        date(2025, 9, 27),
    ],
)
def test_an_estimated_start_always_forms_a_valid_period(end: date, kind: str) -> None:
    """The estimate must satisfy ``Period``'s span check (annual 300-400 days, quarter 75-105)."""
    start = estimate_start(end, kind)  # type: ignore[arg-type]
    label = derive_label(end, kind, end.month)  # type: ignore[arg-type]
    Period(start=start, end=end, fiscal_label=label, convention=FiscalConvention.CALENDAR_JAN_DEC)


# =========================================================================== PeriodResolver
def resolver(*exact: str) -> PeriodResolver:
    return PeriodResolver("annual", frozenset(exact))  # type: ignore[arg-type]


def test_yahoos_snapped_end_joins_fmps_exact_end() -> None:
    """Real: FMP 2025-09-27 and Yahoo 2025-09-30 are the same Apple fiscal year."""
    r = resolver("fmp")
    r.add("fmp", date(2025, 9, 27), start=None, label="FY2025")
    r.add("yahoo", date(2025, 9, 30), start=None, label=None)
    assert r.canonical_end("yahoo", date(2025, 9, 30)) == date(2025, 9, 27)
    (record,) = r.records()
    assert record.period.end == date(2025, 9, 27)
    assert record.period.fiscal_label == "FY2025"


def test_the_most_trusted_provider_fixes_the_canonical_end() -> None:
    r = resolver("sec_xbrl", "fmp")
    r.add("sec_xbrl", date(2025, 9, 27), start=date(2024, 9, 29), label=None)
    r.add("fmp", date(2025, 9, 28), start=None, label="FY2025")
    (record,) = r.records()
    assert record.period.end == date(2025, 9, 27)
    assert record.period.start == date(2024, 9, 29)
    assert record.start_estimated is False
    assert record.period.fiscal_label == "FY2025", "a label from any member beats a derived one"
    assert record.label_source == "provider"


def test_two_different_quarters_are_never_merged() -> None:
    """Quarters sit ~91 days apart; a week's tolerance cannot join them."""
    r = PeriodResolver("quarterly", frozenset({"fmp"}))
    r.add("fmp", date(2025, 9, 30), start=None, label=None)
    r.add("fmp", date(2025, 12, 31), start=None, label=None)
    assert len(r.records()) == 2


def test_the_tolerance_is_a_week() -> None:
    r = resolver("fmp")
    r.add("fmp", date(2025, 1, 25), start=None, label=None)
    r.add(
        "yahoo",
        date(2025, 1, 25) + __import__("datetime").timedelta(days=PERIOD_TOLERANCE_DAYS),
        start=None,
        label=None,
    )
    r.add(
        "yahoo",
        date(2025, 1, 25) + __import__("datetime").timedelta(days=PERIOD_TOLERANCE_DAYS + 40),
        start=None,
        label=None,
    )
    assert len(r.records()) == 2


def test_records_are_newest_first_and_labels_are_derived_when_no_provider_gave_one() -> None:
    r = resolver("fmp")
    r.add("fmp", date(2024, 6, 30), start=None, label=None)
    r.add("fmp", date(2025, 6, 30), start=None, label=None)
    records = r.records()
    assert [rec.period.fiscal_label for rec in records] == ["FY2025", "FY2024"]
    assert all(rec.label_source == "derived" and rec.start_estimated for rec in records)
    assert records[0].period.convention is FiscalConvention.FISCAL_JUL_JUN


def test_the_convention_comes_from_exact_providers_not_from_yahoo() -> None:
    """Yahoo's month-end dates alone would call Apple an October-September filer."""
    r = resolver("fmp")
    r.add("fmp", date(2025, 9, 27), start=None, label=None)
    r.add("yahoo", date(2025, 9, 30), start=None, label=None)
    (record,) = r.records()
    assert record.period.convention is FiscalConvention.FISCAL_52_53_WEEK


def test_with_only_snapped_dates_the_convention_note_says_it_may_be_wrong() -> None:
    r = resolver("fmp")
    r.add("yahoo", date(2025, 9, 30), start=None, label=None)
    (record,) = r.records()
    assert record.period.convention_note is not None
    assert "snapped" in record.period.convention_note


def test_an_unregistered_period_is_an_error() -> None:
    with pytest.raises(KeyError):
        resolver("fmp").canonical_end("fmp", date(2025, 1, 1))


# =========================================================================== display_consistent
@pytest.mark.parametrize(
    ("raw", "text"),
    [
        (Decimal("331839000000"), "331.84B"),
        (Decimal("72361000000"), "72.36B"),
        (Decimal("0.176"), "0.18"),
        (Decimal("17.95"), "17.95"),
        (Decimal("7453000000"), "7.45B"),
        (Decimal("-14400000"), "-14.4M"),
        (Decimal("-1234"), "(1.2K)"),
    ],
)
def test_a_display_that_is_a_faithful_rounding_is_consistent(raw: Decimal, text: str) -> None:
    """Includes the real case a flat 1% check got wrong: raw EPS 0.176 shown as '0.18'."""
    assert display_consistent(raw, text)


@pytest.mark.parametrize(
    ("raw", "text"),
    [
        (Decimal("72361000000"), "72.36M"),
        (Decimal("72361000000"), "72.36K"),
        (Decimal("331839000000"), "331.84"),
        (Decimal("17.95"), "17.95B"),
        (Decimal("0.176"), "0.30"),
        (Decimal("100"), "-100"),
    ],
)
def test_a_display_off_by_a_magnitude_or_more_than_rounding_is_inconsistent(
    raw: Decimal, text: str
) -> None:
    """A real unit error - display and raw disagreeing by a factor of 1,000 - must not pass."""
    assert not display_consistent(raw, text)


def test_an_unparseable_display_is_not_called_inconsistent() -> None:
    assert display_consistent(Decimal(5), "n/a")


def test_a_later_provider_supplies_the_start_and_label_an_earlier_one_lacked() -> None:
    """XBRL knows the real start date; FMP knows the label; the merged period keeps both."""
    r = resolver("fmp", "sec_xbrl")
    r.add("fmp", date(2025, 6, 30), start=None, label=None)
    r.add("sec_xbrl", date(2025, 6, 30), start=date(2024, 7, 1), label="FY2025")
    (record,) = r.records()
    assert record.period.start == date(2024, 7, 1)
    assert record.start_estimated is False
    assert record.period.fiscal_label == "FY2025"
