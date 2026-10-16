"""Figures in running text and in recorded quantities, in one comparable unit (P39).

``evaluation`` may import only ``ara`` (Blueprint §13), so the verifier's figure reader cannot be
reused; this is the small subset the metrics need: currency amounts with a scale word, percentages
and plain numbers large or precise enough to be data. A written figure matches a recorded
:class:`~ara.models.primitives.Quantity` when it lies within half a unit of its last written digit
(plus a configured relative slack). All arithmetic is :class:`~decimal.Decimal`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

__all__ = ["Figure", "canonical", "extract_figures", "matches"]

_SCALES: Final[dict[str, Decimal]] = {
    "units": Decimal(1),
    "thousands": Decimal(1_000),
    "millions": Decimal(1_000_000),
    "billions": Decimal(1_000_000_000),
}
_WORDS: Final[dict[str, Decimal]] = {
    "trillion": Decimal(10) ** 12,
    "billion": Decimal(10) ** 9,
    "million": Decimal(10) ** 6,
    "thousand": Decimal(10) ** 3,
}
_FIGURE: Final = re.compile(
    r"""(?<![\w.,])
    (?P<sign>[-\u2212])?
    (?P<cur>[$€£¥])?
    (?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)
    (?P<pct>\s?%)?
    (?:\s?(?P<scale>trillion|billion|million|thousand)\b)?
    (?!\w)""",
    re.VERBOSE | re.IGNORECASE,
)
_PER_SHARE: Final = re.compile(r"\s*per\s+(?:diluted\s+|basic\s+)?share", re.IGNORECASE)
_PLAIN_FLOOR: Final[int] = 1000


@dataclass(frozen=True, slots=True)
class Figure:
    """One figure as written: its family, value and the precision it was written with."""

    raw: str
    family: str | None
    value: Decimal
    halfwidth: Decimal


def extract_figures(text: str) -> list[Figure]:
    """Return the figures in ``text``; years, fiscal labels and citation markers are not figures."""
    found: list[Figure] = []
    for match in _FIGURE.finditer(text):
        num, pct = match.group("num"), match.group("pct")
        cur, word = match.group("cur"), (match.group("scale") or "").lower()
        decorated = bool(cur or pct or word)
        is_year = (
            not decorated
            and "." not in num
            and "," not in num
            and len(num) == 4
            and 1900 <= int(num) <= 2100
        )
        if is_year or (
            not decorated and "." not in num and "," not in num and int(num) < _PLAIN_FLOOR
        ):
            continue
        value = Decimal(num.replace(",", ""))
        places = len(num.split(".")[1]) if "." in num else 0
        step = Decimal("0.5") * (Decimal(10) ** -places)
        multiplier = _WORDS.get(word, Decimal(1))
        if match.group("sign"):
            value = -value
        family: str | None = None
        if pct:
            family = "percent"
        elif cur:
            per_share = _PER_SHARE.match(text, match.end())
            family = "per_share" if per_share else "money"
        found.append(Figure(match.group(0), family, value * multiplier, step * multiplier))
    return found


def canonical(quantity: Mapping[str, Any]) -> tuple[str | None, Decimal]:
    """Return ``(family, value)`` of a recorded quantity (its JSON form) in comparable units.

    Ratios become percentage points, currency amounts base units; counts and shares have no family.
    """
    unit = str(quantity["unit"])
    value = Decimal(str(quantity["value"]))
    scale = _SCALES.get(str(quantity.get("scale", "units")), Decimal(1))
    if unit == "ratio":
        return "percent", value * 100
    if unit == "percent":
        return "percent", value
    if unit == "currency":
        return "money", value * scale
    if unit == "per_share":
        return "per_share", value * scale
    return None, value * scale


def matches(figure: Figure, quantity: Mapping[str, Any], slack: float = 0.0) -> bool:
    """Return True when ``figure`` states ``quantity`` to the precision it was written with."""
    family, target = canonical(quantity)
    if figure.family is not None and family is not None and figure.family != family:
        return False
    if figure.family == "percent" and family != "percent":
        return False
    allowed = figure.halfwidth + abs(target) * Decimal(str(slack))
    return abs(abs(figure.value) - abs(target)) <= allowed
