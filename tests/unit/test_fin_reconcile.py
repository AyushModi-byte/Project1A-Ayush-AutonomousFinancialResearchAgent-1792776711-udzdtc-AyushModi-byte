"""Tests for cross-provider reconciliation (:mod:`tools.fin_reconcile`).

Thresholds are the audited ones (PRD section 35: 1% conflict, ledger A-27: 5% flag), and each
boundary is tested on both sides. The three misleading raw percentages - scale, sign, definition -
each have a case built from the real payloads that exhibit them.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from ara.models.enums import Scale, Unit
from ara.models.primitives import Quantity
from tools.fin_models import DataPoint, ProviderName
from tools.fin_reconcile import (
    FLAG_TOLERANCE,
    MATCH_TOLERANCE,
    classify_pair,
    reconcile,
)

END = date(2026, 6, 30)


def point(
    provider: ProviderName,
    value: str,
    *,
    metric: str = "Revenue",
    end: date = END,
    unit: Unit = Unit.CURRENCY,
    gaap: bool | None = True,
    derived: bool = False,
) -> DataPoint:
    return DataPoint(
        metric=metric,
        quantity=Quantity(
            value=Decimal(value),
            unit=unit,
            scale=Scale.UNITS,
            currency="USD" if unit in {Unit.CURRENCY, Unit.PER_SHARE} else None,
        ),
        period_end=end,
        fiscal_label=f"FY{end.year}",
        provider=provider,
        source_field="field",
        gaap=gaap,
        derived=derived,
    )


def one(*points: DataPoint):  # type: ignore[no-untyped-def]
    (row,) = reconcile(list(points))
    return row


def test_the_thresholds_are_the_audited_ones() -> None:
    assert Decimal("0.01") == MATCH_TOLERANCE, "PRD section 35"
    assert Decimal("0.05") == FLAG_TOLERANCE, "ledger row A-27"


# =========================================================================== the math
def test_identical_values_match_with_zero_difference() -> None:
    row = one(point("fmp", "331839000000"), point("sec_xbrl", "331839000000"))
    assert row.status == "match"
    assert row.max_diff_pct == Decimal(0)


@pytest.mark.parametrize(
    ("other", "status", "pct"),
    [
        ("1010", "match", "1.0000"),  # exactly the 1% tolerance still matches
        ("1011", "minor", "1.1000"),
        ("1050", "minor", "5.0000"),  # exactly the 5% flag threshold is not yet flagged
        ("1051", "flagged", "5.1000"),
        ("900", "flagged", "10.0000"),
        ("1075", "flagged", "7.5000"),
    ],
)
def test_the_boundaries_sit_on_the_audited_thresholds(other: str, status: str, pct: str) -> None:
    """Percentages are relative to the *reference* (the lower tier number), in exact Decimal."""
    row = one(point("sec_xbrl", "1000"), point("fmp", other))
    assert (row.status, str(row.max_diff_pct)) == (status, pct)


def test_the_difference_is_measured_against_the_reference_not_the_other_value() -> None:
    """100 vs 110: 10% of the reference (100), not 9.09% of the other."""
    row = one(point("sec_xbrl", "100"), point("fmp", "110"))
    assert row.max_diff_pct == Decimal("10.0000")
    flipped = one(point("sec_xbrl", "110"), point("fmp", "100"))
    assert flipped.max_diff_pct == Decimal("9.0909")


def test_the_reference_is_the_most_trusted_provider_present() -> None:
    row = one(point("yahoo", "100"), point("fmp", "100"), point("sec_xbrl", "100"))
    assert row.reference_provider == "sec_xbrl"
    row = one(point("yahoo", "100"), point("fmp", "100"))
    assert row.reference_provider == "fmp", "same tier: lower priority number wins"


def test_the_worst_pair_decides_the_overall_status() -> None:
    row = one(point("sec_xbrl", "1000"), point("fmp", "1005"), point("yahoo", "1200"))
    assert row.status == "flagged"
    assert row.max_diff_pct == Decimal("20.0000")
    assert [v.provider for v in row.values] == ["sec_xbrl", "fmp", "yahoo"]


def test_values_are_listed_not_averaged() -> None:
    row = one(point("sec_xbrl", "100"), point("fmp", "103"))
    assert [(v.provider, v.value) for v in row.values] == [
        ("sec_xbrl", Decimal(100)),
        ("fmp", Decimal(103)),
    ]


def test_a_zero_reference_with_a_nonzero_value_is_flagged_with_no_percentage() -> None:
    """A relative difference against zero is undefined; it must not become a division error."""
    row = one(point("sec_xbrl", "0"), point("fmp", "5"))
    assert row.status == "flagged"
    assert row.max_diff_pct is None


def test_two_zeros_match() -> None:
    assert one(point("sec_xbrl", "0"), point("fmp", "0")).status == "match"


def test_a_zero_against_a_nonzero_reference_is_a_full_disagreement() -> None:
    row = one(point("sec_xbrl", "100"), point("fmp", "0"))
    assert row.status == "flagged"
    assert row.max_diff_pct == Decimal("100.0000")


# =========================================================================== scale and sign
@pytest.mark.parametrize("factor", ["1000", "1000000", "1000000000", "0.001", "0.000001"])
def test_a_power_of_a_thousand_apart_is_a_scale_error_not_a_dispute(factor: str) -> None:
    """Real: MSFT revenue read as thousands is exactly 1,000x off - one number in two units."""
    value = Decimal("331839000000") * Decimal(factor)
    row = one(point("fmp", "331839000000"), point("yahoo", str(value)))
    assert row.status == "scale_mismatch"
    assert row.note is not None
    assert "power of 1,000" in row.note


def test_the_misread_thousands_scale_from_the_real_filing_is_caught() -> None:
    """MSFT's 10-K prints 331,839 'in millions'; FMP says 331839000000. Read as thousands: 1000x."""
    row = one(point("fmp", "331839000000"), point("sec_xbrl", str(331839 * 1000)))
    assert row.status == "scale_mismatch"


