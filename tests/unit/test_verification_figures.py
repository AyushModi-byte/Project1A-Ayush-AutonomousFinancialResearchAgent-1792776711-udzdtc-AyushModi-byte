"""Figure extraction, rendering and comparison (P31): what counts as a number in a sentence."""

from __future__ import annotations

from decimal import Decimal

import pytest

from ara.models.enums import Scale, Unit
from ara.models.primitives import Quantity
from verification.compare import Relation, agrees, digits_match, relate, within_pct
from verification.config import NumericConfig
from verification.figures import (
    Figure,
    canonical_of_quantity,
    extract_figures,
    family_of,
    render_like,
)

CFG = NumericConfig(
    tolerance_pct=Decimal(1),
    max_rounding_tolerance_pct=Decimal(5),
    recompute_tolerance_pct=Decimal("0.1"),
    bare_number_floor=1000,
)


def figures(text: str) -> list[Figure]:
    return extract_figures(text, bare_floor=1000)


@pytest.mark.parametrize(
    ("text", "canonical", "unit", "scale"),
    [
        ("revenue of $61.9 billion", "61900000000", Unit.CURRENCY, Scale.BILLIONS),
        ("revenue of $61,858 million", "61858000000", Unit.CURRENCY, Scale.MILLIONS),
        ("revenue of US$2.5bn", "2500000000", Unit.CURRENCY, Scale.BILLIONS),
        ("$1.2 trillion market cap", "1200000000000", Unit.CURRENCY, Scale.BILLIONS),
        ("margin of 12.5%", "12.5", Unit.PERCENT, Scale.UNITS),
        ("margin of 12.5 percent", "12.5", Unit.PERCENT, Scale.UNITS),
        ("up 150 bps", "1.5", Unit.BASIS_POINTS, Scale.UNITS),
        ("EPS of $2.45 per share", "2.45", Unit.PER_SHARE, Scale.UNITS),
        ("a loss of -$3.2 million", "-3200000", Unit.CURRENCY, Scale.MILLIONS),
        ("7,500 employees", "7500", None, Scale.UNITS),
    ],
)
def test_a_figure_is_read_with_its_unit_and_scale(
    text: str, canonical: str, unit: Unit | None, scale: Scale
) -> None:
    (figure,) = figures(text)
    assert figure.canonical == Decimal(canonical)
    assert figure.unit is unit
    assert figure.scale is scale


@pytest.mark.parametrize(
    "text",
    [
        "In FY2024Q3 the company",
        "its 10-K and 10-Q filings",
        "see [E12] and [C3]",
        "as of 2024-03-31",
        "in 2023 and 2024",
        "Item 1A has 3 parts",
        "fiscal year 2023",
        "a 52-week period",
        "S&P 500 member",
    ],
)
def test_years_labels_dates_filing_types_and_markers_are_not_figures(text: str) -> None:
    assert figures(text) == []


def test_a_small_plain_integer_is_not_a_figure_but_a_decimal_always_is() -> None:
    assert figures("it has 3 segments") == []
    assert [f.canonical for f in figures("a ratio of 1.5")] == [Decimal("1.5")]


def test_the_halfwidth_is_half_a_unit_of_the_last_written_digit() -> None:
    (figure,) = figures("$1.2 billion")
    assert figure.halfwidth == Decimal("50000000")
    (pct,) = figures("12.5%")
    assert pct.halfwidth == Decimal("0.05")


def test_figures_are_returned_in_order_with_their_positions() -> None:
    text = "Revenue rose 10.1% to $61.9 billion."
    first, second = figures(text)
    assert (first.raw.strip(), second.raw.strip()) == ("10.1%", "$61.9 billion")
    assert text[first.start : first.end] == first.raw


def test_render_like_keeps_the_style_of_the_original_token() -> None:
    (money,) = figures("$52.0 billion")
    assert render_like(money, Decimal("61858000000")) == "$61.9 billion"
    (grouped,) = figures("$52,000 million")
    assert render_like(grouped, Decimal("61858000000")) == "$61,858 million"
    (pct,) = figures("25.0%")
    assert render_like(pct, Decimal("10.09")) == "10.1%"


