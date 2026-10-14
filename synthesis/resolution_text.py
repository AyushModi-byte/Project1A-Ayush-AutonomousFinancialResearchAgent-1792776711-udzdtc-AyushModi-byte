"""Templated disclosure sentences for resolutions (P29; Blueprint §8 step 6).

A resolution is always disclosed: the sentence goes into "Cross-Source Findings" and Data
Limitations. The wording is **templated, not generated**: one template per resolution method with
named fields, filled from the evidence. A model never writes it, so it cannot soften, invent or
average. The figures in a sentence are the figures of the evidence records and nothing else.
"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

from ara.errors import SynthesisError
from ara.models.enums import ResolutionMethod, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Quantity
from ara.origins import OriginMap
from synthesis.conflict_values import canonical_value
from synthesis.normalize.unit import canonical_quantity

__all__ = ["TEMPLATES", "describe", "format_value", "listing", "render"]

_STEPS: tuple[tuple[Decimal, str], ...] = (
    (Decimal(10) ** 12, "trillion"),
    (Decimal(10) ** 9, "billion"),
    (Decimal(10) ** 6, "million"),
)

TEMPLATES: dict[ResolutionMethod, str] = {
    ResolutionMethod.RECONCILED_UNITS: (
        "{subject}: sources differed by a power of ten, which is a unit or scale slip rather than "
        "a disagreement. {chosen} is reported; {rejected} was set aside as mis-scaled."
    ),
    ResolutionMethod.SCOPE_SEPARATED: (
        "{subject}: {count} figures were found that may not measure the same thing ({chosen}). "
        "The scope or accounting basis of {unstated} was not stated, so the figures are shown "
        "separately and are not combined."
    ),
    ResolutionMethod.PERIOD_SEPARATED: (
        "{subject}: the figures carry different as-of dates ({chosen}), so each is shown with its "
        "date and none replaces another."
    ),
    ResolutionMethod.RESTATEMENT_LATEST: (
        "{subject} was restated from {rejected} to {chosen}. The latest filing is reported and the "
        "earlier figure is marked superseded."
    ),
    ResolutionMethod.HIGHEST_TIER: (
        "{subject}: sources disagree. {chosen} is reported because it ranks highest on source "
        "reliability ({basis}); the differing {rejected} was set aside. {cause}"
    ),
    ResolutionMethod.RANGE_REPORTED: (
        "{subject}: sources disagree and none could be preferred. The figures range from {low} to "
        "{high}. Reported figures: {chosen}. No single value and no average is reported. {cause}"
    ),
    ResolutionMethod.UNRESOLVED: (
        "{subject}: sources take opposing positions ({chosen}). Both are presented and neither is "
        "preferred."
    ),
}


def _trim(value: Decimal) -> str:
    text = format(value.quantize(Decimal("0.001")).normalize(), "f")
    return text or "0"


def _currency_prefix(quantity: Quantity) -> str:
    code = (quantity.currency or "").upper()
    return "$" if code == "USD" else f"{code} " if code else ""


def format_value(item: Evidence) -> str:
    """Return the record value in plain words, from its canonical form, e.g. ``$61 billion``."""
    if item.quantity is None:
        raise SynthesisError(f"{item.evidence_id} has no quantity to show")
    quantity = canonical_quantity(item.quantity)
    value = canonical_value(item)
    if quantity.unit is Unit.RATIO:
        return f"{_trim(value * 100)}%"
    if quantity.unit in {Unit.CURRENCY, Unit.PER_SHARE}:
        prefix = _currency_prefix(quantity)
        suffix = " per share" if quantity.unit is Unit.PER_SHARE else ""
        sign = "-" if value < 0 else ""
        for size, word in _STEPS:
            if abs(value) >= size:
                return f"{sign}{prefix}{_trim(abs(value) / size)} {word}{suffix}"
        return f"{sign}{prefix}{_trim(abs(value))}{suffix}"
    unit = {Unit.SHARES: " shares", Unit.DAYS: " days"}.get(quantity.unit, "")
    return f"{_trim(value)}{unit}"


def describe(item: Evidence, origins: OriginMap) -> str:
    """Return one record as ``<value> (<source>, tier N[, filed <date>])`` for a disclosure."""
    label = origins.for_provenance(item.source).label
    filed = f", filed {item.filing_date.date().isoformat()}" if item.filing_date else ""
    return f"{format_value(item)} ({label}, tier {item.source.tier}{filed})"


def listing(items: Sequence[str], limit: int) -> str:
    """Join descriptions with ``; `` and say how many more there were beyond ``limit``."""
    if len(items) <= limit:
        return "; ".join(items)
    return "; ".join(items[:limit]) + f"; and {len(items) - limit} more"


def render(method: ResolutionMethod, **fields: str) -> str:
    """Fill the template for ``method``.

    Raises:
        SynthesisError: A field the template needs was not supplied (a programming error that must
            not become a half-empty disclosure).
    """
    try:
        text = TEMPLATES[method].format(**fields)
    except KeyError as exc:
        raise SynthesisError(
            f"the {method.value} disclosure template needs a field that was not supplied: {exc}",
            context={"method": method.value},
        ) from exc
    return " ".join(text.split())
