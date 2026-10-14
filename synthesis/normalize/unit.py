"""Units, scale, percent versus basis points, and currency (P27; PRD §32; source A4.2).

"Revenue 391,035" is not a number until you know whether the table says thousands, millions or
billions: the three readings differ by a factor of a thousand and all three look plausible. This
module is where that is settled, and where it is refused when it cannot be.

**Rules.**

* *Scale is stated, from a header, from a reference - or unresolved.* A scale word next to the
  number ("$391.0 billion") or a statement header ("in millions") fixes it. Otherwise a trusted
  reference value from another source can pick the one scale that fits within a tolerance. If none
  of those applies the answer is ``unresolved`` and the caller does not emit the figure: a number
  guessed at a thousand-fold range is worse than a gap.
* *One canonical form.* Currency, shares and counts in base units; every fractional quantity
  (percent, basis points, ratio) as a **ratio** - 18.5% is ``0.185`` and 150 bps is ``0.015`` -
  which is how ``financial_data_api`` already reports margins. :func:`canonical_quantity` is
  idempotent: applying it twice changes nothing, which is what makes normalising a replayed or
  resumed run safe.
* *Currency is never silently converted.* A euro figure stays a euro figure. Converting needs an
  explicit :class:`FxRate` with the date it applied to and where it came from, and the result
  carries a note saying so (:func:`convert_currency`); there is no built-in rate table.
* *Decimal throughout.* Nothing here touches a float.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Final, Literal

from pydantic import Field

from ara.errors import DataQualityError
from ara.models.base import AraModel
from ara.models.enums import CURRENCY_UNITS, SCALE_FACTORS, Scale, Unit
from ara.models.primitives import Quantity

__all__ = [
    "AmountKind",
    "FxRate",
    "ParsedAmount",
    "ScaleResolution",
    "canonical_quantity",
    "convert_currency",
    "detect_statement_scale",
    "find_amounts",
    "fx_note",
    "parse_amount",
    "resolve_scale",
    "to_quantity",
]

AmountKind = Literal["currency", "percent", "basis_points"]

_MULTIPLIER: Final[dict[str, int]] = {
    "thousand": 10**3,
    "thousands": 10**3,
    "k": 10**3,
    "million": 10**6,
    "millions": 10**6,
    "mm": 10**6,
    "mn": 10**6,
    "m": 10**6,
    "billion": 10**9,
    "billions": 10**9,
    "bn": 10**9,
    "b": 10**9,
    "trillion": 10**12,
    "trillions": 10**12,
    "tn": 10**12,
    "t": 10**12,
}
_SCALE_OF: Final[dict[int, Scale]] = {
    1: Scale.UNITS,
    10**3: Scale.THOUSANDS,
    10**6: Scale.MILLIONS,
    10**9: Scale.BILLIONS,
}
_SYMBOL_CURRENCY: Final[dict[str, str]] = {"$": "USD", "€": "EUR", "£": "GBP", "₹": "INR"}
#: ISO codes recognised next to a figure. ``¥`` is deliberately absent: it is both yen and yuan.
_CODES: Final[tuple[str, ...]] = ("USD", "EUR", "GBP", "JPY", "INR", "CNY", "CAD", "AUD", "CHF")

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?|\.\d+"
_SCALE_WORDS = "|".join(sorted(_MULTIPLIER, key=len, reverse=True))
_AMOUNT = re.compile(
    rf"""(?P<neg>-|\u2212)?\s*
    (?P<symbol0>[$€£₹])?\s*
    (?P<paren>\()?\s*
    (?P<code_pre>{"|".join(_CODES)})?\s*
    (?P<symbol>[$€£₹])?\s*
    (?P<neg2>-|\u2212)?\s*
    (?P<number>{_NUMBER})
    \s*(?P<paren_close>\))?
    (?:\s*(?P<scale>(?:{_SCALE_WORDS})\b))?
    (?:\s*(?P<pct>%|percent\b|per\s*cent\b|basis\s+points?\b|bps\b|bp\b))?
    (?:\s*(?P<code_post>{"|".join(_CODES)})\b)?
    """,
    re.I | re.X,
)
_STATEMENT_SCALE = re.compile(
    r"\(?\s*(?:u\.?s\.?\s+)?(?:dollars?\s+|\$\s*)?in\s+(?P<scale>thousands|millions|billions)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ParsedAmount:
    """A figure as written: its value, the scale it stated (if any), what kind it is."""

    value: Decimal
    """Exactly as written, unscaled, signed (``Decimal('391.0')`` for "$391.0 billion")."""
    kind: AmountKind
    multiplier: int
    """1 when no scale was stated; 10**9 for "billion"."""
    scale_stated: bool
    currency: str | None
    text: str
    """The matched characters, verbatim, for the snippet and the citation."""
    start: int
    end: int


def _decimal(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", ""))
    except InvalidOperation:  # pragma: no cover - the pattern only admits digits
        return None


def _build(match: re.Match[str], source: str, offset: int) -> ParsedAmount | None:
    value = _decimal(match.group("number"))
    if value is None:
        return None
    word = (match.group("scale") or "").lower()
    pct = (match.group("pct") or "").lower()
    symbol = match.group("symbol") or match.group("symbol0")
    code = (match.group("code_pre") or match.group("code_post") or "").upper() or None
    currency = _SYMBOL_CURRENCY[symbol] if symbol else code
    if (
        match.group("neg")
        or match.group("neg2")
        or (match.group("paren") and match.group("paren_close"))
    ):
        value = -value
    kind: AmountKind
    if pct.startswith(("%", "percent", "per")):
        kind = "percent"
    elif pct:
        kind = "basis_points"
    else:
        kind = "currency"
    start, end = match.span()
    # A leading sign or bracket is part of the figure only when it is attached to a number.
    while source[start : start + 1].isspace():
        start += 1
    text = source[start:end].rstrip()
    # A scale word glued to a percent ("5m%") is not a thing; keep the percent, drop the word.
    if kind != "currency" and word:
        word = ""
    return ParsedAmount(
        value=value,
        kind=kind,
        multiplier=_MULTIPLIER.get(word, 1),
        scale_stated=bool(word),
        currency=currency if kind == "currency" else None,
        text=text,
        start=start + offset,
        end=start + offset + len(text),
    )


def parse_amount(text: str) -> ParsedAmount | None:
    """Parse ``text`` as one figure, or return None.

    Accepts ``$391.0 billion``, ``(1,234.5)``, ``12.5%``, ``150 bps``, ``€1.2bn`` and a bare
    ``391,035``. The whole string must be the figure.
    """
    stripped = text.strip()
    match = _AMOUNT.fullmatch(stripped)
    return None if match is None else _build(match, stripped, 0)


def find_amounts(text: str) -> list[ParsedAmount]:
    """Find the figures in running prose that carry their own unit evidence.

    A figure is returned only if it has a currency mark, a scale word, a percent sign or a
    basis-point marker: a bare "3" in a sentence is a count of something, not an amount, and
    extracting it would invent evidence. Each result's ``start``/``end`` index ``text`` exactly.
    """
    found: list[ParsedAmount] = []
    for match in _AMOUNT.finditer(text):
        amount = _build(match, text, 0)
        if amount is None:
            continue
        marked = (
            amount.currency is not None
            or amount.scale_stated
            or amount.kind in {"percent", "basis_points"}
        )
        if marked and _boundary_ok(text, amount):
            found.append(amount)
    return found


def _boundary_ok(text: str, amount: ParsedAmount) -> bool:
    """Reject a match glued to a word or digit on either side (``Q3``, ``10-K405``, ``v2.5B``)."""
    before = text[amount.start - 1 : amount.start] if amount.start > 0 else ""
    after = text[amount.end : amount.end + 1]
    if before.isalnum() or after.isalnum():
        return False
    return not (before in {".", ","} and amount.start > 1 and text[amount.start - 2].isdigit())


# ===================================================================================== scale
def detect_statement_scale(text: str) -> Scale | None:
    """Return the scale a statement header declares ("(in millions)"), or None.

    Only the first header in ``text`` is read: a document that changes scale halfway is the caller's
    to split.
    """
    match = _STATEMENT_SCALE.search(text)
    if match is None:
        return None
    return {"thousands": Scale.THOUSANDS, "millions": Scale.MILLIONS, "billions": Scale.BILLIONS}[
        match.group("scale").lower()
    ]


@dataclass(frozen=True, slots=True)
class ScaleResolution:
    """How a figure's scale was settled, or that it could not be."""

    multiplier: int | None
    basis: Literal["stated", "statement_header", "reference", "unresolved"]
    note: str | None = None

    @property
    def resolved(self) -> bool:
        """True when a multiplier was found."""
        return self.multiplier is not None


