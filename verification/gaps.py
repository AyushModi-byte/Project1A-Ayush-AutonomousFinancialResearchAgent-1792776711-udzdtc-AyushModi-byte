"""No claim for a disclosed gap (P36; PRD §54, §55).

A section the run could not complete is a *gap*: the report says so and writes nothing in it. The
drafter is told this (``config/degradation.yaml``, ``drafter_rule``), and this check enforces it
whatever the draft does: a claim assigned to a gap section is removed - not softened, not
corrected - because there is no evidence for it to be corrected against. The one thing a gap
section may carry is an UNCERTAINTY statement saying that it could not be completed, with no
figure.
"""

from __future__ import annotations

from ara.models.enums import ClaimKind
from ara.models.report import Claim
from verification.context import VerificationContext
from verification.models import Check, Issue, IssueCode, Severity

__all__ = ["check_gap_section"]


def check_gap_section(claim: Claim, ctx: VerificationContext) -> list[Issue]:
    """Return a blocking finding when ``claim`` is written for a disclosed gap section."""
    if claim.section.value not in ctx.gap_sections:
        return []
    if claim.kind is ClaimKind.UNCERTAINTY:  # the model refuses an UNCERTAINTY claim with a figure
        return []
    code = IssueCode.GAP_SECTION
    return [
        Issue(
            code=code,
            check=Check.GAP,
            severity=ctx.config.severity.get(code, Severity.BLOCK),
            message=(
                f"the {claim.section.value} section is a disclosed gap (no data could be "
                "gathered for it); only an UNCERTAINTY statement may appear in it"
            ),
        )
    ]