def test_a_difference_that_is_nearly_but_not_a_power_of_a_thousand_is_just_flagged() -> None:
    row = one(point("fmp", "1000"), point("yahoo", "1500"))
    assert row.status == "flagged"


def test_percent_and_fraction_a_factor_of_100_apart_are_a_scale_error_for_ratios_only() -> None:
    """Real: FMP publishes dividendYield 0.0071 and dividendYieldPercentage 0.71 in one payload."""
    ratio = one(
        point("fmp", "0.0071", metric="DividendYield", unit=Unit.RATIO),
        point("yahoo", "0.71", metric="DividendYield", unit=Unit.RATIO),
    )
    assert ratio.status == "scale_mismatch"
    money = one(point("fmp", "71"), point("yahoo", "7100"))
    assert money.status == "flagged", "a factor of 100 is a scale error only for ratio-like units"


def test_equal_magnitude_opposite_sign_is_a_sign_convention_not_a_200_percent_dispute() -> None:
    """Real: FMP reports capex as -115.9B where XBRL reports +115.9B."""
    row = one(
        point("sec_xbrl", "115948000000", metric="CapitalExpenditure"),
        point("fmp", "-115948000000", metric="CapitalExpenditure"),
    )
    assert row.status == "sign_mismatch"
    assert row.note is not None
    assert "sign" in row.note


def test_opposite_signs_of_different_magnitude_are_an_ordinary_flagged_difference() -> None:
    row = one(point("sec_xbrl", "100"), point("fmp", "-60"))
    assert row.status == "flagged"


# =========================================================================== definitions
def test_a_provider_defined_metric_that_differs_is_not_comparable_rather_than_flagged() -> None:
    """Real: FMP and Yahoo's EBITDA differ by 2.9% for MSFT FY2025 - different definitions."""
    row = one(
        point("fmp", "160165000000", metric="EBITDA", gaap=False),
        point("yahoo", "155445000000", metric="EBITDA", gaap=False),
    )
    assert row.status == "not_comparable"
    assert row.max_diff_pct == Decimal("2.9470")
    assert row.note is not None
    assert "define" in row.note


def test_a_provider_defined_metric_that_agrees_still_matches() -> None:
    row = one(
        point("fmp", "100", metric="EBITDA", gaap=False),
        point("yahoo", "100.5", metric="EBITDA", gaap=False),
    )
    assert row.status == "match"


def test_a_derived_ratio_is_comparable_with_a_reported_one() -> None:
    """A margin ARA-1 computed and FMP's own use the same definition, so they are compared."""
    row = one(
        point("fmp", "0.4698", metric="GrossMargin", unit=Unit.RATIO, gaap=None),
        point("sec_xbrl", "0.4701", metric="GrossMargin", unit=Unit.RATIO, gaap=None, derived=True),
    )
    assert row.status == "match"


# =========================================================================== grouping
def test_a_metric_from_one_provider_alone_produces_no_row() -> None:
    """Missing-period pairs are not conflicts (PRD section 35)."""
    assert reconcile([point("fmp", "100")]) == ()


def test_only_the_periods_two_providers_share_are_compared() -> None:
    rows = reconcile(
        [
            point("fmp", "100", end=date(2026, 6, 30)),
            point("fmp", "90", end=date(2025, 6, 30)),
            point("yahoo", "100", end=date(2026, 6, 30)),
        ]
    )
    assert [r.period_end for r in rows] == [date(2026, 6, 30)]


def test_metrics_are_compared_independently() -> None:
    rows = reconcile(
        [
            point("fmp", "100", metric="Revenue"),
            point("yahoo", "100", metric="Revenue"),
            point("fmp", "50", metric="NetIncome"),
            point("yahoo", "80", metric="NetIncome"),
        ]
    )
    assert {r.metric: r.status for r in rows} == {"Revenue": "match", "NetIncome": "flagged"}


def test_rows_are_ordered_newest_period_first_then_by_metric() -> None:
    rows = reconcile(
        [
            point(p, "1", metric=m, end=e)
            for p in ("fmp", "yahoo")
            for m in ("NetIncome", "Revenue")
            for e in (date(2025, 6, 30), date(2026, 6, 30))
        ]
    )
    assert [(r.period_end.year, r.metric) for r in rows] == [
        (2026, "NetIncome"),
        (2026, "Revenue"),
        (2025, "NetIncome"),
        (2025, "Revenue"),
    ]


def test_an_empty_input_reconciles_to_nothing() -> None:
    assert reconcile([]) == ()


@pytest.mark.parametrize(
    ("value", "reference", "unit", "expected"),
    [
        ("100", "100", Unit.CURRENCY, "match"),
        ("100.4", "100", Unit.CURRENCY, "match"),
        ("103", "100", Unit.CURRENCY, "minor"),
        ("120", "100", Unit.CURRENCY, "flagged"),
    ],
)
def test_classify_pair_is_usable_on_its_own(
    value: str, reference: str, unit: Unit, expected: str
) -> None:
    assert classify_pair(Decimal(value), Decimal(reference), unit=unit)[0] == expected
