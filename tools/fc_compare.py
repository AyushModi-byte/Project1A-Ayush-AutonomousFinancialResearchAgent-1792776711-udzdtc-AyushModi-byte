"""Deterministic comparison and the verdict rule for ``fact_checker`` (T11).

Pure functions, no I/O, no clock, no model: the same inputs always give the same verdict, which is
what lets the tests pin every branch. Two stages.

**Compare one value** (:func:`compare_value`): the claim against one origin's figure for the claimed
period. Beyond "equal or not" it names *why* a mismatch happened when the cause is mechanical -
the claim is a thousand times the evidence (``scale_mismatch``), has the evidence's magnitude with
the other sign (``sign_mismatch``), or equals the same origin's figure for a *different* period
(``period_mismatch``) - because those are the errors a report actually contains (source A4.2
"unit confusion", FA-3 temporal mixing), and "wrong by 12 %" would hide them.

**Judge the evidence** (:func:`judge`): origins, not records, are counted. Two records from one
origin are one vote, so a mirror cannot corroborate its source. ``verified`` needs the configured
number of independent origins in agreement and none against; one origin - however primary - is
``unverifiable_single_source`` with a capped confidence (ERROR_LOG R5, prompt requirement 5).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from statistics import fmean
from typing import Final

from ara.models.enums import Unit
from tools.fc_config import FactCheckConfig, ResolvedOrigin
from tools.fc_models import EvidenceItem, Relation, VerdictName
from tools.fc_parse import NumericClaim

__all__ = ["Candidate", "Judgement", "compare_value", "judge"]

_CONTRADICTING: Final[frozenset[Relation]] = frozenset(
    {"contradicts", "scale_mismatch", "period_mismatch", "sign_mismatch"}
)
_HUNDRED: Final = Decimal(100)
_SCALE_STEPS: Final = tuple(Decimal(1000) ** k for k in (1, 2, 3))
_PCT_PLACES: Final = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class Candidate:
    """One origin's figure for one period, ready to compare."""

    origin: ResolvedOrigin
    source: str
    value: Decimal
    unit: Unit
    currency: str | None
    period_label: str
    period_end: date | None = None
    evidence_id: str | None = None
    url: str | None = None
    accession: str | None = None
    retrieved_at: datetime | None = None


def _pct(numerator: Decimal, denominator: Decimal) -> Decimal | None:
    if denominator == 0:
        return None
    return (abs(numerator) / abs(denominator) * _HUNDRED).quantize(_PCT_PLACES)


def _item(cand: Candidate, relation: Relation, detail: str, diff: Decimal | None) -> EvidenceItem:
    return EvidenceItem(
        origin_id=cand.origin.id,
        origin_label=cand.origin.label,
        origin_kind=cand.origin.kind,
        tier=cand.origin.tier,
        source=cand.source,
        relation=relation,
        detail=detail,
        value=cand.value,
        unit=cand.unit.value,
        currency=cand.currency,
        period_label=cand.period_label,
        period_end=cand.period_end,
        diff_pct=diff,
        evidence_id=cand.evidence_id,
        url=cand.url,
        accession=cand.accession,
        retrieved_at=cand.retrieved_at,
    )


def _agrees(claimed: Decimal, evidence: Decimal, halfwidth: Decimal, cfg: FactCheckConfig) -> bool:
    """Return True when ``claimed`` is within tolerance, widened to the claim's own precision."""
    ceiling = abs(evidence) * cfg.max_rounding_tolerance_pct / _HUNDRED
    allowed = max(abs(evidence) * cfg.tolerance_pct / _HUNDRED, min(halfwidth, ceiling))
    return abs(claimed - evidence) <= allowed


def _scale_factor(claimed: Decimal, evidence: Decimal, cfg: FactCheckConfig) -> Decimal | None:
    """Return the power of 1000 by which ``claimed`` overshoots or undershoots ``evidence``."""
    if claimed == 0 or evidence == 0:
        return None
    ratio = abs(claimed / evidence)
    for step in _SCALE_STEPS:
        for factor in (step, 1 / step):
            if abs(ratio - factor) <= factor * cfg.tolerance_pct / _HUNDRED:
                return factor
    return None


def compare_value(
    claim: NumericClaim,
    target: Candidate,
    other_periods: Sequence[Candidate],
    cfg: FactCheckConfig,
) -> EvidenceItem:
    """Compare the claim with one origin's figure for the claimed period.

    Args:
        claim: The validated numeric claim.
        target: The origin's figure for the period the claim names.
        other_periods: The same origin's figures for *other* periods, used to name a period slip.
        cfg: Tolerances.
    """
    claimed, halfwidth = claim.value, claim.halfwidth
    if claim.currency and target.currency and claim.currency != target.currency:
        return _item(
            target,
            "not_comparable",
            f"the claim is in {claim.currency} but this origin reports {target.currency}; "
            "no currency conversion is attempted",
            None,
        )
    diff = _pct(claimed - target.value, target.value)
    if _agrees(claimed, target.value, halfwidth, cfg):
        return _item(target, "supports", "within tolerance of the claimed period's figure", diff)
    factor = _scale_factor(claimed, target.value, cfg)
    if factor is not None:
        word = f"{int(factor)}x" if factor > 1 else f"1/{int(1 / factor)} of"
        return _item(
            target,
            "scale_mismatch",
            f"the claim is {word} this origin's figure: a unit or scale error, not a disagreement",
            diff,
        )
    if target.value != 0 and _agrees(claimed, -target.value, halfwidth, cfg):
        return _item(
            target,
            "sign_mismatch",
            "same magnitude as this origin's figure but the opposite sign",
            diff,
        )
    for other in other_periods:
        if other.value != 0 and _agrees(claimed, other.value, halfwidth, cfg):
            return _item(
                target,
                "period_mismatch",
                f"the claimed figure matches {other.period_label}, not {target.period_label}",
                diff,
            )
    return _item(target, "contradicts", "outside tolerance of the claimed period's figure", diff)


