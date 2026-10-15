"""Temporal verification (P31; Blueprint §10 stage 6): periods must be the ones the sources carry.

The numeric stage already names a figure that belongs to another period
(:attr:`~verification.models.IssueCode.PERIOD_MISMATCH`). This stage covers what remains:

* a sentence that names a fiscal period none of its sources, calculations or its own claim carries
  mixes periods (``PERIOD_MIXING``) - "FY2024 revenue rose from FY2021 levels" when only FY2023 and
  FY2024 were gathered;
* a figure with no period anywhere in the sentence or the claim is a figure the reader cannot place
  (``PERIOD_UNSTATED``), disclosed rather than assumed;
* a qualitative claim whose stated period no cited record carries (``PERIOD_MISMATCH``).

Fiscal labels are compared as the canonical ``FY<year>[Q<n>|H<n>]`` form; a calendar-year phrase
("in 2023") is not a period label and is left alone.
"""

from __future__ import annotations

import re
from typing import Final

from verification.claims import Subject
from verification.classify import fiscal_labels
from verification.context import VerificationContext
from verification.mapping import Mapped
from verification.models import Check, Issue, IssueCode

__all__ = ["check_temporal"]

_YEAR: Final = re.compile(r"\d{4}")


def _canonical(label: str) -> str:
    """Return ``label`` as ``FY<year>[part]``; ``fiscal 2023`` is ``FY2023``."""
    if label.upper().startswith("FY"):
        return label.upper()
    return f"FY{_YEAR.search(label).group(0)}"  # type: ignore[union-attr]


def check_temporal(subject: Subject, mapped: Mapped, ctx: VerificationContext) -> list[Issue]:
    """Check the periods the claim names against the periods its sources carry."""
    claim, sev = subject.claim, ctx.config.severity
    issues: list[Issue] = []
    allowed: set[str] = set()
    if claim.period is not None:
        allowed.add(claim.period.fiscal_label)
    allowed.update(e.period.fiscal_label for e in mapped.all_evidence if e.period is not None)
    allowed.update(c.period.fiscal_label for c in mapped.calcs if c.period is not None)
    written = {_canonical(label) for label in fiscal_labels(claim.text)}
    # A year-only mention ("FY2024") is satisfied by any period of that year.
    years = {label[:6] for label in allowed}
    stray = sorted(w for w in written if w not in allowed and not (len(w) == 6 and w in years))
    if allowed and stray:
        issues.append(
            Issue(
                code=IssueCode.PERIOD_MIXING,
                check=Check.TEMPORAL,
                severity=sev[IssueCode.PERIOD_MIXING],
                message=f"the sentence names {', '.join(stray)}, which neither the claim nor any "
                f"cited source covers (they cover {', '.join(sorted(allowed))})",
            )
        )
    unplaced = subject.asserted is not None and claim.period is None and not written
    if unplaced and any(e.period is not None for e in mapped.all_evidence):
        issues.append(
            Issue(
                code=IssueCode.PERIOD_UNSTATED,
                check=Check.TEMPORAL,
                severity=sev[IssueCode.PERIOD_UNSTATED],
                message="the figure is stated without the period it describes",
            )
        )
    if (
        subject.asserted is None
        and claim.period is not None
        and mapped.evidence
        and all(e.period is not None for e in mapped.evidence)
        and not any(claim.period.comparable_to(e.period) for e in mapped.evidence if e.period)
    ):
        covered = ", ".join(sorted({e.period.fiscal_label for e in mapped.evidence if e.period}))
        issues.append(
            Issue(
                code=IssueCode.PERIOD_MISMATCH,
                check=Check.TEMPORAL,
                severity=sev[IssueCode.PERIOD_MISMATCH],
                message=f"the claim is about {claim.period.fiscal_label}; the cited records "
                f"cover {covered}",
            )
        )
    return issues
