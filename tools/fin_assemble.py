"""Turn each provider's raw rows into one aligned, labelled, derived set of datapoints (T04).

This is where four dialects become one. For every provider's period it finds the canonical period
(:class:`~tools.fin_normalize.PeriodResolver`), builds a :class:`~tools.fin_models.DataPoint` with a
validated :class:`~ara.models.primitives.Quantity`, and computes what some providers do not publish:

* **Free cash flow** = operating cash flow - capital expenditure, where a provider lacks it.
* **Margins and the current ratio** from two reported lines, where a provider lacks them.

Both are marked ``derived`` with the formula in ``source_field``, so a computed number can never
pass for a reported one (CLAUDE.md section 0.2: nothing is presented as data that was not
retrieved). Arithmetic is :class:`~decimal.Decimal` throughout; the LLM never touches a figure
(PRD section 41).

A currency figure with no known currency is **dropped and noted**, never given a default of USD: a
euro figure labelled dollars is exactly the unit confusion this tool exists to prevent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Final

from ara.models.enums import CURRENCY_UNITS, Scale, Unit
from ara.models.primitives import Quantity
from tools.fin_metrics import DERIVED_RATIOS, METRICS, RATIO_METRICS
from tools.fin_models import DataPoint, PeriodRecord, ProviderName
from tools.fin_normalize import PeriodResolver
from tools.fin_providers import PROFILES, FetchRequest, ProviderFetch, RawPeriod, RawValue

__all__ = ["Assembly", "assemble"]

_RATIO_PLACES: Final[Decimal] = Decimal("0.000001")
_METRIC_ORDER: Final[dict[str, int]] = {
    **{m.name: i for i, m in enumerate(METRICS)},
    **{name: 1000 + i for i, name in enumerate(RATIO_METRICS)},
}


@dataclass(slots=True)
class Assembly:
    """The merged result: aligned periods, datapoints, and what was dropped or missing."""

    periods: tuple[PeriodRecord, ...] = ()
    datapoints: tuple[DataPoint, ...] = ()
    covered: dict[ProviderName, tuple[date, ...]] = field(default_factory=dict)
    missing: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)


def assemble(
    fetches: list[ProviderFetch], request: FetchRequest, wanted: frozenset[str] | None
) -> Assembly:
    """Merge ``fetches`` into one :class:`Assembly`.

    Args:
        fetches: Successful provider results.
        request: The request they answered.
        wanted: Canonical metric names to keep, or None for all.
    """
    ordered = sorted(fetches, key=lambda f: PROFILES[f.provider].priority)
    resolver = PeriodResolver(
        request.kind, frozenset(f.provider for f in ordered if PROFILES[f.provider].exact_dates)
    )
    for fetch in ordered:
        for period in fetch.periods:
            resolver.add(fetch.provider, period.end, start=period.start, label=period.label)
    records = resolver.records()[: request.count]
    keep_ends = {record.period.end for record in records}
    by_end = {record.period.end: record for record in records}

    assembly = Assembly(periods=records)
    points: list[DataPoint] = []
    for fetch in ordered:
        covered: set[date] = set()
        for period in fetch.periods:
            canonical = resolver.canonical_end(fetch.provider, period.end)
            if canonical not in keep_ends:
                continue
            covered.add(canonical)
            values = _with_derived(period, request)
            for value in values:
                if wanted is not None and value.metric not in wanted:
                    continue
                point = _point(value, fetch.provider, period, by_end[canonical], assembly.notes)
                if point is not None:
                    points.append(point)
        assembly.covered[fetch.provider] = tuple(sorted(covered, reverse=True))

    points.sort(
        key=lambda p: (
            -p.period_end.toordinal(),
            _METRIC_ORDER.get(p.metric, 999),
            PROFILES[p.provider].priority,
        )
    )
    assembly.datapoints = tuple(points)
    assembly.missing = tuple(
        f"{provider}: {by_end[end].period.fiscal_label}"
        for provider, ends in assembly.covered.items()
        if ends
        for end in sorted(keep_ends, reverse=True)
        if end not in ends
    )
    return assembly


def _with_derived(period: RawPeriod, request: FetchRequest) -> list[RawValue]:
    """Return ``period``'s values plus whatever ARA-1 can compute that the provider did not send."""
    values = list(period.values)
    have = {v.metric: v for v in values}
    names = {m.name for m in request.metrics}
    if "FreeCashFlow" in names and "FreeCashFlow" not in have:
        ocf, capex = have.get("OperatingCashFlow"), have.get("CapitalExpenditure")
        if ocf is not None and capex is not None:
            values.append(
                RawValue(
                    metric="FreeCashFlow",
                    value=ocf.value - capex.value,
                    unit=Unit.CURRENCY,
                    source_field="derived: OperatingCashFlow - CapitalExpenditure",
                    gaap=False,
                )
            )
    if request.want_ratios:
        for ratio, (numerator, denominator) in DERIVED_RATIOS.items():
            top, bottom = have.get(numerator), have.get(denominator)
            if ratio in have or top is None or bottom is None or bottom.value == 0:
                continue
            values.append(
                RawValue(
                    metric=ratio,
                    value=(top.value / bottom.value).quantize(_RATIO_PLACES),
                    unit=Unit.RATIO,
                    source_field=f"derived: {numerator} / {denominator}",
                    gaap=None,
                )
            )
        ratio_names = set(RATIO_METRICS)
        values = [v for v in values if v.metric in ratio_names]
    return values


def _point(
    value: RawValue,
    provider: ProviderName,
    period: RawPeriod,
    record: PeriodRecord,
    notes: list[str],
) -> DataPoint | None:
    """Build one validated :class:`DataPoint`, or None (with a note) when it cannot be built."""
    currency = period.currency if value.unit in CURRENCY_UNITS else None
    if value.unit in CURRENCY_UNITS and currency is None:
        notes.append(
            f"{provider}: {value.metric} for {record.period.fiscal_label} dropped - the source "
            "did not state a currency and none is assumed"
        )
        return None
    return DataPoint(
        metric=value.metric,
        quantity=Quantity(
            value=value.value,
            unit=value.unit,
            scale=Scale.UNITS,
            currency=currency,
            as_reported=value.as_reported,
        ),
        period_end=record.period.end,
        fiscal_label=record.period.fiscal_label,
        provider=provider,
        source_field=value.source_field,
        gaap=value.gaap,
        derived=value.source_field.startswith("derived:"),
        reported_scale=value.reported_scale,
        reported_period_end=period.end if period.end != record.period.end else None,
        filed=value.filed,
        accession=value.accession,
        restated=value.restated,
        as_reported=value.as_reported,
    )
