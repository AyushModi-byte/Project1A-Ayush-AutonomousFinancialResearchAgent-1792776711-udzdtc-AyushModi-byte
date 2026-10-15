"""Confidence assignment (P31; Blueprint §10 stage 9, §8 step 5).

A claim is never more confident than the weakest thing it rests on. The starting point is the
confidence the synthesis stage computed for each evidence and calculation id (tier, extraction,
corroboration, penalties - P29); evidence the synthesis stage never scored is capped rather than
trusted. Findings then lower it: each DOWNGRADE finding multiplies by a factor, a figure on one
origin is capped by what kind of origin it is, and a qualitative claim no one could check is capped
low. Nothing here raises a confidence above what the sources justify.
"""

from __future__ import annotations

from collections.abc import Sequence

from verification.claims import Subject
from verification.context import VerificationContext
from verification.mapping import Mapped
from verification.models import Issue, IssueCode, Severity
from verification.sources import independent_origins

__all__ = ["claim_confidence"]


def _source_confidence(mapped: Mapped, ctx: VerificationContext) -> list[float]:
    cap = ctx.config.confidence.unscored_cap
    scores: list[float] = []
    for item in mapped.evidence:
        known = ctx.confidence.get(item.evidence_id)
        scores.append(known if known is not None else min(item.extraction_confidence, cap))
    for record in mapped.calcs:
        known = ctx.confidence.get(record.calc_id)
        if known is not None:
            scores.append(known)
        else:
            inputs = [
                ctx.confidence.get(i, min(ctx.evidence[i].extraction_confidence, cap))
                for i in record.input_evidence_ids
                if i in ctx.evidence
            ]
            scores.append(min(inputs, default=cap))
    return scores


def claim_confidence(
    subject: Subject, mapped: Mapped, issues: Sequence[Issue], ctx: VerificationContext
) -> float:
    """Return the claim's confidence after the checks, in 0-1."""
    cfg = ctx.config
    value = min([subject.claim.confidence, *_source_confidence(mapped, ctx)])
    for issue in issues:
        if issue.severity is not Severity.DOWNGRADE:
            continue
        value *= cfg.confidence.downgrade_factor
        if issue.code is IssueCode.SINGLE_SOURCE:
            _, primary = independent_origins(mapped.all_evidence, ctx)
            value = min(
                value, cfg.single_source.cap_primary if primary else cfg.single_source.cap_other
            )
        elif issue.code is IssueCode.NOT_CHECKED:
            value = min(value, cfg.confidence.uncheckable_cap)
    codes = {i.code for i in issues}
    if IssueCode.ENTAIL_UNSUPPORTED in codes:
        value = min(value, cfg.confidence.qualitative_cap)
    return round(max(value, cfg.confidence.floor), 4)
