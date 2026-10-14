"""The one definition of "these two figures agree" (P28 detection; P29 resolution, triangulation).

Detection, the resolver and triangulation must never disagree about whether two records agree, so
the rule lives here. Two records agree when their canonical values differ by no more than the
tolerance, widened to the rounding the printed (or stored) digits allow. The reference is the
better-tier record (the audited value, PRD §35), else the larger magnitude, so the answer does not
depend on the order the records arrive in.
"""

from __future__ import annotations

from decimal import Decimal

from ara.models.evidence import Evidence
from synthesis.conflict_config import QuantitativeConfig
from synthesis.conflict_values import canonical_value, relative_difference, rounding_half_width

__all__ = ["Comparator", "Pair"]


class Pair:
    """The comparison of two records: how far apart they are and whether that is a disagreement."""

    __slots__ = ("difference", "disagrees", "tolerance")

    def __init__(self, difference: Decimal | None, tolerance: Decimal, disagrees: bool) -> None:
        self.difference = difference
        self.tolerance = tolerance
        self.disagrees = disagrees


class Comparator:
    """Compare numeric evidence under the configured tolerance."""

    def __init__(self, config: QuantitativeConfig) -> None:
        self._cfg = config

    def compare(self, a: Evidence, b: Evidence) -> Pair:
        """Return how far apart ``a`` and ``b`` are and whether they disagree."""
        cfg = self._cfg
        va, vb = canonical_value(a), canonical_value(b)
        if a.source.tier != b.source.tier:
            better, worse = (a, b) if a.source.tier < b.source.tier else (b, a)
            ref, value = canonical_value(better), canonical_value(worse)
        else:
            ref, value = (va, vb) if abs(va) >= abs(vb) else (vb, va)
        tolerance = Decimal(str(cfg.tolerance))
        if cfg.rounding_allowance and ref != 0:
            half_a = rounding_half_width(a.quantity) if a.quantity else None
            half_b = rounding_half_width(b.quantity) if b.quantity else None
            if half_a is not None and half_b is not None:
                tolerance = max(tolerance, (half_a + half_b) / abs(ref))
        difference = relative_difference(value, ref)
        return Pair(difference, tolerance, difference is None or difference > tolerance)

    def agree(self, a: Evidence, b: Evidence) -> bool:
        """Return True when ``a`` and ``b`` agree within tolerance."""
        return not self.compare(a, b).disagrees
