"""Numerical verification (P31; Blueprint §10 stage 4): every figure against its sources.

Deterministic and first (ADR-008): no model is consulted here, and nothing a model says later can
undo a finding made here.

**The primary figure** (what the claim stands on) is compared with the figures of the evidence and
calculations it cites. A match needs the same family (money, percent, per share, count), the same
sign and a value within tolerance, widened to the claim's own rounding. A mismatch is named: a
period slip (it matches a figure of another period), a scale slip (a power of a thousand away), a
sign error, a unit error, or a plain wrong number. Where exactly one cited figure could be meant,
the finding carries the repair; otherwise the claim is removed rather than guessed at.

**Every other figure in the sentence** must appear among the cited evidence or calculations;
a derived number (a growth rate, a margin) that no calculation produced is ungrounded.

**Calculations** are rerun through the calculation engine from the *current* evidence; a stored
result the engine does not reproduce is a mismatch, and a claim is compared with the rerun result,
not the stored one.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from ara.errors import CalcError
from ara.models.enums import ClaimKind
from ara.models.evidence import Evidence
from ara.models.primitives import Period, Quantity
from ara.models.synthesis import CalcRecord
from verification.claims import Subject
from verification.classify import fiscal_labels
from verification.compare import Relation, digits_match, relate, within_pct
from verification.context import VerificationContext
from verification.figures import (
    Figure,
    canonical_of_quantity,
    extract_figures,
    family_of,
    render_like,
)
from verification.mapping import Mapped
from verification.models import Check, Fix, Issue, IssueCode, TextEdit

__all__ = [
    "NumericResult",
    "Target",
    "build_pool",
    "check_numeric",
    "figure_in_pool",
    "period_ok",
]


@dataclass(frozen=True, slots=True)
class Target:
    """One figure the claim may be standing on."""

    canonical: Decimal
    family: str
    period: Period | None
    source_id: str
    quantity: Quantity | None
    evidence: Evidence | None = None


@dataclass(frozen=True, slots=True)
class NumericResult:
    """Findings of the numeric stage and the evidence that carried the primary figure."""

    issues: tuple[Issue, ...]
    supporting: tuple[Evidence, ...]
    calc_results: dict[str, CalcRecord]
    """The rerun record of each calculation (the stored one where the engine could not rerun)."""


def period_ok(claimed: Period | None, target: Period | None) -> bool:
    """Return True when the periods can be compared (an unstated one cannot disagree)."""
    return claimed is None or target is None or claimed.comparable_to(target)


async def _rerun(
    record: CalcRecord, ctx: VerificationContext
) -> tuple[CalcRecord | None, str | None]:
    if record.calc_id in ctx.recomputed:
        return ctx.recomputed[record.calc_id]
    outcome: tuple[CalcRecord | None, str | None]
    if ctx.recomputer is None:
        outcome = (None, None)
    else:
        operands = {
            name: ctx.evidence[eid]
            for name, eid in record.input_evidence.items()
            if eid in ctx.evidence
        }
        try:
            outcome = (await ctx.recomputer.recompute(record, operands), None)
        except CalcError as exc:
            outcome = (None, exc.message)
    ctx.recomputed[record.calc_id] = outcome
    return outcome


async def _check_calcs(
    mapped: Mapped, ctx: VerificationContext
) -> tuple[list[Issue], dict[str, CalcRecord]]:
    issues: list[Issue] = []
    results: dict[str, CalcRecord] = {}
    sev = ctx.config.severity
    for record in mapped.calcs:
        rerun, refused = await _rerun(record, ctx)
        if refused is not None:
            issues.append(
                Issue(
                    code=IssueCode.RECOMPUTE_MISMATCH,
                    check=Check.NUMERIC,
                    severity=sev[IssueCode.RECOMPUTE_MISMATCH],
                    message=f"the calculation engine refuses calculation {record.calc_id}'s "
                    f"inputs: {refused}",
                )
            )
            continue
        if rerun is None:
            why = (
                "no calculation engine was available to rerun it"
                if ctx.recomputer is None
                else "its parameters are not stored on the record, so it cannot be reproduced"
            )
            issues.append(
                Issue(
                    code=IssueCode.RECOMPUTE_UNAVAILABLE,
                    check=Check.NUMERIC,
                    severity=sev[IssueCode.RECOMPUTE_UNAVAILABLE],
                    message=f"calculation {record.calc_id} was not rerun: {why}",
                )
            )
            results[record.calc_id] = record
            continue
        stored, fresh = record.result, rerun.result
        same_family = family_of(stored.unit) == family_of(fresh.unit)
        close = same_family and within_pct(
            canonical_of_quantity(fresh),
            canonical_of_quantity(stored),
            ctx.config.numeric.recompute_tolerance_pct,
        )
        if not close:
            issues.append(
                Issue(
                    code=IssueCode.RECOMPUTE_MISMATCH,
                    check=Check.NUMERIC,
                    severity=sev[IssueCode.RECOMPUTE_MISMATCH],
                    message=f"calculation {record.calc_id} stores {canonical_of_quantity(stored)} "
                    f"but the engine reproduces {canonical_of_quantity(fresh)} from the current "
                    "evidence",
                )
            )
            continue
        results[record.calc_id] = rerun
    return issues, results


def _text_figures(mapped: Mapped, floor: int) -> list[tuple[Evidence, Figure]]:
    """Figures written in the text of the cited records (a quoted MD&A sentence, a headline)."""
    return [
        (e, f)
        for e in mapped.evidence
        for f in extract_figures(e.text or "", bare_floor=floor)
        if e.quantity is None
    ]


def _targets(
    subject: Subject, mapped: Mapped, results: dict[str, CalcRecord], floor: int
) -> list[Target]:
    text_targets = [
        Target(f.canonical, f.family or "", e.period, e.evidence_id, None, e)
        for e, f in _text_figures(mapped, floor)
    ]
    calc_targets = [
        Target(
            canonical_of_quantity(rec.result),
            family_of(rec.result.unit),
            rec.period,
            rec.calc_id,
            rec.result,
        )
        for rec in results.values()
    ]
    evidence_targets = [
        Target(
            canonical_of_quantity(e.quantity),
            family_of(e.quantity.unit),
            e.period,
            e.evidence_id,
            e.quantity,
            e,
        )
        for e in mapped.evidence
        if e.quantity is not None
    ]
    if subject.claim.kind is ClaimKind.CALCULATION and calc_targets:
        return calc_targets
    found = [*calc_targets, *evidence_targets]
    return found or text_targets


def build_pool(
    mapped: Mapped, results: dict[str, CalcRecord], floor: int
) -> list[tuple[Decimal, str]]:
    """Return every (canonical value, family) the cited records and calculations state."""
    pool: list[tuple[Decimal, str]] = [
        (f.canonical, f.family or "") for _, f in _text_figures(mapped, floor)
    ]
    for e in mapped.all_evidence:
        if e.quantity is not None:
            pool.append((canonical_of_quantity(e.quantity), family_of(e.quantity.unit)))
    for rec in results.values():
        pool.append((canonical_of_quantity(rec.result), family_of(rec.result.unit)))
        pool.extend((canonical_of_quantity(q), family_of(q.unit)) for q in rec.inputs.values())
    return pool


def figure_in_pool(
    figure: Figure, pool: list[tuple[Decimal, str]], ctx: VerificationContext
) -> bool:
    """Return True when ``figure`` is one of the figures in ``pool`` (the cited sources')."""
    cfg = ctx.config.numeric
    for canonical, family in pool:
        relation = relate(
            figure.canonical, figure.halfwidth, figure.family, canonical, family or None, cfg
        )
        if relation is Relation.MATCH:
            return True
        if figure.family is None and digits_match(figure.canonical, canonical, cfg):
            return True
    return False


def _label_edit(subject: Subject, wrong: Period | None, right: Period) -> TextEdit | None:
    """Return the edit that relabels the claim's period in its text, when it is stated there."""
    if wrong is None:
        return None
    wrong_label = wrong.fiscal_label
    text = subject.claim.text
    if wrong_label in text:
        return TextEdit(old=wrong_label, new=right.fiscal_label)
    year = f"{wrong.fiscal_year}"
    for label in fiscal_labels(text):
        if label.lower().startswith("fiscal") and label.endswith(year):
            return TextEdit(old=label, new=label[: -len(year)] + f"{right.fiscal_year}")
    return None


def _primary_issue(
    subject: Subject, targets: list[Target], ctx: VerificationContext
) -> tuple[Issue | None, list[Target]]:
    """Compare the primary figure; return the finding (if any) and the targets that matched."""
    asserted, claim, cfg = subject.asserted, subject.claim, ctx.config.numeric
    sev = ctx.config.severity
    if asserted is None:  # pragma: no cover - the caller checks
        return None, []
    related = [
        (
            t,
            relate(
                asserted.canonical,
                asserted.halfwidth,
                asserted.family,
                t.canonical,
                t.family or None,
                cfg,
            ),
        )
        for t in targets
    ]
    matches = [t for t, r in related if r is Relation.MATCH]
    good = [t for t in matches if period_ok(claim.period, t.period)]
    if good:
        return None, good
    figure = asserted.figure

    def edit_for(target: Target, *, rescale: bool = False) -> tuple[TextEdit, ...]:
        if figure is None:
            return ()
        new = render_like(figure, target.canonical, rescale=rescale)
        return (TextEdit(old=figure.raw, new=new),)

    def numeric_for(target: Target) -> Quantity | None:
        return target.quantity if claim.numeric is not None else None

    if matches:
        stale = {t.period.fiscal_label: t for t in matches if t.period is not None}
        only = matches[0] if len(stale) == 1 else None
        fix = None
        if ctx.config.temporal.allow_relabel and only is not None and only.period is not None:
            edit = _label_edit(subject, claim.period, only.period)
            if edit is not None:
                fix = Fix(edits=(edit,), period=only.period)
        wanted = claim.period.fiscal_label if claim.period else "the claimed period"
        got = ", ".join(sorted(stale)) or "another period"
        return (
            Issue(
                code=IssueCode.PERIOD_MISMATCH,
                check=Check.TEMPORAL,
                severity=sev[IssueCode.PERIOD_MISMATCH],
                message=f"the figure is {got}'s, but the claim is about {wanted}",
                evidence_ids=tuple(t.source_id for t in matches),
                fix=fix,
            ),
            [],
        )
    if not targets:
        return (
            Issue(
                code=IssueCode.UNGROUNDED_NUMBER,
                check=Check.NUMERIC,
                severity=sev[IssueCode.UNGROUNDED_NUMBER],
                message="the cited sources carry no figure the claim could rest on",
            ),
            [],
        )
    ordered = {r for _, r in related}
    if Relation.SCALE_SLIP in ordered:
        slips = {t.canonical: t for t, r in related if r is Relation.SCALE_SLIP}
        fix = None
        if len(slips) == 1:
            target = next(iter(slips.values()))
            fix = Fix(edits=edit_for(target, rescale=True), numeric=numeric_for(target))
        return (
            Issue(
                code=IssueCode.SCALE_SLIP,
                check=Check.NUMERIC,
                severity=sev[IssueCode.SCALE_SLIP],
                message="the figure is a power of a thousand away from the evidence "
                "(a million for a billion?)",
                evidence_ids=tuple(t.source_id for t, r in related if r is Relation.SCALE_SLIP),
                fix=fix,
            ),
            [],
        )
    if Relation.SIGN in ordered:
        return (
            Issue(
                code=IssueCode.SIGN_MISMATCH,
                check=Check.NUMERIC,
                severity=sev[IssueCode.SIGN_MISMATCH],
                message="the figure has the evidence's magnitude with the opposite sign",
                evidence_ids=tuple(t.source_id for t, r in related if r is Relation.SIGN),
            ),
            [],
        )
    if targets and ordered == {Relation.UNIT}:
        return (
            Issue(
                code=IssueCode.UNIT_MISMATCH,
                check=Check.NUMERIC,
                severity=sev[IssueCode.UNIT_MISMATCH],
                message="the figure measures something other than the cited evidence "
                "(a percentage for an amount, or the reverse)",
                evidence_ids=tuple(t.source_id for t in targets),
            ),
            [],
        )
    comparable = [t for t, r in related if r is Relation.OFF and period_ok(claim.period, t.period)]
    values = {t.canonical: t for t in comparable}
    fix = None
    if len(values) == 1:
        target = next(iter(values.values()))
        fix = Fix(edits=edit_for(target), numeric=numeric_for(target))
    shown = ", ".join(sorted({str(t.canonical.normalize()) for t in targets})) or "none"
    return (
        Issue(
            code=IssueCode.NUMBER_MISMATCH,
            check=Check.NUMERIC,
            severity=sev[IssueCode.NUMBER_MISMATCH],
            message=f"the claimed figure {asserted.canonical.normalize()} is not within tolerance "
            f"of the cited evidence ({shown})",
            evidence_ids=tuple(t.source_id for t in targets),
            fix=fix,
        ),
        [],
    )


async def check_numeric(
    subject: Subject, mapped: Mapped, ctx: VerificationContext
) -> NumericResult:
    """Verify ``subject``'s figures against the sources it cites."""
    issues, results = await _check_calcs(mapped, ctx)
    supporting: list[Evidence] = []
    if subject.asserted is not None and mapped.grounded:
        targets = _targets(subject, mapped, results, ctx.config.numeric.bare_number_floor)
        finding, matched = _primary_issue(subject, targets, ctx)
        if finding is not None:
            issues.append(finding)
        supporting = [t.evidence for t in matched if t.evidence is not None]
    pool = build_pool(mapped, results, ctx.config.numeric.bare_number_floor)
    for figure in subject.extras:
        if not figure_in_pool(figure, pool, ctx):
            issues.append(
                Issue(
                    code=IssueCode.UNGROUNDED_NUMBER,
                    check=Check.NUMERIC,
                    severity=ctx.config.severity[IssueCode.UNGROUNDED_NUMBER],
                    message=f"the figure {figure.raw.strip()!r} appears in no cited evidence or "
                    "calculation",
                )
            )
    return NumericResult(tuple(issues), tuple(supporting), results)
