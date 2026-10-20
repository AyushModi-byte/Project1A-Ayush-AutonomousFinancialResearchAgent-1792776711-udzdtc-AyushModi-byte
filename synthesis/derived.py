"""Derived analysis: which value to compute from, and the calculations to request (P30; PRD §42).

The language model never does arithmetic and neither does synthesis: growth and margins are
requested from the calculation engine (T12) through a :class:`CalculationProvider` and come back as
:class:`~ara.models.synthesis.CalcRecord` objects with their formula, inputs and evidence ids.
``synthesis`` may not import ``tools``, so the provider is injected (``agent.synth_calc`` adapts the
tool); without one nothing is derived and the result says so.

**Which value is computed from.** Only a *settled* value: the figure P29 resolved to (a tier win, a
restatement, a scale correction) or, where the sources agree, the best-tier record. A group whose
resolution was a range, a separated scope or an unresolved disagreement is skipped and named,
because a growth rate on a figure nobody could settle would be a precise-looking guess.

Calculations are de-duplicated against those already in the state (same type, kind and inputs), so
only genuinely new ones count as original (AD-3).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from ara.errors import CalcError
from ara.models.enums import CalcType, ResolutionMethod
from ara.models.evidence import Evidence
from ara.models.primitives import Period
from ara.models.synthesis import CalcRecord, Conflict, Resolution
from synthesis.conflict_groups import comparable_buckets, group_numeric
from synthesis.conflict_models import ComparabilityFinding
from synthesis.conflict_values import period_of, reference_of
from synthesis.synth_config import DerivedConfig

__all__ = [
    "CalculationProvider",
    "DerivedAnalyzer",
    "DerivedResult",
    "GrowthFact",
    "MarginFact",
    "Settled",
    "SettledValues",
    "settle_values",
]

_SETTLING = frozenset(
    {
        ResolutionMethod.HIGHEST_TIER,
        ResolutionMethod.RESTATEMENT_LATEST,
        ResolutionMethod.RECONCILED_UNITS,
    }
)
_MARGIN_NUMERATOR = {"gross": "gross_profit", "operating": "operating_income", "net": "net_income"}
_YEAR_DAYS = 365


class CalculationProvider(Protocol):
    """Runs one calculation on named evidence operands (``agent.synth_calc`` provides T12)."""

    async def calculate(
        self,
        calc_type: CalcType,
        operands: Mapping[str, Evidence],
        *,
        kind: str | None,
        entity_id: str,
    ) -> CalcRecord:
        """Return the calculation record.

        Raises:
            ara.errors.CalcError: The operands cannot support the calculation.
        """
        ...


@dataclass(frozen=True, slots=True)
class Settled:
    """The value to compute from for one (entity, metric, period), and who else holds it."""

    evidence: Evidence
    supporting: tuple[str, ...]
    """Evidence ids of every record that holds this value (the chosen one included)."""


@dataclass(frozen=True, slots=True)
class SettledValues:
    """Settled values by (entity, metric, period label), and what could not be settled."""

    values: Mapping[tuple[str, str, str], Settled]
    notes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GrowthFact:
    """A year-over-year growth rate and the calculation behind it."""

    entity_id: str
    metric: str
    period: Period
    prior: Period
    growth: Decimal
    calc_id: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class MarginFact:
    """A margin and the calculation behind it."""

    entity_id: str
    kind: str
    period: Period
    margin: Decimal
    calc_id: str
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class DerivedResult:
    """Calculations requested, the facts read from them, and what was skipped."""

    calculations: tuple[CalcRecord, ...] = ()
    new_calculations: int = 0
    growth: tuple[GrowthFact, ...] = ()
    margins: tuple[MarginFact, ...] = ()
    notes: tuple[str, ...] = ()


def _preference(members: Sequence[Evidence]) -> tuple[int, int]:
    """Rank a bucket: consolidated before segment, GAAP before unstated before non-GAAP."""
    scope = 0 if all(m.scope in (None, "consolidated") for m in members) else 1
    if all(m.gaap_basis is True for m in members):
        basis = 0
    elif any(m.gaap_basis is False for m in members) and all(
        m.gaap_basis is not True for m in members
    ):
        basis = 2
    else:
        basis = 1
    return scope, basis


def settle_values(
    evidence: Sequence[Evidence],
    conflicts: Sequence[Conflict],
    resolutions: Sequence[Resolution],
) -> SettledValues:
    """Return one settled record per (entity, metric, period), skipping what was not settled."""
    by_members = {frozenset(c.members): c for c in conflicts}
    resolved = {r.conflict_id: r for r in resolutions}
    by_id = {e.evidence_id: e for e in evidence}
    grouped = group_numeric(list(evidence))
    sink: list[ComparabilityFinding] = []
    values: dict[tuple[str, str, str], Settled] = {}
    notes: list[str] = []
    for key in sorted(grouped.groups):
        buckets = comparable_buckets(key, grouped.groups[key], sink)
        if not buckets:
            continue
        best = min(buckets, key=lambda b: _preference(b.members))
        ids = frozenset(m.evidence_id for m in best.members)
        conflict = by_members.get(ids)
        label = "/".join(key)
        if conflict is None:
            values[key] = Settled(reference_of(best.members), tuple(sorted(ids)))
            continue
        resolution = resolved.get(conflict.conflict_id)
        if resolution is None or resolution.method not in _SETTLING:
            how = resolution.method.value if resolution else "unresolved"
            notes.append(f"{label} was not settled ({how}); nothing is computed from it")
            continue
        chosen = [by_id[i] for i in resolution.chosen_evidence if i in by_id]
        if chosen:
            values[key] = Settled(reference_of(chosen), tuple(sorted(resolution.chosen_evidence)))
    return SettledValues(values, tuple(notes))


def _span_days(period: Period) -> int:
    return (period.end - period.start).days


class DerivedAnalyzer:
    """Request growth and margin calculations for the settled values."""

    def __init__(self, config: DerivedConfig, provider: CalculationProvider | None) -> None:
        self._cfg = config
        self._provider = provider

    async def run(
        self, settled: SettledValues, existing: Sequence[CalcRecord] = ()
    ) -> DerivedResult:
        """Compute what the settled values support; reuse calculations already made."""
        if self._provider is None:
            return DerivedResult(
                notes=("no calculation engine is wired: growth and margins were not computed",)
            )
        known = {_signature(c): c for c in existing}
        notes = list(settled.notes)
        records: list[CalcRecord] = []
        fresh = 0
        growth: list[GrowthFact] = []
        margins: list[MarginFact] = []

        async def request(
            calc_type: CalcType, operands: Mapping[str, Evidence], kind: str | None, entity: str
        ) -> CalcRecord | None:
            nonlocal fresh
            sig = (
                calc_type.value,
                kind,
                tuple(sorted((n, e.evidence_id) for n, e in operands.items())),
            )
            if sig in known:
                return known[sig]
            assert self._provider is not None  # noqa: S101 - checked above
            try:
                record = await self._provider.calculate(
                    calc_type, operands, kind=kind, entity_id=entity
                )
            except CalcError as exc:
                notes.append(f"{calc_type.value} for {entity} was refused: {str(exc)[:160]}")
                return None
            known[sig] = record
            records.append(record)
            fresh += 1
            return record

        for (entity, metric), series in self._series(settled).items():
            if metric not in self._cfg.growth_metrics:
                continue
            for cur, prior in self._pairs(series)[: self._cfg.max_per_metric]:
                record = await request(
                    CalcType.GROWTH_YOY,
                    {"current": cur.evidence, "prior": prior.evidence},
                    None,
                    entity,
                )
                if record is not None:
                    growth.append(
                        GrowthFact(
                            entity,
                            metric,
                            period_of(cur.evidence),
                            period_of(prior.evidence),
                            record.result.value,
                            record.calc_id,
                            record.input_evidence_ids,
                        )
                    )
        for kind, numerator in self._cfg.margins.items():
            for entity, labels in self._margin_periods(settled, numerator):
                for label in labels[: self._cfg.max_per_metric]:
                    num = settled.values[(entity, numerator, label)]
                    den = settled.values[(entity, self._cfg.revenue_metric, label)]
                    record = await request(
                        CalcType.MARGIN,
                        {_MARGIN_NUMERATOR[kind]: num.evidence, "revenue": den.evidence},
                        kind,
                        entity,
                    )
                    if record is not None:
                        margins.append(
                            MarginFact(
                                entity,
                                kind,
                                period_of(num.evidence),
                                record.result.value,
                                record.calc_id,
                                record.input_evidence_ids,
                            )
                        )
        for numerator, denominator in self._cfg.ratios.values():
            taken: dict[str, int] = {}
            for entity, label in self._ratio_periods(settled, numerator, denominator):
                taken[entity] = taken.get(entity, 0) + 1
                if taken[entity] > self._cfg.max_per_metric:
                    continue
                await request(
                    CalcType.RATIO,
                    {
                        "numerator": settled.values[(entity, numerator, label)].evidence,
                        "denominator": settled.values[(entity, denominator, label)].evidence,
                    },
                    None,
                    entity,
                )
        return DerivedResult(
            calculations=tuple(records),
            new_calculations=fresh,
            growth=tuple(growth),
            margins=tuple(margins),
            notes=tuple(notes),
        )

    # ------------------------------------------------------------------------------ helpers
    @staticmethod
    def _series(settled: SettledValues) -> dict[tuple[str, str], list[Settled]]:
        out: dict[tuple[str, str], list[Settled]] = {}
        for (entity, metric, _), item in sorted(settled.values.items()):
            out.setdefault((entity, metric), []).append(item)
        for items in out.values():
            items.sort(key=lambda s: period_of(s.evidence).end, reverse=True)
        return dict(sorted(out.items()))

    def _pairs(self, series: list[Settled]) -> list[tuple[Settled, Settled]]:
        """Pair each period with the one about a year earlier, newest first."""
        slack = self._cfg.period_match_days
        pairs: list[tuple[Settled, Settled]] = []
        for cur in series:
            p = period_of(cur.evidence)
            for prev in series:
                q = period_of(prev.evidence)
                if (
                    p.convention == q.convention
                    and abs((p.end - q.end).days - _YEAR_DAYS) <= slack
                    and abs(_span_days(p) - _span_days(q)) <= slack
                ):
                    pairs.append((cur, prev))
                    break
        return pairs

    @staticmethod
    def _ratio_periods(
        settled: SettledValues, numerator: str, denominator: str
    ) -> list[tuple[str, str]]:
        """Return (entity, label) where both operands are held, newest period first."""
        rows = [
            (period_of(item.evidence).end, entity, label)
            for (entity, metric, label), item in settled.values.items()
            if metric == numerator and (entity, denominator, label) in settled.values
        ]
        return [(entity, label) for _, entity, label in sorted(rows, reverse=True)]

    def _margin_periods(
        self, settled: SettledValues, numerator: str
    ) -> list[tuple[str, list[str]]]:
        by_entity: dict[str, list[tuple[Period, str]]] = {}
        for (entity, metric, label), item in settled.values.items():
            if metric == numerator and (entity, self._cfg.revenue_metric, label) in settled.values:
                by_entity.setdefault(entity, []).append((period_of(item.evidence), label))
        return [
            (entity, [label for _, label in sorted(rows, key=lambda r: r[0].end, reverse=True)])
            for entity, rows in sorted(by_entity.items())
        ]


def _signature(record: CalcRecord) -> tuple[str, str | None, tuple[tuple[str, str], ...]]:
    kind = record.calc_type.value
    names = tuple(sorted(record.input_evidence.items()))
    margin_kind = None
    if record.calc_type is CalcType.MARGIN:
        for k, name in _MARGIN_NUMERATOR.items():
            if name in record.inputs:
                margin_kind = k
    return kind, margin_kind, names
