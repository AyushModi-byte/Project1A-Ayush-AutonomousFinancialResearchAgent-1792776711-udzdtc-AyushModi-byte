"""Entity verification (P31; PRD §55, Blueprint §10 stage 7): the right company, and only that one.

Cross-company contamination is the failure where Apple's number is reported as Microsoft's. Three
checks catch it without a model:

* the claim's entity must be one the run knows (the evidence it gathered, or a registrant in the SEC
  ticker table) - an invented ticker is removed;
* every record the claim cites must be about that entity; records about another company are dropped
  when the others still support the claim, and the claim is removed when none do;
* a sentence that attributes a figure to a company the claim is not about - it names another entity
  and not its own - is contaminated.
"""

from __future__ import annotations

from verification.claims import Subject
from verification.context import VerificationContext
from verification.mapping import Mapped
from verification.models import Check, Fix, Issue, IssueCode

__all__ = ["check_entity"]


def check_entity(subject: Subject, mapped: Mapped, ctx: VerificationContext) -> list[Issue]:
    """Check that ``subject`` is about the entity it says and cites only that entity's records."""
    claim, sev = subject.claim, ctx.config.severity
    if claim.entity_id is None:
        return []
    issues: list[Issue] = []
    entity = claim.entity_id.upper()
    if not ctx.directory.is_known(claim.entity_id):
        issues.append(
            Issue(
                code=IssueCode.ENTITY_UNKNOWN,
                check=Check.ENTITY,
                severity=sev[IssueCode.ENTITY_UNKNOWN],
                message=f"{claim.entity_id} is not an entity this run gathered evidence for, and "
                "is not in the SEC company table",
            )
        )
        return issues
    foreign = [e for e in mapped.all_evidence if e.entity_id and e.entity_id.upper() != entity]
    if foreign:
        own = [e for e in mapped.evidence if not (e.entity_id and e.entity_id.upper() != entity)]
        ids = tuple(e.evidence_id for e in foreign)
        direct = tuple(e.evidence_id for e in foreign if e in mapped.evidence)
        issues.append(
            Issue(
                code=IssueCode.ENTITY_MISMATCH,
                check=Check.ENTITY,
                severity=sev[IssueCode.ENTITY_MISMATCH],
                message=f"the claim is about {claim.entity_id} but cites records about "
                f"{', '.join(sorted({e.entity_id or '?' for e in foreign}))} ({', '.join(ids)})",
                evidence_ids=ids,
                fix=Fix(drop_evidence=direct) if own and direct else None,
            )
        )
    named = ctx.directory.mentioned(claim.text)
    if named and entity not in {n.upper() for n in named} and subject.figures:
        issues.append(
            Issue(
                code=IssueCode.ENTITY_CONTAMINATION,
                check=Check.ENTITY,
                severity=sev[IssueCode.ENTITY_CONTAMINATION],
                message=f"the sentence attributes a figure to {', '.join(sorted(named))}, but the "
                f"claim is about {claim.entity_id}",
            )
        )
    return issues
