"""Qualitative support (P31; PRD §43): does the cited text say what the claim says?

This is the only place a model's judgement enters a verdict, so it is boxed in three ways:

* it is consulted **last**, and only for a claim with no figures whose deterministic checks all
  passed - a numeric mismatch, an invented citation or a wrong entity is never put to a model, and
  nothing a model says can lift one (ADR-008);
* it must quote the words it relied on, and the quote must appear **verbatim** in the passage shown
  to it; a verdict whose quote is not found is discarded as neutral;
* without a model, or when the model is unavailable, the claim is not silently trusted: it is marked
  as not machine-checked and its confidence is capped.

Only a *contradiction* with a verified quote removes a claim. A passage that does not address the
claim downgrades it; one that states it leaves it alone.
"""

from __future__ import annotations

from ara.errors import LLMError
from ara.models.enums import ClaimKind
from verification.claims import Subject
from verification.classify import ClaimClass
from verification.context import VerificationContext
from verification.mapping import Mapped
from verification.models import Check, Issue, IssueCode
from verification.ports import Stance, find_quote

__all__ = ["MAX_PASSAGES", "check_support"]

MAX_PASSAGES = 6
MAX_PASSAGE_CHARS = 3000


def _issue(
    ctx: VerificationContext, code: IssueCode, message: str, ids: tuple[str, ...] = ()
) -> Issue:
    return Issue(
        code=code,
        check=Check.SUPPORT,
        severity=ctx.config.severity[code],
        message=message,
        evidence_ids=ids,
    )


async def check_support(
    subject: Subject, mapped: Mapped, ctx: VerificationContext
) -> tuple[list[Issue], bool]:
    """Return the findings and whether a model was consulted.

    Args:
        subject: A claim whose deterministic checks passed.
        mapped: Its resolved sources.
        ctx: The run's records and services.
    """
    claim = subject.claim
    if claim.kind in {ClaimKind.UNCERTAINTY, ClaimKind.INTERPRETATION} or subject.figures:
        return [], False
    if subject.klass is ClaimClass.NUMERIC or not mapped.evidence:
        return [], False
    passages = [
        (e.evidence_id, text) for e in mapped.evidence if (text := e.text or e.source.snippet)
    ][:MAX_PASSAGES]
    if not passages:
        return [
            _issue(
                ctx,
                IssueCode.NOT_CHECKED,
                "the cited records are numeric; the wording of the claim was not machine-checked",
            )
        ], False
    if ctx.entailer is None:
        return [
            _issue(
                ctx,
                IssueCode.NOT_CHECKED,
                "no entailment model was available; the claim's wording was not machine-checked",
            )
        ], False
    supported = False
    for evidence_id, text in passages:
        try:
            stance: Stance = await ctx.entailer.judge(claim.text, text[:MAX_PASSAGE_CHARS])
        except LLMError as exc:
            return [
                _issue(
                    ctx,
                    IssueCode.NOT_CHECKED,
                    f"the entailment model was unavailable: {exc.message}",
                )
            ], True
        if stance.stance == "neutral" or not stance.quote or find_quote(text, stance.quote) is None:
            continue
        if stance.stance == "contradicts":
            return [
                _issue(
                    ctx,
                    IssueCode.ENTAIL_CONTRADICTS,
                    f"{evidence_id} contradicts the claim: {stance.quote!r}",
                    (evidence_id,),
                )
            ], True
        supported = True
    if supported:
        return [], True
    return [
        _issue(ctx, IssueCode.ENTAIL_UNSUPPORTED, "no cited passage states what the claim says")
    ], True