@dataclass(frozen=True, slots=True)
class Judgement:
    """The verdict and the numbers behind it."""

    verdict: VerdictName
    confidence: float
    discrepancy_pct: Decimal | None
    independent_support: int
    flag_for_review: bool
    notes: tuple[str, ...]


def _per_origin(items: Sequence[EvidenceItem]) -> dict[str, list[EvidenceItem]]:
    grouped: dict[str, list[EvidenceItem]] = {}
    for item in items:
        grouped.setdefault(item.origin_id, []).append(item)
    return grouped


def _stance(group: Sequence[EvidenceItem]) -> str:
    """One origin's vote; a contradicting record outweighs a supporting one from the same origin."""
    relations = {i.relation for i in group}
    if relations & _CONTRADICTING:
        return "against"
    return "for" if "supports" in relations else "abstain"


def _spread_flag(items: Sequence[EvidenceItem], cfg: FactCheckConfig) -> bool:
    """A4.3: sources disagreeing among themselves by more than the flag threshold."""
    values = [
        i.value
        for i in items
        if i.value is not None and i.relation != "not_comparable" and i.unit == items[0].unit
    ]
    if len(values) < 2:
        return False
    reference = max(values, key=abs)
    spread = _pct(max(values) - min(values), reference)
    return spread is not None and spread > cfg.flag_pct


def _reference_diff(items: Sequence[EvidenceItem], decisive: Sequence[str]) -> Decimal | None:
    """Claim-vs-evidence gap against the highest-tier decisive origin."""
    pool = [i for i in items if i.origin_id in decisive and i.diff_pct is not None]
    if not pool:
        return None
    return min(pool, key=lambda i: i.tier).diff_pct


def judge(
    items: Sequence[EvidenceItem], cfg: FactCheckConfig, *, qualitative: bool = False
) -> Judgement:
    """Apply the independence rule to the evidence and return the verdict."""
    groups = _per_origin(items)
    stances = {oid: _stance(group) for oid, group in groups.items()}
    support = [oid for oid, s in stances.items() if s == "for"]
    against = [oid for oid, s in stances.items() if s == "against"]
    tier_of = {oid: min(i.tier for i in group) for oid, group in groups.items()}
    primary = {
        oid: any(i.origin_kind in {"primary", "issuer"} for i in g) for oid, g in groups.items()
    }
    flag = _spread_flag(items, cfg)
    notes: list[str] = []
    abstained = len(groups) - len(support) - len(against)
    if abstained:
        notes.append(f"{abstained} origin(s) returned evidence that neither supports nor refutes")

    def weight(ids: Sequence[str]) -> float:
        return fmean(cfg.tier_weight(tier_of[i]) for i in ids)

    def capped(ids: Sequence[str], *, bonus: bool) -> float:
        conf = weight(ids)
        c = cfg.confidence
        if len(ids) < cfg.min_independent_origins:
            return min(conf, c.single_primary_cap if primary[ids[0]] else c.single_other_cap)
        extra = len(ids) - cfg.min_independent_origins
        conf = min(c.verified_cap, conf + (c.corroboration_bonus * extra if bonus else 0.0))
        return conf

    verdict: VerdictName
    if not support and not against:
        verdict, conf, decisive = "unverifiable_no_evidence", 0.0, []
        notes.append("no origin returned evidence that could be compared with the claim")
    elif support and against:
        verdict, decisive = "sources_disagree", [*support, *against]
        conf = min(weight(decisive), 0.5) * 0.5
        notes.append(
            f"{len(support)} origin(s) support the claim and {len(against)} contradict it; "
            "the claim is not verified. Review the evidence."
        )
    elif against:
        verdict, decisive = "contradicted", against
        conf = capped(against, bonus=True)
    elif len(support) >= cfg.min_independent_origins:
        verdict, decisive = "verified", support
        conf = capped(support, bonus=True)
    else:
        verdict, decisive = "unverifiable_single_source", support
        conf = capped(support, bonus=False)
        notes.append(
            f"only one origin ({support[0]}) supports the claim; ARA-1 requires "
            f"{cfg.min_independent_origins} independent origins, so confidence is capped at "
            f"{conf:.2f}"
        )
    if qualitative:
        conf = min(conf, cfg.confidence.qualitative_cap)
    if flag:
        notes.append(
            f"origins disagree with one another by more than {cfg.flag_pct}%: flagged for review"
        )
    if verdict == "sources_disagree":
        gaps = [i.diff_pct for i in items if i.diff_pct is not None]
        discrepancy = max(gaps) if gaps else None
    else:
        discrepancy = _reference_diff(items, decisive)
    return Judgement(verdict, round(conf, 4), discrepancy, len(support), flag, tuple(notes))
