"""Cross-provider reconciliation for T04 (PRD section 35; ledger A-27; Blueprint section 8).

Given the same metric and period from two or more providers, say **how far apart they are and why**.
This is a *report*, not a verdict: the synthesis layer (P28-P29) decides what to do about it, and
the P08 prompt asks that differences be reported, never asserted equal.

Thresholds are the audited ones, not invented here: a relative difference over **1%** is a conflict
for statement-derived figures, and over **5%** is flagged for manual review as the cross-source
threshold (PRD section 35; the 5% figure is ledger row A-27, resolved ``OK``). Missing-period pairs
are not conflicts (same section): a provider that lacks a period simply is not compared for it.

Each comparison is classified before it is measured, because a raw percentage misleads in three
well-understood ways:

* **Scale** - two figures a factor of 1,000 apart are one number in two units, not a 99.9% dispute.
* **Sign** - equal magnitude, opposite sign: a cash-outflow convention (FMP -115.9B, XBRL +115.9B).
* **Definition** - EBITDA, free cash flow and total debt are provider-defined; their differences may
  be real definitions, so a non-match is ``not_comparable`` rather than ``flagged``.

The reference is the most trusted provider present (lowest tier number, then priority), and every
percentage is relative to it. Values are never averaged (``source_tiers.yaml`` policy).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Final

from ara.models.enums import Unit
from tools.fin_models import DataPoint, Discrepancy, DiscrepancyStatus, ProviderName, ProviderValue
from tools.fin_providers import PROFILES

__all__ = [
    "FLAG_TOLERANCE",
    "MATCH_TOLERANCE",
    "classify_pair",
    "reconcile",
]

#: PRD section 35: relative difference above this is a conflict for statement figures.
MATCH_TOLERANCE: Final[Decimal] = Decimal("0.01")
#: PRD section 35 / ledger A-27: cross-source disagreement above this is flagged for review.
FLAG_TOLERANCE: Final[Decimal] = Decimal("0.05")
#: How close a ratio must be to a power of 1,000 to be called a scale error (2%).
_SCALE_SLACK: Final[Decimal] = Decimal("0.02")
_SCALE_FACTORS: Final[tuple[Decimal, ...]] = tuple(Decimal(10) ** n for n in (3, 6, 9, -3, -6, -9))
_PERCENT_FACTORS: Final[tuple[Decimal, ...]] = (Decimal(100), Decimal("0.01"))
_PCT: Final[Decimal] = Decimal("0.0001")

_SEVERITY: Final[dict[DiscrepancyStatus, int]] = {
    "match": 0,
    "minor": 1,
    "not_comparable": 2,
    "flagged": 3,
    "sign_mismatch": 4,
    "scale_mismatch": 5,
    "single_source": -1,
}


def classify_pair(
    value: Decimal,
    reference: Decimal,
    *,
    unit: Unit,
    definition_sensitive: bool = False,
) -> tuple[DiscrepancyStatus, Decimal | None]:
    """Compare one provider's ``value`` with the ``reference`` value.

    Returns:
        ``(status, difference as a percentage of the reference)``. The percentage is None only when
        the reference is zero and the values differ (a relative difference is then undefined).
    """
    if value == reference:
        return "match", Decimal(0)
    if reference == 0:
        return ("flagged", None)
    relative = abs(value - reference) / abs(reference)
    pct = (relative * 100).quantize(_PCT)
    if (
        value != 0
        and (value > 0) != (reference > 0)
        and abs(abs(value) - abs(reference)) / abs(reference) <= MATCH_TOLERANCE
    ):
        return "sign_mismatch", pct
    if value != 0 and _power_of_scale(abs(value / reference), unit):
        return "scale_mismatch", pct
    if relative <= MATCH_TOLERANCE:
        return "match", pct
    if definition_sensitive:
        return "not_comparable", pct
    return ("minor" if relative <= FLAG_TOLERANCE else "flagged"), pct


def _power_of_scale(ratio: Decimal, unit: Unit) -> bool:
    """True when ``ratio`` is within 2% of a power of 1,000 (or 100 for ratio-like units)."""
    factors = _SCALE_FACTORS + (_PERCENT_FACTORS if unit in {Unit.RATIO, Unit.PERCENT} else ())
    return any(abs(ratio / factor - 1) <= _SCALE_SLACK for factor in factors)


def reconcile(points: list[DataPoint] | tuple[DataPoint, ...]) -> tuple[Discrepancy, ...]:
    """Report the discrepancy for every metric and period that two or more providers returned.

    Single-source groups produce no row: there is nothing to compare, and listing hundreds of
    "only one source" lines would bury the comparisons. Their count is the tool's concern.
    """
    groups: dict[tuple[str, date], list[DataPoint]] = defaultdict(list)
    for point in points:
        groups[(point.metric, point.period_end)].append(point)

    rows: list[Discrepancy] = []
    for (metric, end), members in groups.items():
        by_provider: dict[ProviderName, DataPoint] = {}
        for member in members:
            by_provider.setdefault(member.provider, member)
        if len(by_provider) < 2:
            continue
        ordered = sorted(by_provider.values(), key=lambda p: _rank(p.provider))
        reference = ordered[0]
        sensitive = any(p.gaap is False and not p.derived for p in ordered)
        statuses: list[DiscrepancyStatus] = []
        worst_pct: Decimal | None = Decimal(0)
        for other in ordered[1:]:
            status, pct = classify_pair(
                other.quantity.value,
                reference.quantity.value,
                unit=reference.quantity.unit,
                definition_sensitive=sensitive,
            )
            statuses.append(status)
            if pct is None or (worst_pct is not None and pct > worst_pct):
                worst_pct = pct
        overall = max(statuses, key=lambda s: _SEVERITY[s])
        rows.append(
            Discrepancy(
                metric=metric,
                fiscal_label=reference.fiscal_label,
                period_end=end,
                values=tuple(
                    ProviderValue(provider=p.provider, value=p.quantity.value) for p in ordered
                ),
                reference_provider=reference.provider,
                max_diff_pct=worst_pct,
                status=overall,
                note=_note(overall, sensitive),
            )
        )
    rows.sort(key=lambda r: (-r.period_end.toordinal(), r.metric))
    return tuple(rows)


def _rank(provider: ProviderName) -> tuple[int, int]:
    profile = PROFILES[provider]
    return (profile.tier, profile.priority)


def _note(status: DiscrepancyStatus, sensitive: bool) -> str | None:
    if status == "scale_mismatch":
        return "values differ by a power of 1,000: a units or scale error, not a disagreement"
    if status == "sign_mismatch":
        return "equal magnitude, opposite sign: a cash-flow sign convention"
    if status == "not_comparable":
        return "provider-defined metric: the sources may define it differently"
    if status == "flagged":
        return "over the 5% cross-source flag threshold: review manually"
    if sensitive and status == "match":
        return "provider-defined metric; the sources agree here"
    return None