def resolve_scale(
    amount: ParsedAmount,
    *,
    header: Scale | None = None,
    reference: Decimal | None = None,
    tolerance: float = 0.02,
) -> ScaleResolution:
    """Settle the scale of a currency, share or count ``amount``.

    Order: the figure's own scale word; a statement header; a reference value (a base-unit figure
    from another source) that exactly one of x1, x1e3, x1e6, x1e9 brings within ``tolerance``;
    otherwise ``unresolved``. A reference that fits two scales (a figure that is its own
    thousand-fold neighbour within tolerance cannot, but a reference of zero can) is not used.
    """
    if amount.scale_stated:
        return ScaleResolution(amount.multiplier, "stated")
    if header is not None:
        return ScaleResolution(
            SCALE_FACTORS[header],
            "statement_header",
            f"scale from the statement header ({header.value})",
        )
    if reference is not None and reference != 0:
        tol = Decimal(str(tolerance))
        fits = [m for m in _SCALE_OF if abs(amount.value * m - reference) / abs(reference) <= tol]
        if len(fits) == 1:
            return ScaleResolution(
                fits[0],
                "reference",
                f"scale {_SCALE_OF[fits[0]].value} inferred from a reference value",
            )
    return ScaleResolution(
        None,
        "unresolved",
        f"{amount.text!r} states no scale, no header applies and no reference value settles it; "
        "thousands, millions and billions are all plausible",
    )


