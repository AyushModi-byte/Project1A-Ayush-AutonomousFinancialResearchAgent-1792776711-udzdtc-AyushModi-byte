"""Deterministic comparison of one asserted figure with one target figure (P31 numeric stage).

Pure functions on :class:`~decimal.Decimal`; no clock, no model, no I/O. Beyond "equal or not", a
mismatch is *named* when its cause is mechanical, because those are the errors a report really
contains (source A4.2 "unit confusion"): the claim is a power of a thousand away from the evidence
(``SCALE_SLIP``), is the same magnitude with the other sign (``SIGN``), or measures something else
altogether (``UNIT``).
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Final

from verification.config import NumericConfig

__all__ = ["Relation", "agrees", "digits_match", "relate", "within_pct"]

_HUNDRED: Final = Decimal(100)
_THOUSANDS: Final = tuple(Decimal(1000) ** k for k in (1, 2, 3))


class Relation(StrEnum):
    """How an asserted figure relates to a target."""

    MATCH = "match"
    SCALE_SLIP = "scale_slip"
    SIGN = "sign"
    UNIT = "unit"
    OFF = "off"


def agrees(claimed: Decimal, target: Decimal, halfwidth: Decimal, cfg: NumericConfig) -> bool:
    """Return True when ``claimed`` is within tolerance of ``target``.

    The tolerance is the configured percentage, widened to the claim's own rounding half-width but
    never beyond the configured ceiling, so "about $2 billion" cannot meet a $2.4 billion figure.
    """
    if target == 0:
        return abs(claimed) <= halfwidth
    magnitude = abs(target)
    ceiling = magnitude * cfg.max_rounding_tolerance_pct / _HUNDRED
    allowed = max(magnitude * cfg.tolerance_pct / _HUNDRED, min(halfwidth, ceiling))
    return abs(claimed - target) <= allowed


def within_pct(a: Decimal, b: Decimal, pct: Decimal) -> bool:
    """Return True when ``a`` is within ``pct`` percent of ``b`` (exactly equal if ``b`` is 0)."""
    return abs(a - b) <= abs(b) * pct / _HUNDRED


def _slipped(claimed: Decimal, target: Decimal, cfg: NumericConfig) -> bool:
    if claimed == 0 or target == 0:
        return False
    ratio = abs(claimed / target)
    for step in _THOUSANDS:
        for factor in (step, 1 / step):
            if abs(ratio - factor) <= factor * cfg.tolerance_pct / _HUNDRED:
                return True
    return False


def relate(
    claimed: Decimal,
    halfwidth: Decimal,
    claimed_family: str | None,
    target: Decimal,
    target_family: str | None,
    cfg: NumericConfig,
) -> Relation:
    """Return how the asserted figure relates to ``target`` (both in canonical units).

    A family of ``None`` (a bare number whose unit the sentence does not state) is compatible
    with every family.
    """
    if claimed_family and target_family and claimed_family != target_family:
        return Relation.UNIT
    if agrees(claimed, target, halfwidth, cfg):
        return Relation.MATCH
    if target != 0 and agrees(-claimed, target, halfwidth, cfg):
        return Relation.SIGN
    if _slipped(claimed, target, cfg):
        return Relation.SCALE_SLIP
    return Relation.OFF


def digits_match(a: Decimal, b: Decimal, cfg: NumericConfig) -> bool:
    """Return True when ``a`` and ``b`` are the same digits at some power of ten.

    For comparing a figure with a snippet that states it in another scale ("5,200" against
    "$5.2 billion"). Only used where the unit is not at issue.
    """
    if a == 0 or b == 0:
        return a == b
    ratio = abs(a / b)
    exponent = ratio.adjusted()
    for power in (exponent, exponent + 1):
        factor = Decimal(10) ** power
        if abs(ratio - factor) <= factor * cfg.tolerance_pct / _HUNDRED:
            return True
    return False
