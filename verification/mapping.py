"""Source mapping (P31; Blueprint §10 stage 3): resolve a claim's ids against this run.

A claim names evidence and calculations. An id that is not in the run's stores is an **invented
citation**: the drafter cannot have read a record that does not exist. The mapping keeps what
resolves, reports what does not (a correctable finding: drop the id), and reports a claim left with
nothing to stand on as unmapped (a removal). A calculation whose own input evidence is missing from
the run is no better than a missing calculation, so it is dropped the same way.

Unmapped is suspect, not neutral: only an UNCERTAINTY statement (which asserts nothing) may have
no source, and an INTERPRETATION must name the premises it rests on.
"""

from __future__ import annotations

from dataclasses import dataclass

from ara.models.enums import ClaimKind
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from verification.claims import Subject
from verification.context import VerificationContext
from verification.models import Check, Fix, Issue, IssueCode

__all__ = ["Mapped", "map_sources"]


@dataclass(frozen=True, slots=True)
class Mapped:
    """A claim's sources as they resolve in this run."""

    evidence: tuple[Evidence, ...]
    calcs: tuple[CalcRecord, ...]
    calc_inputs: tuple[Evidence, ...]
    """The evidence behind the resolved calculations (present in the run)."""
    issues: tuple[Issue, ...]

    @property
    def grounded(self) -> bool:
        """Return True when at least one cited source resolved."""
        return bool(self.evidence or self.calcs)

    @property
    def all_evidence(self) -> tuple[Evidence, ...]:
        """Return the cited evidence and the evidence behind the calculations, without repeats."""
        seen: dict[str, Evidence] = {e.evidence_id: e for e in (*self.evidence, *self.calc_inputs)}
        return tuple(seen.values())


def map_sources(subject: Subject, ctx: VerificationContext) -> Mapped:
    """Resolve ``subject``'s evidence and calculation ids; list what could not be resolved."""
    claim, sev = subject.claim, ctx.config.severity
    issues: list[Issue] = []
    evidence = ctx.evidence_for(claim.evidence_ids)
    absent = tuple(i for i in claim.evidence_ids if i not in ctx.evidence)
    if absent:
        issues.append(
            Issue(
                code=IssueCode.EVIDENCE_MISSING,
                check=Check.CITATION,
                severity=sev[IssueCode.EVIDENCE_MISSING],
                message=f"cited evidence {', '.join(absent)} is not in this run's evidence store "
                "(an invented citation)",
                evidence_ids=absent,
                fix=Fix(drop_evidence=absent),
            )
        )
    calcs: list[CalcRecord] = []
    inputs: list[Evidence] = []
    for calc_id in claim.calc_ids:
        record = ctx.calcs.get(calc_id)
        if record is None:
            issues.append(
                Issue(
                    code=IssueCode.CALC_MISSING,
                    check=Check.CITATION,
                    severity=sev[IssueCode.CALC_MISSING],
                    message=f"cited calculation {calc_id} was not run in this report",
                    fix=Fix(drop_calcs=(calc_id,)),
                )
            )
            continue
        gone = tuple(i for i in record.input_evidence_ids if i not in ctx.evidence)
        if gone:
            issues.append(
                Issue(
                    code=IssueCode.EVIDENCE_MISSING,
                    check=Check.CITATION,
                    severity=sev[IssueCode.EVIDENCE_MISSING],
                    message=f"calculation {calc_id} rests on {', '.join(gone)}, which is not in "
                    "this run's evidence store",
                    evidence_ids=gone,
                    fix=Fix(drop_calcs=(calc_id,)),
                )
            )
            continue
        calcs.append(record)
        inputs.extend(ctx.evidence_for(record.input_evidence_ids))
    mapped = Mapped(evidence, tuple(calcs), tuple(inputs), ())
    if not mapped.grounded and claim.kind is not ClaimKind.UNCERTAINTY:
        code = (
            IssueCode.INTERPRETATION_NO_PREMISE
            if claim.kind is ClaimKind.INTERPRETATION
            else IssueCode.UNMAPPED
        )
        what = (
            "names no premise that exists in this run"
            if (code is IssueCode.INTERPRETATION_NO_PREMISE)
            else "maps to no evidence or calculation in this run"
        )
        issues.append(
            Issue(
                code=code,
                check=Check.CITATION,
                severity=sev[code],
                message=f"claim {claim.claim_id} {what}",
            )
        )
    return Mapped(evidence, tuple(calcs), tuple(inputs), tuple(issues))
