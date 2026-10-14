"""Grouping evidence and checking comparability before any conflict is declared (P28; PRD §35).

The order is the point (Blueprint §8 step 1): a pair is first checked for *what it measures*. Two
figures are compared only if they are the same entity, the same metric, the same period (or the
same under a compatible fiscal convention), the same unit and currency, the same scope and the
same accounting basis. A pair that differs in any of those is a
:class:`~synthesis.conflict_models.ComparabilityFinding`, never a conflict.

* ``scope`` - ``None`` and ``consolidated`` are the company-wide figure; a segment name is another
  thing (Data Center revenue is not revenue).
* ``basis`` - GAAP (``True``) and non-GAAP (``False``). A record with the basis unstated joins the
  only explicit basis present, and says so (a candidate *definition* cause if it then disagrees);
  with both bases present it stays apart, because guessing which it meant would hide the question.
* ``unit`` / ``currency`` - a margin as a ratio and a dollar amount are not the same quantity, and
  USD is not EUR without a dated rate (nothing here converts).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from ara.models.enums import EvidenceKind
from ara.models.evidence import Evidence
from synthesis.conflict_models import ComparabilityFinding, FindingKind
from synthesis.conflict_values import period_of, quantity_of
from synthesis.temporal import compare_periods

__all__ = ["Bucket", "GroupKey", "comparable_buckets", "group_numeric"]

GroupKey = tuple[str, str, str]
"""``(entity, metric, fiscal label)``: the PRD §35 grouping key."""
_CONSOLIDATED = "consolidated"


@dataclass(slots=True)
class Bucket:
    """Records that are directly comparable, plus whether any of them left the basis unstated."""

    members: list[Evidence]
    basis_unstated: bool = False
    scope_unstated: bool = False


@dataclass(slots=True)
class Grouped:
    """The numeric evidence by key, and how many records could not be keyed."""

    groups: dict[GroupKey, list[Evidence]] = field(default_factory=dict)
    skipped_no_entity: int = 0


def group_numeric(evidence: list[Evidence]) -> Grouped:
    """Group numeric evidence by (entity, metric, period label); drop what has no entity."""
    groups: dict[GroupKey, list[Evidence]] = defaultdict(list)
    out = Grouped()
    for item in evidence:
        if item.kind is not EvidenceKind.NUMERIC or item.quantity is None or item.period is None:
            continue
        if item.entity_id is None or item.metric is None:
            out.skipped_no_entity += 1
            continue
        groups[(item.entity_id, item.metric, item.period.fiscal_label)].append(item)
    out.groups = dict(groups)
    return out


def _scope_key(item: Evidence) -> str:
    return (item.scope or _CONSOLIDATED).strip().lower()


def _finding(
    key: GroupKey, kind: FindingKind, members: list[Evidence], reason: str
) -> ComparabilityFinding:
    return ComparabilityFinding(
        entity_id=key[0],
        metric=key[1],
        period_label=key[2],
        kind=kind,
        members=tuple(sorted(m.evidence_id for m in members)),
        reason=reason,
    )


def _period_buckets(
    key: GroupKey, members: list[Evidence], findings: list[ComparabilityFinding]
) -> list[list[Evidence]]:
    """Split by period comparability; an incomparable pair is a finding, not a conflict."""
    buckets: list[list[Evidence]] = []
    for item in sorted(members, key=lambda e: e.evidence_id):
        for bucket in buckets:
            if compare_periods(period_of(bucket[0]), period_of(item)).comparable:
                bucket.append(item)
                break
        else:
            buckets.append([item])
    if len(buckets) > 1:
        heads = [b[0] for b in buckets]
        reason = (
            compare_periods(period_of(heads[0]), period_of(heads[1])).reason
            or "the periods cover different time"
        )
        findings.append(_finding(key, "period", heads, reason))
    return buckets


def _split_basis(members: list[Evidence]) -> list[Bucket]:
    """Split one unit/currency/scope class by accounting basis."""
    explicit = {m.gaap_basis for m in members if m.gaap_basis is not None}
    if len(explicit) <= 1:
        return [
            Bucket(
                members,
                basis_unstated=any(m.gaap_basis is None for m in members) and bool(explicit),
            )
        ]
    by_basis: dict[bool | None, list[Evidence]] = defaultdict(list)
    for item in members:
        by_basis[item.gaap_basis].append(item)
    return [Bucket(v) for _, v in sorted(by_basis.items(), key=lambda kv: str(kv[0]))]


def comparable_buckets(
    key: GroupKey, members: list[Evidence], findings: list[ComparabilityFinding]
) -> list[Bucket]:
    """Return the sets of directly comparable records in a group, recording what was set apart.

    Raises nothing; every difference that stops two records being compared is appended to
    ``findings`` with its reason.
    """
    out: list[Bucket] = []
    for period_bucket in _period_buckets(key, members, findings):
        by_kind: dict[tuple[str, str | None, str], list[Evidence]] = defaultdict(list)
        for item in period_bucket:
            quantity = quantity_of(item)
            by_kind[(quantity.unit.value, quantity.currency, _scope_key(item))].append(item)
        classes = [by_kind[k] for k in sorted(by_kind, key=str)]
        if len(classes) > 1:
            _note_class_differences(key, sorted(by_kind, key=str), by_kind, findings)
        for cls in classes:
            for bucket in _split_basis(cls):
                bucket.scope_unstated = any(m.scope is None for m in bucket.members) and any(
                    m.scope is not None for m in bucket.members
                )
                out.append(bucket)
        _note_basis_differences(key, classes, findings)
    return out


def _note_class_differences(
    key: GroupKey,
    keys: list[tuple[str, str | None, str]],
    by_kind: dict[tuple[str, str | None, str], list[Evidence]],
    findings: list[ComparabilityFinding],
) -> None:
    first = keys[0]
    for other in keys[1:]:
        members = by_kind[first] + by_kind[other]
        if first[0] != other[0]:
            kind: FindingKind = "unit"
            reason = f"measured in {first[0]} by one source and {other[0]} by another"
        elif first[1] != other[1]:
            kind = "currency"
            reason = (
                f"stated in {first[1]} by one source and {other[1]} by another; no rate applied"
            )
        else:
            kind = "scope"
            reason = f"one is the {first[2]} figure and the other the {other[2]} figure"
        findings.append(_finding(key, kind, members, reason))


def _note_basis_differences(
    key: GroupKey, classes: list[list[Evidence]], findings: list[ComparabilityFinding]
) -> None:
    for cls in classes:
        gaap = [m for m in cls if m.gaap_basis is True]
        non_gaap = [m for m in cls if m.gaap_basis is False]
        if gaap and non_gaap:
            findings.append(
                _finding(
                    key,
                    "basis",
                    gaap + non_gaap,
                    "one figure is GAAP and the other non-GAAP; they define the metric differently",
                )
            )
