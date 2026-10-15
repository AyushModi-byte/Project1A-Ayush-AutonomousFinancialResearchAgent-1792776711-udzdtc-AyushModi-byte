"""Research-principle rules (P31; ARCH-004 [OPT], PRD §43, Blueprint §10 stage 8).

The rules a careful analyst applies, expressed as patterns in ``config/verification.yaml`` rather
than code: "strong growth" is a comparison, so a claim that says it must rest on evidence that
includes an industry or peer median. A claim that matches a rule without the evidence the rule
requires is removed (PRD §55: removal, not softening). The rules can be switched off in the
configuration; none is on by accident.
"""

from __future__ import annotations

from verification.claims import Subject
from verification.context import VerificationContext
from verification.mapping import Mapped
from verification.models import Check, Issue, IssueCode

__all__ = ["check_principles"]


def _finding(ctx: VerificationContext, message: str) -> Issue:
    return Issue(
        code=IssueCode.PRINCIPLE,
        check=Check.CONTRADICTION,
        severity=ctx.config.severity[IssueCode.PRINCIPLE],
        message=message,
    )


def check_principles(subject: Subject, mapped: Mapped, ctx: VerificationContext) -> list[Issue]:
    """Apply the research-principle rules (ARCH-004 [OPT]) to ``subject``."""
    if not ctx.config.principles.enabled:
        return []
    issues: list[Issue] = []
    metrics = [(e.metric or "").lower() for e in mapped.all_evidence]
    for rule in ctx.config.principles.rules:
        if not rule.regex.search(subject.claim.text):
            continue
        prefixes = tuple(p.lower() for p in rule.requires_metric_prefixes)
        if not any(m.startswith(prefixes) for m in metrics):
            issues.append(_finding(ctx, f"{rule.id}: {rule.message}"))
    return issues
