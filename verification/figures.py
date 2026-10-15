"""Finding and comparing the figures written in a sentence (P31 claim sweep; PRD §43).

The structured claim says what the drafter *meant* to assert; the sweep reads what the sentence
*actually says*, because a hallucinated number is usually in the prose and not in the structured
field. :func:`extract_figures` finds every figure in a text: currency amounts with their scale
word, percentages, basis points and plain numbers that are large enough or precise enough to be
data rather than a section number. Years, fiscal labels, dates, filing types (``10-K``) and
citation markers (``[E12]``) are not figures.

Comparison is done in one canonical unit per family, so ``$5.2 billion`` meets a stored
``5200`` with ``scale=millions`` and ``12.5%`` meets a stored ratio of ``0.125``. All arithmetic is
:class:`~decimal.Decimal`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from ara.models.enums import SCALE_FACTORS, Scale, Unit
from ara.models.primitives import Quantity

__all__ = [
    "Figure",
    "canonical_of_quantity",
    "extract_figures",
    "family_of",
    "render_like",
]

_FIGURE: Final = re.compile(
    r"""(?<![\w.,])
    (?P<sign>[-\u2212])?
    (?P<cur>US\$|[$€£¥]|(?:USD|EUR|GBP|JPY)\s?)?
    (?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)
    (?P<pct>\s?(?:%|percent\b|per\s?cent\b))?
    (?:\s?(?P<scale>trillion|billion|million|thousand|bn|mm|mn|[kKmMbB])\b)?
    (?:\s?(?P<bps>bps|basis\s+points?)\b)?
    (?!\w)(?!-[A-Za-z])
    """,
    re.VERBOSE | re.IGNORECASE,
)
_PER_SHARE: Final = re.compile(r"\s*(?:per\s+(?:diluted\s+|basic\s+)?share|/\s?share)", re.I)
_CURRENCY: Final[dict[str, str]] = {
    "$": "USD",
    "US$": "USD",
    "USD": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "¥": "JPY",
    "JPY": "JPY",
}
_SCALE_WORDS: Final[dict[str, tuple[Scale, int]]] = {
    "trillion": (Scale.BILLIONS, 1000),
    "billion": (Scale.BILLIONS, 1),
    "bn": (Scale.BILLIONS, 1),
    "b": (Scale.BILLIONS, 1),
    "million": (Scale.MILLIONS, 1),
    "mm": (Scale.MILLIONS, 1),
    "mn": (Scale.MILLIONS, 1),
    "m": (Scale.MILLIONS, 1),
    "thousand": (Scale.THOUSANDS, 1),
    "k": (Scale.THOUSANDS, 1),
}
_HALF: Final = Decimal("0.5")


@dataclass(frozen=True, slots=True)
class Figure:
    """One figure as written: the token, where it is, and what it says."""

    raw: str
    start: int
    end: int
    value: Decimal
    unit: Unit | None
    scale: Scale
    currency: str | None
    places: int
    num_span: tuple[int, int]
    """Where the digits sit inside ``raw``, so a correction can replace only the number."""
    grouped: bool
    scale_span: tuple[int, int] | None = None
    """Where the scale word ("billion", "bn") sits inside ``raw``, if the token has one."""

    @property
    def family(self) -> str | None:
        """Return the comparison family, or ``None`` for a bare number whose unit is not stated."""
        return None if self.unit is None else family_of(self.unit)

    @property
    def canonical(self) -> Decimal:
        """Return the value in its family's canonical unit (base units, or percent points)."""
        if self.unit is Unit.BASIS_POINTS:
            return self.value / 100
        if self.unit is Unit.PERCENT:
            return self.value
        return self.value * SCALE_FACTORS[self.scale]

    @property
    def halfwidth(self) -> Decimal:
        """Return half a unit of the last written digit, in canonical units."""
        step = _HALF * (Decimal(10) ** -self.places)
        if self.unit is Unit.BASIS_POINTS:
            return step / 100
        if self.unit is Unit.PERCENT:
            return step
        return step * SCALE_FACTORS[self.scale]


def family_of(unit: Unit) -> str:
    """Return the family in which quantities of ``unit`` are compared."""
    if unit in {Unit.PERCENT, Unit.RATIO, Unit.BASIS_POINTS}:
        return "percent"
    if unit is Unit.CURRENCY:
        return "money"
    if unit is Unit.PER_SHARE:
        return "per_share"
    if unit is Unit.DAYS:
        return "days"
    return "count"


def canonical_of_quantity(quantity: Quantity) -> Decimal:
    """Return ``quantity`` in its family's canonical unit (percent points for ratios)."""
    unit = quantity.unit
    if unit is Unit.RATIO:
        return quantity.value * 100
    if unit is Unit.BASIS_POINTS:
        return quantity.value / 100
    if unit in {Unit.PERCENT, Unit.DAYS}:
        return quantity.value
    return quantity.base_value


def _scale_span(match: re.Match[str]) -> tuple[int, int] | None:
    if not match.group("scale"):
        return None
    return match.start("scale") - match.start(), match.end("scale") - match.start()