# ================================================================================= quantities
def to_quantity(
    amount: ParsedAmount,
    unit: Unit,
    *,
    resolution: ScaleResolution | None = None,
    default_currency: str | None = None,
) -> Quantity:
    """Build the canonical :class:`~ara.models.primitives.Quantity` for ``amount``.

    Args:
        amount: The parsed figure.
        unit: The unit the metric is measured in (the registry says).
        resolution: Needed for currency, shares and counts whose scale is not stated.
        default_currency: Used only when the metric is a currency and the text marked none; a caller
            passes it when the source's own metadata gives the currency.

    Raises:
        ara.errors.DataQualityError: The scale is unresolved, the currency is unknown, or the
            amount's kind does not fit ``unit`` (a percent offered for a currency metric).
    """
    if unit in {Unit.PERCENT, Unit.RATIO, Unit.BASIS_POINTS}:
        return _fractional(amount, unit)
    if amount.kind != "currency":
        raise DataQualityError(
            f"{amount.text!r} is a {amount.kind.replace('_', ' ')}, not a {unit.value} amount",
            context={"text": amount.text},
        )
    multiplier = amount.multiplier
    if not amount.scale_stated:
        if resolution is None or resolution.multiplier is None:
            raise DataQualityError(
                (resolution.note if resolution else None)
                or f"{amount.text!r} has no resolved scale",
                context={"text": amount.text},
            )
        multiplier = resolution.multiplier
    currency = amount.currency or default_currency
    if unit in CURRENCY_UNITS and currency is None:
        raise DataQualityError(
            f"{amount.text!r} names no currency and the source states none",
            context={"text": amount.text},
        )
    return canonical_quantity(
        Quantity(
            value=amount.value * multiplier,
            unit=unit,
            currency=currency if unit in CURRENCY_UNITS else None,
            as_reported=amount.text,
        )
    )


