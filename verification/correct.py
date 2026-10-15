"""Correction and removal (P31; Blueprint §10 stage 10): repair from the evidence, or remove.

**Correct** only when the evidence leaves no choice: exactly one cited figure the claim could mean,
and the token to replace actually written in the sentence. The repair is a small, explicit edit
(a number, a period label, a dropped invented id); it is never a rewrite of the claim. A
repaired claim goes back through every check.

**Remove** everything else. PRD §55: the report does not soften a claim it cannot support, it drops
it - and says so in the appendix.

:func:`apply_to_document` carries the outcome into the report tree: removed statements and tables
disappear, corrected sentences change in place, a section left empty is marked as a disclosed gap
rather than left looking complete, and bibliography entries that match no retrieved record go.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from pydantic import ValidationError

from ara.models.enums import CoverageState
from ara.models.primitives import Period, Quantity
from ara.models.report import Citation, Claim, ReportDoc, ReportSectionNode
from ara.models.report_blocks import Block, CalloutBlock, ParagraphBlock, Statement, TableBlock
from verification.claims import Location
from verification.models import ClaimFix, Fix, Issue, PendingFix, Severity, TextEdit

__all__ = ["DocEdits", "apply_fixes", "apply_to_document", "fold_fixes", "merge_fixes"]


def merge_fixes(issues: Iterable[Issue]) -> Fix | None:
    """Combine the repairs of every FIX-severity finding; ``None`` if any of them has none."""
    edits: list[TextEdit] = []
    evidence: list[str] = []
    calcs: list[str] = []
    numeric: Quantity | None = None
    period: Period | None = None
    for issue in issues:
        if issue.severity is not Severity.FIX:
            continue
        if issue.fix is None:
            return None
        edits.extend(e for e in issue.fix.edits if e not in edits)
        evidence.extend(i for i in issue.fix.drop_evidence if i not in evidence)
        calcs.extend(i for i in issue.fix.drop_calcs if i not in calcs)
        numeric = issue.fix.numeric or numeric
        period = issue.fix.period or period
    return Fix(
        edits=tuple(edits),
        drop_evidence=tuple(evidence),
        drop_calcs=tuple(calcs),
        numeric=numeric,
        period=period,
    )


def fold_fixes(
    applied: Mapping[str, ClaimFix], pending: Mapping[str, PendingFix], attempt: int
) -> dict[str, ClaimFix]:
    """Return the repairs after adding this round's, keeping each claim's first original text.

    Args:
        applied: Repairs from earlier rounds, by claim id.
        pending: This round's proposed repairs.
        attempt: The round number (1 for the first correction).
    """
    folded: dict[str, ClaimFix] = {}
    for claim_id, proposal in pending.items():
        before = applied.get(claim_id)
        folded[claim_id] = ClaimFix(
            claim_id=claim_id,
            original_text=before.original_text if before else proposal.text,
            fixes=(*(before.fixes if before else ()), proposal.fix),
            codes=tuple(dict.fromkeys((*(before.codes if before else ()), *proposal.codes))),
            attempts=min(attempt, 3),
        )
    return folded


def apply_fixes(claim: Claim, fixes: Sequence[Fix]) -> Claim | None:
    """Return ``claim`` with each repair applied in order; ``None`` if it cannot be repaired.

    A repair fails when its text is not in the sentence, or when the repaired claim would no longer
    be valid (a FACT left with no evidence, a number left with no source).
    """
    data = claim.model_dump()
    for fix in fixes:
        text = data["text"]
        for edit in fix.edits:
            if edit.old not in text:
                return None
            text = text.replace(edit.old, edit.new, 1)
        data["text"] = text
        data["evidence_ids"] = tuple(i for i in data["evidence_ids"] if i not in fix.drop_evidence)
        data["calc_ids"] = tuple(i for i in data["calc_ids"] if i not in fix.drop_calcs)
        if fix.numeric is not None:
            data["numeric"] = fix.numeric
        if fix.period is not None:
            data["period"] = fix.period
    try:
        return Claim.model_validate(data)
    except ValidationError:
        return None


@dataclass(slots=True)
class DocEdits:
    """What the report document must change."""

    removed_ids: set[str] = field(default_factory=set)
    removed_texts: set[str] = field(default_factory=set)
    """Sentences to cut out of a section that holds its text as markdown rather than blocks."""
    removed_locations: set[Location] = field(default_factory=set)
    texts: dict[str, tuple[str, str]] = field(default_factory=dict)
    """Claim id to (original text, corrected text)."""
    texts_by_location: dict[Location, tuple[str, str]] = field(default_factory=dict)
    removed_tables: set[str] = field(default_factory=set)
    bibliography: tuple[Citation, ...] | None = None

    def changes_anything(self, doc: ReportDoc) -> bool:
        """Return True when applying these edits would alter ``doc``."""
        return bool(
            self.removed_ids
            or self.removed_locations
            or self.removed_texts
            or self.texts
            or self.texts_by_location
            or self.removed_tables
            or (self.bibliography is not None and self.bibliography != doc.citations)
        )


def _statements(
    statements: Sequence[Statement], si: int, bi: int, edits: DocEdits
) -> tuple[Statement, ...]:
    kept: list[Statement] = []
    for ti, statement in enumerate(statements):
        location = (si, bi, ti)
        if statement.claim_id in edits.removed_ids or location in edits.removed_locations:
            continue
        change = edits.texts.get(statement.claim_id or "") or edits.texts_by_location.get(location)
        kept.append(
            statement if change is None else statement.model_copy(update={"text": change[1]})
        )
    return tuple(kept)


def _blocks(node: ReportSectionNode, si: int, edits: DocEdits) -> tuple[Block, ...]:
    kept: list[Block] = []
    for bi, block in enumerate(node.blocks):
        if isinstance(block, ParagraphBlock | CalloutBlock):
            statements = _statements(block.statements, si, bi, edits)
            if statements:
                kept.append(block.model_copy(update={"statements": statements}))
        elif isinstance(block, TableBlock) and block.title in edits.removed_tables:
            continue
        else:
            kept.append(block)
    return tuple(kept)


def _body(body: str, edits: DocEdits) -> str:
    for original, corrected in [*edits.texts.values(), *edits.texts_by_location.values()]:
        body = body.replace(original, corrected)
    for original in edits.removed_texts:
        body = body.replace(original, "")
    return body


def apply_to_document(doc: ReportDoc, edits: DocEdits) -> ReportDoc:
    """Return the corrected document: version bumped, markdown cleared (it is stale).

    A document that needs no change comes back as it is, so a clean draft passes untouched.
    """
    if not edits.changes_anything(doc):
        return doc
    sections: list[ReportSectionNode] = []
    for si, node in enumerate(doc.sections):
        blocks = _blocks(node, si, edits) if node.blocks else ()
        claim_ids = tuple(c for c in node.claim_ids if c not in edits.removed_ids)
        body = _body(node.body_markdown, edits) if node.body_markdown else ""
        empty = not (claim_ids or body.strip() or node.tables or blocks)
        coverage = (
            CoverageState.DISCLOSED_GAP
            if empty and node.coverage is CoverageState.COMPLETE
            else node.coverage
        )
        sections.append(
            node.model_copy(
                update={
                    "claim_ids": claim_ids,
                    "blocks": blocks,
                    "body_markdown": body,
                    "coverage": coverage,
                }
            )
        )
    update: dict[str, object] = {
        "sections": tuple(sections),
        "version": doc.version + 1,
        "markdown": None,
    }
    if edits.bibliography is not None:
        update["citations"] = edits.bibliography
    return doc.model_copy(update=update)
