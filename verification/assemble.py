"""Final assembly (P31; Blueprint §10 stage 11): verdicts, survivors, draft and appendix.

Once no claim has a repair left to try (or the bound is reached) the pass is final. This module
turns the decisions into the product the graph publishes: one
:class:`~ara.models.report.VerifResult` per claim, the claims that survived with their final
confidence, the corrected report document, and the
:class:`~verification.models.VerificationAppendix` the report's verification section renders.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from ara.models.enums import Verdict
from ara.models.report import Claim, ReportDoc, VerifChecks, VerifResult
from ara.models.report_blocks import TableBlock
from verification.assessment import Assessment, Decision
from verification.citations import check_bibliography
from verification.claims import Rejected, Subject
from verification.confidence import claim_confidence
from verification.context import VerificationContext
from verification.correct import DocEdits, apply_to_document
from verification.figures import extract_figures
from verification.mapping import Mapped
from verification.models import (
    Check,
    ClaimFix,
    ClaimOutcome,
    Issue,
    PendingFix,
    Severity,
    VerificationAppendix,
)
from verification.numeric import build_pool, figure_in_pool

__all__ = ["PassOutcome", "assemble", "check_tables"]

_NOTE_LIMIT = 900


@dataclass(frozen=True, slots=True)
class PassOutcome:
    """The result of one verification pass."""

    final: bool
    pending: dict[str, PendingFix] = field(default_factory=dict)
    results: tuple[VerifResult, ...] = ()
    claims: tuple[Claim, ...] = ()
    appendix: VerificationAppendix | None = None
    document: ReportDoc | None = None


def _note(issues: Sequence[Issue]) -> str:
    text = "; ".join(dict.fromkeys(i.message for i in issues))
    return text[: _NOTE_LIMIT - 1] + "…" if len(text) > _NOTE_LIMIT else text


def _checks(subject: Subject, mapped: Mapped, issues: Sequence[Issue]) -> VerifChecks:
    claim = subject.claim
    applies = {
        Check.NUMERIC: bool(subject.figures or subject.asserted or mapped.calcs),
        Check.CITATION: mapped.grounded,
        Check.TEMPORAL: bool(claim.period or subject.figures),
        Check.ENTITY: claim.entity_id is not None,
        Check.CONTRADICTION: bool(claim.entity_id and claim.metric and claim.period),
    }
    failed = {i.check for i in issues}
    values = {c.value: (None if not on else c not in failed) for c, on in applies.items()}
    return VerifChecks(**values)


def check_tables(doc: ReportDoc | None, ctx: VerificationContext) -> tuple[set[str], list[str]]:
    """Return the titles of tables with an unsupported figure, and a note for each."""
    removed: set[str] = set()
    notes: list[str] = []
    if doc is None:
        return removed, notes
    floor = ctx.config.numeric.bare_number_floor
    for node in doc.sections:
        for block in node.blocks:
            if not isinstance(block, TableBlock):
                continue
            mapped = Mapped(
                ctx.evidence_for(block.evidence_ids),
                tuple(ctx.calcs[c] for c in block.calc_ids if c in ctx.calcs),
                (),
                (),
            )
            pool = build_pool(mapped, {c.calc_id: c for c in mapped.calcs}, floor)
            for row in block.rows:
                for cell in row:
                    for figure in extract_figures(cell, bare_floor=floor):
                        if not figure_in_pool(figure, pool, ctx):
                            removed.add(block.title)
                            notes.append(
                                f"table {block.title!r} removed: the figure "
                                f"{figure.raw.strip()!r} "
                                "appears in none of the evidence or calculations it cites"
                            )
    return removed, list(dict.fromkeys(notes))


def assemble(
    decisions: Sequence[Decision],
    refused: Sequence[Rejected],
    doc: ReportDoc | None,
    ctx: VerificationContext,
    applied: Mapping[str, ClaimFix],
    corrections_done: int,
    max_corrections: int,
) -> PassOutcome:
    """Build the final product of a verification pass.

    Args:
        decisions: One per claim; none may be ``fix`` (those make a pass non-final).
        refused: Sentences that could not be claims, or whose repair could not be applied.
        doc: The draft, if there is one.
        ctx: The run's records.
        applied: Repairs applied in earlier rounds, by claim id.
        corrections_done: Correction rounds run so far.
        max_corrections: The bound on rounds.
    """
    results: list[VerifResult] = []
    outcomes: list[ClaimOutcome] = []
    survivors: list[Claim] = []
    edits = DocEdits()
    attempt = min(corrections_done + 1, 3)
    failures: dict[str, int] = {}
    counts = {"verified": 0, "corrected": 0, "downgraded": 0, "unverifiable": 0, "removed": 0}
    for decision in decisions:
        assessment, verdict = decision.assessment, decision.verdict
        subject, claim = assessment.subject, assessment.subject.claim
        for check in {i.check.value for i in assessment.issues}:
            failures[check] = failures.get(check, 0) + 1
        confidence = claim_confidence(subject, assessment.mapped, assessment.issues, ctx)
        earlier = applied.get(claim.claim_id)
        note = _note(
            [i for i in assessment.issues if i.severity is not Severity.FIX or verdict == "remove"]
        )
        if verdict == "remove":
            reason = note or "an unresolved failure remained after the correction bound"
            if not assessment.has(Severity.BLOCK) and assessment.has(Severity.FIX):
                reason = f"not correctable from the evidence: {reason}"
            result = VerifResult(
                claim_id=claim.claim_id,
                verdict=Verdict.REMOVED,
                checks=_checks(subject, assessment.mapped, assessment.issues),
                confidence=0.0,
                note=reason[:_NOTE_LIMIT],
                attempt=attempt,
            )
            counts["removed"] += 1
            edits.removed_ids.add(claim.claim_id)
            edits.removed_texts.add(claim.text)
            if subject.location:
                edits.removed_locations.add(subject.location)
            outcomes.append(_outcome(claim, result, assessment, earlier, None))
            results.append(result)
            continue
        final = claim.model_copy(update={"confidence": confidence})
        survivors.append(final)
        if earlier is not None:
            counts["corrected"] += 1
            result = VerifResult(
                claim_id=claim.claim_id,
                verdict=Verdict.CORRECTED,
                checks=_checks(subject, assessment.mapped, assessment.issues),
                confidence=confidence,
                note="corrected from the evidence "
                f"({', '.join(c.value for c in earlier.codes)})" + (f"; {note}" if note else ""),
                corrected_text=claim.text,
                attempt=attempt,
            )
            edits.texts[claim.claim_id] = (earlier.original_text, claim.text)
            if subject.location:
                edits.texts_by_location[subject.location] = (earlier.original_text, claim.text)
        else:
            verdict_enum = Verdict(verdict)
            counts[verdict] += 1
            result = VerifResult(
                claim_id=claim.claim_id,
                verdict=verdict_enum,
                checks=_checks(subject, assessment.mapped, assessment.issues),
                confidence=confidence,
                note=note or None,
                attempt=attempt,
            )
        outcomes.append(_outcome(claim, result, assessment, earlier, claim.text))
        results.append(result)
    for rejected in refused:
        result = VerifResult(
            claim_id=rejected.claim_id,
            verdict=Verdict.REMOVED,
            confidence=0.0,
            note=rejected.reason[:_NOTE_LIMIT],
            attempt=attempt,
        )
        counts["removed"] += 1
        edits.removed_ids.add(rejected.claim_id)
        edits.removed_texts.add(rejected.text)
        edits.removed_locations.add(rejected.location)
        results.append(result)
        outcomes.append(
            ClaimOutcome(
                claim_id=rejected.claim_id,
                kind=rejected.kind,
                verdict=Verdict.REMOVED,
                note=rejected.reason[:_NOTE_LIMIT],
                original_text=rejected.text,
                confidence=0.0,
            )
        )
    report_issues: list[str] = []
    corrected_doc: ReportDoc | None = None
    if doc is not None:
        edits.removed_tables, table_notes = check_tables(doc, ctx)
        kept, bib_notes = check_bibliography(doc.citations, ctx)
        edits.bibliography = tuple(kept)
        report_issues = [*table_notes, *bib_notes]
        corrected_doc = apply_to_document(doc, edits)
    total = len(results)
    appendix = VerificationAppendix(
        attempts=corrections_done + 1,
        max_corrections=max_corrections,
        total=total,
        verified=counts["verified"],
        corrected=counts["corrected"],
        downgraded=counts["downgraded"],
        unverifiable=counts["unverifiable"],
        removed=counts["removed"],
        failures_by_check=failures,
        outcomes=tuple(outcomes),
        report_issues=tuple(report_issues),
        notes=_disclosures(ctx),
        entailment="used" if any(d.assessment.consulted for d in decisions) else "unavailable",
    )
    return PassOutcome(True, {}, tuple(results), tuple(survivors), appendix, corrected_doc)


def _outcome(
    claim: Claim,
    result: VerifResult,
    assessment: Assessment,
    earlier: ClaimFix | None,
    final_text: str | None,
) -> ClaimOutcome:
    return ClaimOutcome(
        claim_id=claim.claim_id,
        kind=claim.kind,
        verdict=result.verdict,
        codes=tuple(
            dict.fromkeys(
                (*(earlier.codes if earlier else ()), *(i.code for i in assessment.issues))
            )
        ),
        note=result.note,
        original_text=earlier.original_text if earlier else claim.text,
        final_text=final_text,
        confidence=result.confidence,
    )


def _disclosures(ctx: VerificationContext) -> tuple[str, ...]:
    notes: list[str] = []
    if ctx.recomputer is None:
        notes.append("no calculation engine was wired; calculations were not rerun")
    if ctx.entailer is None:
        notes.append(
            "no entailment model was available; qualitative wording was checked only for "
            "its sources, not for what they say"
        )
    return tuple(notes)
