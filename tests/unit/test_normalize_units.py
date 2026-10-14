"""Scale, percent versus basis points, currency and the canonical form (P27; source A4.2).

The scale-ambiguity tests are the point of this file: "391,035" is thousands, millions or billions
depending on a header that may not be there, and the code must settle it from evidence or refuse.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ara.errors import DataQualityError
from ara.models.enums import Scale, Unit
from ara.models.primitives import Quantity
from synthesis.normalize.unit import (
    FxRate,
    ScaleResolution,
    canonical_quantity,
    convert_currency,
    detect_statement_scale,
    find_amounts,
    fx_note,
    parse_amount,
    resolve_scale,
    to_quantity,
)

D = Decimal


# ===================================================================================== parsing
@pytest.mark.parametrize(
    ("text", "value", "kind", "multiplier", "currency"),
    [
        ("$391.0 billion", D("391.0"), "currency", 10**9, "USD"),
        ("$391.0B", D("391.0"), "currency", 10**9, "USD"),
        ("$1.2bn", D("1.2"), "currency", 10**9, "USD"),
        ("€1.2bn", D("1.2"), "currency", 10**9, "EUR"),
        ("£3 million", D("3"), "currency", 10**6, "GBP"),
        ("USD 5 billion", D("5"), "currency", 10**9, "USD"),
        ("5 billion EUR", D("5"), "currency", 10**9, "EUR"),
        ("$2.5 trillion", D("2.5"), "currency", 10**12, "USD"),
        ("-$3.2 million", D("-3.2"), "currency", 10**6, "USD"),
        ("$(1.2) million", D("-1.2"), "currency", 10**6, "USD"),
        ("(1,234.5)", D("-1234.5"), "currency", 1, None),
        ("391,035", D("391035"), "currency", 1, None),
        ("12.5%", D("12.5"), "percent", 1, None),
        ("12.5 percent", D("12.5"), "percent", 1, None),
        ("12.5 per cent", D("12.5"), "percent", 1, None),
        ("150 bps", D("150"), "basis_points", 1, None),
        ("150 basis points", D("150"), "basis_points", 1, None),
        ("25 bp", D("25"), "basis_points", 1, None),
    ],
)
def test_amounts_parse_with_their_scale_kind_and_currency(
    text: str, value: Decimal, kind: str, multiplier: int, currency: str | None
) -> None:
    amount = parse_amount(text)
    assert amount is not None
    assert (amount.value, amount.kind, amount.multiplier, amount.currency) == (
        value,
        kind,
        multiplier,
        currency,
    )
    assert amount.text == text


@pytest.mark.parametrize("text", ["", "abc", "$", "12.5.5%", "1,2,3", "one billion"])
def test_unparseable_text_is_none_not_a_guess(text: str) -> None:
    assert parse_amount(text) is None


def test_a_scale_word_on_a_percent_is_dropped() -> None:
    amount = parse_amount("5m%")
    assert amount is not None
    assert amount.kind == "percent"
    assert amount.multiplier == 1
    assert not amount.scale_stated


PROSE = (
    "Revenue was $94.9 billion, up 6% from $89.5B; margin fell 150 basis points to 46.2%. "
    "Q3 2025 had 3 deals; v2.5B is a version. R&D was €1.2bn (see 10-K405). "
    "Net loss was $(1.2) million, or $0.04 per share."
)


def test_prose_figures_carry_their_own_unit_evidence_and_nothing_else() -> None:
    found = find_amounts(PROSE)
    assert [a.text for a in found] == [
        "$94.9 billion",
        "6%",
        "$89.5B",
        "150 basis points",
        "46.2%",
        "€1.2bn",
        "$(1.2) million",
        "$0.04",
    ]
    for amount in found:
        assert PROSE[amount.start : amount.end] == amount.text  # offsets index the text exactly


def test_a_bare_number_in_prose_is_not_an_amount() -> None:
    assert find_amounts("There were 3 deals in Q3 and 12 in 2025.") == []


def test_a_figure_glued_to_a_word_is_not_extracted() -> None:
    assert find_amounts("see v2.5B and Q3$5") == []


# ===================================================================== scale ambiguity (A4.2)
def test_a_stated_scale_word_settles_the_scale() -> None:
    amount = parse_amount("$391.0 billion")
    assert amount is not None
    resolution = resolve_scale(amount)
    assert (resolution.multiplier, resolution.basis) == (10**9, "stated")


@pytest.mark.parametrize(
    ("header", "factor"),
    [(Scale.THOUSANDS, 10**3), (Scale.MILLIONS, 10**6), (Scale.BILLIONS, 10**9)],
)
def test_the_same_digits_mean_three_different_amounts_under_three_headers(
    header: Scale, factor: int
) -> None:
    amount = parse_amount("391,035")
    assert amount is not None
    resolution = resolve_scale(amount, header=header)
    assert (resolution.multiplier, resolution.basis) == (factor, "statement_header")
    quantity = to_quantity(amount, Unit.CURRENCY, resolution=resolution, default_currency="USD")
    assert quantity.value == D(391035) * factor
    assert quantity.currency == "USD"
    assert quantity.as_reported == "391,035"


def test_a_bare_number_with_no_header_and_no_reference_is_refused_not_guessed() -> None:
    amount = parse_amount("391,035")
    assert amount is not None
    resolution = resolve_scale(amount)
    assert not resolution.resolved
    assert resolution.basis == "unresolved"
    assert "thousands, millions and billions are all plausible" in (resolution.note or "")
    with pytest.raises(DataQualityError, match="all plausible"):
        to_quantity(amount, Unit.CURRENCY, resolution=resolution, default_currency="USD")


def test_a_reference_value_from_another_source_picks_the_one_scale_that_fits() -> None:
    amount = parse_amount("391,035")
    assert amount is not None
    # 391,035 in millions is $391.035 billion: only the millions reading lands on the reference.
    resolution = resolve_scale(amount, reference=D("391035000000"))
    assert (resolution.multiplier, resolution.basis) == (10**6, "reference")
    # and a reference that matches no scale within tolerance resolves nothing
    assert not resolve_scale(amount, reference=D("123456789")).resolved


def test_a_reference_within_tolerance_but_not_exact_still_settles_it() -> None:
    amount = parse_amount("391,035")
    assert amount is not None
    assert resolve_scale(amount, reference=D("385000000000")).multiplier == 10**6  # 1.5% off


def test_the_reference_tolerance_is_a_parameter() -> None:
    amount = parse_amount("391,035")
    assert amount is not None
    assert not resolve_scale(amount, reference=D("385000000000"), tolerance=0.001).resolved


def test_a_zero_reference_cannot_settle_a_scale() -> None:
    amount = parse_amount("391,035")
    assert amount is not None
    assert not resolve_scale(amount, reference=D(0)).resolved


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("(in millions)", Scale.MILLIONS),
        ("(In thousands, except per share amounts)", Scale.THOUSANDS),
        ("(U.S. dollars in billions)", Scale.BILLIONS),
        ("Dollars in millions", Scale.MILLIONS),
        ("$ in thousands", Scale.THOUSANDS),
        ("figures are in whole dollars", None),
        ("", None),
    ],
)
def test_a_statement_header_declares_the_scale(header: str, expected: Scale | None) -> None:
    assert detect_statement_scale(f"Consolidated statements {header}") == expected


def test_a_per_share_amount_needs_no_scale() -> None:
    amount = parse_amount("$2.50")
    assert amount is not None
    quantity = to_quantity(
        amount, Unit.PER_SHARE, resolution=ScaleResolution(1, "stated", "per share")
    )
    assert (quantity.value, quantity.unit, quantity.currency) == (D("2.50"), Unit.PER_SHARE, "USD")


def test_a_currency_metric_with_no_currency_anywhere_is_refused() -> None:
    amount = parse_amount("5 billion")
    assert amount is not None
    with pytest.raises(DataQualityError, match="no currency"):
        to_quantity(amount, Unit.CURRENCY, resolution=resolve_scale(amount))


def test_a_source_stated_currency_fills_in_when_the_text_marks_none() -> None:
    amount = parse_amount("5 billion")
    assert amount is not None
    quantity = to_quantity(
        amount, Unit.CURRENCY, resolution=resolve_scale(amount), default_currency="JPY"
    )
    assert quantity.currency == "JPY"


def test_shares_carry_no_currency() -> None:
    amount = parse_amount("7.4 billion")
    assert amount is not None
    quantity = to_quantity(amount, Unit.SHARES, resolution=resolve_scale(amount))
    assert quantity.unit is Unit.SHARES
    assert quantity.currency is None
    assert quantity.value == D("7.4") * 10**9


# ============================================================================ percent vs bps
def test_percent_and_basis_points_become_the_same_ratio() -> None:
    pct, bps = parse_amount("1.5%"), parse_amount("150 bps")
    assert pct is not None
    assert bps is not None
    a = to_quantity(pct, Unit.RATIO)
    b = to_quantity(bps, Unit.RATIO)
    assert (a.unit, a.value) == (Unit.RATIO, D("0.015"))
    assert (b.unit, b.value) == (Unit.RATIO, D("0.015"))
    assert a.as_reported == "1.5%"
    assert b.as_reported == "150 bps"


def test_a_percent_is_not_a_money_amount_and_a_money_amount_is_not_a_percent() -> None:
    pct = parse_amount("18.5%")
    money = parse_amount("$5 billion")
    assert pct is not None
    assert money is not None
    with pytest.raises(DataQualityError, match="percent, not a currency"):
        to_quantity(pct, Unit.CURRENCY, resolution=resolve_scale(pct))
    with pytest.raises(DataQualityError, match="money amount"):
        to_quantity(money, Unit.RATIO)


def test_a_bare_ratio_such_as_a_current_ratio_is_kept_as_written() -> None:
    amount = parse_amount("1.35")
    assert amount is not None
    assert to_quantity(amount, Unit.RATIO).value == D("1.35")


def test_ratio_is_the_one_canonical_form_for_every_fraction() -> None:
    assert canonical_quantity(Quantity(value=D("46.2"), unit=Unit.PERCENT)).value == D("0.462")
    assert canonical_quantity(Quantity(value=D(25), unit=Unit.BASIS_POINTS)).value == D("0.0025")
    assert canonical_quantity(Quantity(value=D("0.462"), unit=Unit.RATIO)).value == D("0.462")


# ============================================================================== canonical form
def test_scaled_quantities_are_converted_to_base_units() -> None:
    q = Quantity(value=D("94.9"), unit=Unit.CURRENCY, scale=Scale.BILLIONS, currency="USD")
    canonical = canonical_quantity(q)
    assert canonical.value == D("94900000000")
    assert canonical.scale is Scale.UNITS
    assert canonical.currency == "USD"


def test_an_already_canonical_quantity_is_returned_unchanged() -> None:
    q = Quantity(value=D("5"), unit=Unit.CURRENCY, currency="USD", as_reported="$5")
    assert canonical_quantity(q) is q


def test_the_original_wording_survives_canonicalisation() -> None:
    q = Quantity(
        value=D("94.9"),
        unit=Unit.CURRENCY,
        scale=Scale.BILLIONS,
        currency="USD",
        as_reported="$94.9 billion",
    )
    assert canonical_quantity(q).as_reported == "$94.9 billion"


quantities = st.one_of(
    st.builds(
        Quantity,
        value=st.decimals(min_value=D("-1e9"), max_value=D("1e9"), places=4, allow_nan=False),
        unit=st.just(Unit.CURRENCY),
        scale=st.sampled_from(list(Scale)),
        currency=st.sampled_from(["USD", "EUR", "JPY"]),
    ),
    st.builds(
        Quantity,
        value=st.decimals(min_value=D("-1e4"), max_value=D("1e4"), places=4, allow_nan=False),
        unit=st.sampled_from([Unit.PERCENT, Unit.BASIS_POINTS, Unit.RATIO]),
    ),
    st.builds(
        Quantity,
        value=st.decimals(min_value=D(0), max_value=D("1e9"), places=0, allow_nan=False),
        unit=st.sampled_from([Unit.SHARES, Unit.COUNT]),
        scale=st.sampled_from(list(Scale)),
    ),
)


@given(quantities)
def test_property_canonicalisation_is_idempotent(q: Quantity) -> None:
    once = canonical_quantity(q)
    assert canonical_quantity(once) == once
    assert once.scale is Scale.UNITS
    assert once.unit not in {Unit.PERCENT, Unit.BASIS_POINTS}


@given(quantities)
def test_property_canonicalisation_preserves_the_amount(q: Quantity) -> None:
    once = canonical_quantity(q)
    if q.unit is Unit.PERCENT:
        assert once.value * 100 == q.value
    elif q.unit is Unit.BASIS_POINTS:
        assert once.value * 10_000 == q.value
    else:
        assert once.value == q.base_value


# ====================================================================================== currency
def test_a_non_dollar_figure_stays_in_its_currency_and_says_so() -> None:
    euro = Quantity(value=D("1200000000"), unit=Unit.CURRENCY, currency="EUR")
    assert canonical_quantity(euro).currency == "EUR"
    assert "no currency conversion was applied" in (fx_note(euro) or "")
    assert fx_note(Quantity(value=D(5), unit=Unit.CURRENCY, currency="USD")) is None
    assert fx_note(Quantity(value=D(5), unit=Unit.SHARES)) is None


def test_conversion_needs_an_explicit_dated_rate_and_leaves_a_note() -> None:
    euro = Quantity(value=D("1000"), unit=Unit.CURRENCY, currency="EUR", as_reported="EUR 1,000")
    rate = FxRate(
        base="EUR", quote="USD", rate=D("1.08"), as_of=date(2026, 6, 30), source="test-fixture rate"
    )
    converted, note = convert_currency(euro, rate)
    assert (converted.value, converted.currency) == (D("1080.00"), "USD")
    assert "EUR->USD at 1.08" in note
    assert "as of 2026-06-30" in note
    assert "test-fixture rate" in note


def test_a_rate_for_the_wrong_currency_pair_is_refused() -> None:
    dollars = Quantity(value=D("1000"), unit=Unit.CURRENCY, currency="USD")
    rate = FxRate(base="EUR", quote="USD", rate=D("1.08"), as_of=date(2026, 6, 30), source="rate x")
    with pytest.raises(DataQualityError, match="cannot apply"):
        convert_currency(dollars, rate)
    shares = Quantity(value=D("1000"), unit=Unit.SHARES)
    with pytest.raises(DataQualityError):
        convert_currency(shares, rate)


def test_an_fx_rate_must_be_positive() -> None:
    with pytest.raises(ValueError, match="greater than 0"):
        FxRate(base="EUR", quote="USD", rate=D(0), as_of=date(2026, 6, 30), source="rate x")


def test_the_scale_parser_agrees_with_the_private_copy_in_financial_data_api() -> None:
    """tools cannot import synthesis, so ``fin_normalize`` keeps its own statement-header parser."""
    from tools.fin_normalize import detect_statement_scale as tool_detect

    for header in (
        "(in millions)",
        "(In thousands, except per share amounts)",
        "(U.S. dollars in billions)",
        "$ in thousands",
        "no header here",
    ):
        assert detect_statement_scale(header) == tool_detect(header)
