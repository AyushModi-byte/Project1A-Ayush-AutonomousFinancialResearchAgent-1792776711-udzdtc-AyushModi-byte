"""Comparing two reported figures: relative difference, rounding and scale slips (P28; PRD §35).

Everything here is exact :class:`~decimal.Decimal` arithmetic over the canonical quantity form
(:func:`~synthesis.normalize.unit.canonical_quantity`: base units, fractions as ratios), so a 1%
tolerance means one percent and not "one percent plus float noise".

The reference a difference is measured against matters (PRD §35 "per audited value"): when a group
holds an audited figure, a vendor's figure is measured against *it*; otherwise against the larger of
the two magnitudes, so the answer does not depend on the order the pair is given in.
"""

from __future__ import annotations

import re
from decimal import Decimal
from math import log10
from typing import Final

from ara.models.evidence import Evidence
from ara.models.primitives import Period, Quantity
from synthesis.normalize.unit import canonical_quantity

__all__ = [
    "canonical_value",
    "is_scale_slip",
    "period_of",
    "quantity_of",
    "rank_key",
    "reference_of",
    "relative_difference",
    "rounding_half_width",
]

_PRINTED = re.compile(
    r"^\s*[-+(]?\s*[$€£¥]?\s*(?P<int>[\d,]*)(?:\.(?P<frac>\d+))?\s*\)?\s*"
    r"(?P<word>%|(?:bps|basis points|thousand|million|billion|trillion|[kmbt])\b)?",
    re.IGNORECASE,
)
_WORD_FACTOR: Final[dict[str, Decimal]] = {
    "%": Decimal("0.01"),
    "bps": Decimal("0.0001"),
    "basis points": Decimal("0.0001"),
    "thousand": Decimal(1_000),
    "k": Decimal(1_000),
    "million": Decimal(1_000_000),
    "m": Decimal(1_000_000),
    "billion": Decimal(1_000_000_000),
    "b": Decimal(1_000_000_000),
    "trillion": Decimal(1_000_000_000_000),
    "t": Decimal(1_000_000_000_000),
}


def period_of(evidence: Evidence) -> Period:
    """Return the record's period; detection only sees records that have one."""
    if evidence.period is None:
        raise ValueError(f"{evidence.evidence_id} has no period")
    return evidence.period


def quantity_of(evidence: Evidence) -> Quantity:
    """Return the record's quantity; detection only sees records that have one."""
    if evidence.quantity is None:
        raise ValueError(f"{evidence.evidence_id} has no quantity")
    return evidence.quantity


def canonical_value(evidence: Evidence) -> Decimal:
    """Return a numeric record's value in canonical form (base units, fractions as ratios)."""
    if evidence.quantity is None:
        raise ValueError(f"{evidence.evidence_id} has no quantity")
    return canonical_quantity(evidence.quantity).value


def rank_key(item: Evidence) -> tuple[int, float, str]:
    """Order records best first: better tier, newer filing, then evidence id (deterministic)."""
    return (
        item.source.tier,
        -(item.filing_date.timestamp() if item.filing_date else 0.0),
        item.evidence_id,
    )


def reference_of(members: list[Evidence]) -> Evidence:
    """Return the record other values are measured against: best tier, then newest filing.

    A tier-1 filing is the audited (10-K) or reviewed (10-Q) figure, so it is the reference when the
    group has one. Ties go to the later filing date, then the lower evidence id, so the choice is
    deterministic and the same whichever order the evidence arrived in.
    """
    return min(members, key=rank_key)


def relative_difference(value: Decimal, reference: Decimal) -> Decimal | None:
    """Return ``|value - reference| / |reference|``, or None when the reference is zero.

    Two zeros agree (0). A non-zero value against a zero reference has no ratio; the caller treats
    that as a difference of unknown size, never as agreement.
    """
    if reference == 0:
        return Decimal(0) if value == 0 else None
    return abs(value - reference) / abs(reference)


def rounding_half_width(quantity: Quantity) -> Decimal | None:
    """Return half a unit in the last printed digit, in canonical units, or None if unreadable.

    ``"$60.9 billion"`` prints one decimal of a billion, so any true value in 60.85-60.95 billion
    prints that way and the half-width is 50 million. ``"18.5%"`` gives 0.0005. A figure printed
    with no decimals and no scale word gives 0.5 (of whatever unit it is in), which is negligible
    and harmless. When the printed form is unknown the stored decimals stand in for it.
    """
    match = _PRINTED.match(quantity.as_reported) if quantity.as_reported else None
    if match is None or not (match.group("int") or match.group("frac")):
        return _stored_precision(quantity)
    decimals = len(match.group("frac") or "")
    word = (match.group("word") or "").lower()
    factor = _WORD_FACTOR.get(word, Decimal(1))
    return Decimal("0.5") * (Decimal(10) ** -decimals) * factor


def _stored_precision(quantity: Quantity) -> Decimal | None:
    """Half a unit in the last stored decimal, when the value has any (``0.17`` -> 0.005).

    Used when the printed form is unknown. A value stored with no decimals says nothing about how
    it was rounded (a rounded 4,224,000,000 and an exact one look the same), so it gives None.
    """
    exponent = canonical_quantity(quantity).value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent >= 0:
        return None
    return Decimal("0.5") * (Decimal(10) ** exponent)


def is_scale_slip(a: Decimal, b: Decimal, *, slack: float) -> bool:
    """True when ``a`` and ``b`` differ by a power of ten (100, 1000, 1e6 ...) within ``slack``.

    A margin of 69 against one of 0.69, or revenue in thousands against revenue in millions, is a
    unit problem, not a disagreement. Only exact-looking ratios count: 10x is not flagged (too
    common between unrelated values), 100x and above are, and signs must agree.
    """
    if a == 0 or b == 0 or (a < 0) != (b < 0):
        return False
    ratio = max(abs(a), abs(b)) / min(abs(a), abs(b))
    exponent = round(log10(float(ratio)))
    if exponent < 2:
        return False
    nearest = Decimal(10) ** exponent
    return abs(ratio - nearest) / nearest <= Decimal(str(slack))