def _fractional(amount: ParsedAmount, unit: Unit) -> Quantity:
    if amount.kind == "currency":
        if unit is Unit.RATIO and amount.currency is None and not amount.scale_stated:
            return Quantity(value=amount.value, unit=Unit.RATIO, as_reported=amount.text)
        raise DataQualityError(
            f"{amount.text!r} is a money amount, not a rate or ratio", context={"text": amount.text}
        )
    source_unit = Unit.PERCENT if amount.kind == "percent" else Unit.BASIS_POINTS
    return canonical_quantity(
        Quantity(value=amount.value, unit=source_unit, as_reported=amount.text)
    )


def canonical_quantity(quantity: Quantity) -> Quantity:
    """Return ``quantity`` in canonical form: base units, and fractions as ratios.

    ``Scale.THOUSANDS`` / ``MILLIONS`` / ``BILLIONS`` become the unscaled value, ``PERCENT`` divides
    by 100 and ``BASIS_POINTS`` by 10,000, both becoming ``RATIO``. Idempotent:
    ``canonical_quantity(canonical_quantity(q)) == canonical_quantity(q)``. ``as_reported`` is kept,
    because the original wording is what a citation quotes.
    """
    value, unit = quantity.value, quantity.unit
    if unit is Unit.PERCENT:
        value, unit = value / Decimal(100), Unit.RATIO
    elif unit is Unit.BASIS_POINTS:
        value, unit = value / Decimal(10_000), Unit.RATIO
    else:
        value = quantity.base_value
    if value == quantity.value and unit is quantity.unit and quantity.scale is Scale.UNITS:
        return quantity
    return Quantity(
        value=value, unit=unit, currency=quantity.currency, as_reported=quantity.as_reported
    )


# ========================================================================================== FX
class FxRate(AraModel):
    """An exchange rate supplied by a caller, with the day it applied to and where it came from."""

    base: str = Field(pattern=r"^[A-Z]{3}$")
    quote: str = Field(pattern=r"^[A-Z]{3}$")
    rate: Decimal = Field(gt=0)
    """Units of ``quote`` per one unit of ``base``."""
    as_of: date
    source: str = Field(min_length=3, max_length=200)


def fx_note(quantity: Quantity) -> str | None:
    """Return the disclosure for a figure in a non-USD currency, or None for dollars."""
    if quantity.currency in (None, "USD"):
        return None
    return (
        f"reported in {quantity.currency}; no currency conversion was applied, so it is not "
        "directly comparable with a USD figure"
    )


def convert_currency(quantity: Quantity, rate: FxRate) -> tuple[Quantity, str]:
    """Convert ``quantity`` at an explicit ``rate``, returning it with the note that says so.

    Raises:
        ara.errors.DataQualityError: ``quantity`` is not a currency amount, or is in a different
            currency from ``rate.base``.
    """
    if quantity.unit not in CURRENCY_UNITS or quantity.currency != rate.base:
        raise DataQualityError(
            f"cannot apply a {rate.base}->{rate.quote} rate to {quantity.unit.value} "
            f"in {quantity.currency}",
            context={"base": rate.base},
        )
    converted = Quantity(
        value=quantity.base_value * rate.rate,
        unit=quantity.unit,
        currency=rate.quote,
        as_reported=quantity.as_reported,
    )
    note = (
        f"converted {rate.base}->{rate.quote} at {rate.rate} ({rate.source}, as of {rate.as_of}); "
        "the original currency figure is the source value"
    )
    return converted, note