def test_render_like_with_rescale_repairs_the_scale_word() -> None:
    (million,) = figures("$61.9 million")
    assert render_like(million, Decimal("61858000000"), rescale=True) == "$61.9 billion"
    (trillion,) = figures("$61.9 trillion")
    assert render_like(trillion, Decimal("61858000000"), rescale=True) == "$61.9 billion"
    (short,) = figures("$61.9M")
    assert render_like(short, Decimal("61858000000"), rescale=True) == "$61.9B"


def test_the_families_separate_amounts_percentages_per_share_and_counts() -> None:
    assert family_of(Unit.CURRENCY) == "money"
    assert family_of(Unit.RATIO) == family_of(Unit.PERCENT) == family_of(Unit.BASIS_POINTS)
    assert family_of(Unit.PER_SHARE) == "per_share"
    assert family_of(Unit.SHARES) == family_of(Unit.COUNT) == "count"


def test_a_ratio_is_compared_as_percentage_points() -> None:
    ratio = Quantity(value=Decimal("0.125"), unit=Unit.RATIO)
    assert canonical_of_quantity(ratio) == Decimal("12.5")
    bps = Quantity(value=Decimal(150), unit=Unit.BASIS_POINTS)
    assert canonical_of_quantity(bps) == Decimal("1.5")


# ---------------------------------------------------------------------------- comparison
def test_agreement_is_within_one_percent_widened_to_the_claims_rounding() -> None:
    target = Decimal("61858000000")
    assert agrees(Decimal("61900000000"), target, Decimal("50000000"), CFG)
    assert not agrees(Decimal("62600000000"), target, Decimal("50000000"), CFG)
    # "about $2 billion" is precise to half a billion, but never beyond the 5 % ceiling
    assert not agrees(Decimal("2000000000"), Decimal("2400000000"), Decimal("500000000"), CFG)


def test_zero_agrees_only_with_zero() -> None:
    assert agrees(Decimal(0), Decimal(0), Decimal(0), CFG)
    assert not agrees(Decimal(1), Decimal(0), Decimal(0), CFG)


@pytest.mark.parametrize(
    ("claimed", "claimed_family", "target_family", "expected"),
    [
        ("61858000000", "money", "money", Relation.MATCH),
        ("61858000", "money", "money", Relation.SCALE_SLIP),
        ("61858000000000", "money", "money", Relation.SCALE_SLIP),
        ("-61858000000", "money", "money", Relation.SIGN),
        ("61858000000", "percent", "money", Relation.UNIT),
        ("1", "money", "money", Relation.OFF),
        ("61858000000", None, "money", Relation.MATCH),
    ],
)
def test_a_mismatch_is_named_when_its_cause_is_mechanical(
    claimed: str, claimed_family: str | None, target_family: str, expected: Relation
) -> None:
    got = relate(
        Decimal(claimed), Decimal(0), claimed_family, Decimal("61858000000"), target_family, CFG
    )
    assert got is expected


def test_digits_match_ignores_powers_of_ten_only() -> None:
    assert digits_match(Decimal("5200"), Decimal("5.2"), CFG)
    assert digits_match(Decimal("0.0052"), Decimal("5.2"), CFG)
    assert not digits_match(Decimal("5300"), Decimal("5.2"), CFG)
    assert digits_match(Decimal(0), Decimal(0), CFG)
    assert not digits_match(Decimal(0), Decimal(1), CFG)


def test_within_pct_is_exact_at_zero() -> None:
    assert within_pct(Decimal("100.05"), Decimal(100), Decimal("0.1"))
    assert not within_pct(Decimal("101"), Decimal(100), Decimal("0.1"))
    assert not within_pct(Decimal(1), Decimal(0), Decimal("0.1"))