_LONG: Final[dict[Scale, str]] = {
    Scale.BILLIONS: "billion",
    Scale.MILLIONS: "million",
    Scale.THOUSANDS: "thousand",
}
_SHORT: Final[dict[Scale, str]] = {Scale.BILLIONS: "bn", Scale.MILLIONS: "mn", Scale.THOUSANDS: "k"}
_LETTER: Final[dict[Scale, str]] = {Scale.BILLIONS: "b", Scale.MILLIONS: "m", Scale.THOUSANDS: "k"}


def _fit_scale(canonical: Decimal) -> Scale:
    """Return the largest scale in which ``canonical`` still reads as one or more."""
    for scale in (Scale.BILLIONS, Scale.MILLIONS, Scale.THOUSANDS):
        if abs(canonical) >= SCALE_FACTORS[scale]:
            return scale
    return Scale.UNITS


_DIGITS_TOLERANCE: Final = Decimal("0.01")


def _scale_of_digits(written: Decimal, canonical: Decimal) -> Scale | None:
    """Return the scale at which the digits as written already equal ``canonical``, if any."""
    if canonical == 0:
        return None
    for scale in (Scale.BILLIONS, Scale.MILLIONS, Scale.THOUSANDS, Scale.UNITS):
        if abs(written * SCALE_FACTORS[scale] / canonical - 1) <= _DIGITS_TOLERANCE:
            return scale
    return None


def _is_year(num: str, figure_has_decoration: bool) -> bool:
    if figure_has_decoration or "." in num or "," in num:
        return False
    return len(num) == 4 and 1900 <= int(num) <= 2100


def extract_figures(text: str, *, bare_floor: int) -> list[Figure]:
    """Return every figure in ``text``, in order.

    Args:
        text: A sentence or paragraph.
        bare_floor: A plain integer below this, with no unit, is not a figure.
    """
    found: list[Figure] = []
    for match in _FIGURE.finditer(text):
        num = match.group("num")
        scale_word = (match.group("scale") or "").lower()
        cur = (match.group("cur") or "").strip().upper() or None
        pct, bps = match.group("pct"), match.group("bps")
        decorated = bool(cur or pct or scale_word or bps)
        if _is_year(num, decorated):
            continue
        if not decorated and "." not in num and "," not in num and int(num) < bare_floor:
            continue
        scale, multiplier = _SCALE_WORDS.get(scale_word, (Scale.UNITS, 1))
        value = Decimal(num.replace(",", "")) * multiplier
        if match.group("sign"):
            value = -value
        currency = _CURRENCY.get(cur) if cur else None
        unit: Unit | None
        if bps:
            unit = Unit.BASIS_POINTS
        elif pct:
            unit = Unit.PERCENT
        elif currency:
            unit = Unit.PER_SHARE if _PER_SHARE.match(text, match.end()) else Unit.CURRENCY
        else:
            unit = None
        if unit in {Unit.PERCENT, Unit.BASIS_POINTS}:
            scale = Scale.UNITS
        raw = match.group(0)
        ns = match.start("num") - match.start()
        found.append(
            Figure(
                raw=raw,
                start=match.start(),
                end=match.end(),
                value=value,
                unit=unit,
                scale=scale,
                currency=currency,
                places=len(num.split(".")[1]) if "." in num else 0,
                num_span=(ns, ns + len(num)),
                grouped="," in num,
                scale_span=_scale_span(match),
            )
        )
    return found


def render_like(figure: Figure, canonical: Decimal, *, rescale: bool = False) -> str:
    """Return ``figure``'s token with its number replaced by ``canonical`` in the same style.

    The currency symbol, sign convention, decimal places and digit grouping of the original are
    kept, so a corrected sentence reads like the one it replaces. With ``rescale`` the scale word
    is replaced too, by the one that fits the value (a million-for-billion slip is repaired by
    changing "million" to "billion", not by writing 61,858 million).
    """
    raw, scale = figure.raw, figure.scale
    scale_word = ""
    if figure.unit in {Unit.PERCENT, Unit.BASIS_POINTS}:
        number = canonical * 100 if figure.unit is Unit.BASIS_POINTS else canonical
    else:
        if rescale and figure.scale_span is not None:
            written = Decimal(raw[figure.num_span[0] : figure.num_span[1]].replace(",", ""))
            scale = _scale_of_digits(written, canonical) or _fit_scale(canonical)
            old = raw[figure.scale_span[0] : figure.scale_span[1]]
            long_form = old.lower() in {"trillion", "billion", "million", "thousand"}
            abbreviations = _LETTER if len(old) == 1 else _SHORT
            word = _LONG.get(scale, "") if long_form else abbreviations.get(scale, "")
            scale_word = word.upper() if old.isupper() else word
        number = canonical / SCALE_FACTORS[scale]
    if "trillion" in raw.lower() and not rescale:
        number = number / 1000
    text = (
        f"{abs(number):,.{figure.places}f}"
        if figure.grouped
        else f"{abs(number):.{figure.places}f}"
    )
    sign = "-" if number < 0 and not raw.startswith(("-", chr(0x2212))) else ""
    start, end = figure.num_span
    head = raw[:start] + sign + text
    if rescale and figure.scale_span is not None:
        lo, hi = figure.scale_span
        gap = raw[end:lo] if scale_word else raw[end:lo].rstrip()
        return head + gap + scale_word + raw[hi:]
    return head + raw[end:]
