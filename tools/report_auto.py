"""The sections the renderer writes from run state: limitations, sources, verification (T10).

A model never writes these (PRD §44-45, §54): they are statements about the run itself, so they are
derived from what the run recorded - degradation notes, verification results, the citations actually
used, and what rendering dropped. Where the run recorded nothing, the section says so in terms of
what was recorded, never as reassurance.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from decimal import Decimal

from ara.models.enums import ClaimKind, ReportSection, Verdict
from ara.models.report import Citation, DegradationNote, VerifResult
from ara.models.report_blocks import Statement
from ara.models.synthesis import CalcRecord

__all__ = ["LEGEND", "confidence_section", "limitations_section", "sources_section"]

LEGEND = (
    "**Statement tags.** FACT: reported by a cited source. CALCULATION: computed by the "
    "calculation engine from cited inputs. INTERPRETATION: analysis under stated premises, not a "
    "fact. UNCERTAINTY: a stated gap or doubt. Markers such as [E12] point to the Sources section; "
    "[C3] to a calculation record."
)


def note_text(note: DegradationNote, headings: Mapping[ReportSection, str]) -> str:
    """Render one degradation note as a single list item."""
    delta = (
        f" Confidence adjustment: {note.confidence_delta:+.2f}." if note.confidence_delta else ""
    )
    return (
        f"**{headings[note.section]}** - {note.cause.strip()} Tried: {'; '.join(note.tried)}. "
        f"Impact: {note.impact.strip()} Suggested action: {note.user_suggestion.strip()}{delta}"
    )


def not_completed_text(note: DegradationNote | None) -> str:
    """Return the text of a 'Not completed' section; never filler."""
    if note is None:
        return (
            "_Not completed: no content was produced for this section and no reason was recorded "
            "for the gap._"
        )
    return (
        f"_Not completed: {note.cause.strip()} Tried: {'; '.join(note.tried)}. "
        f"Impact: {note.impact.strip()} Suggested action: {note.user_suggestion.strip()}_"
    )


def limitations_section(
    notes: Sequence[DegradationNote],
    *,
    headings: Mapping[ReportSection, str],
    not_completed: Sequence[ReportSection],
    partial: Sequence[ReportSection],
    truncated: Sequence[str],
    uncertainties: Sequence[str],
) -> str:
    """Write Data Limitations from the run's degradation notes and what rendering changed."""
    lines: list[str] = []
    if notes:
        lines.append("**Recorded degradations.**\n")
        lines.extend(f"- {note_text(n, headings)}" for n in notes)
    if not_completed:
        names = ", ".join(headings[s] for s in not_completed)
        lines.append(f"\n**Sections not completed:** {names}.")
    if partial:
        lines.append(
            "\n**Sections marked partial:** " + ", ".join(headings[s] for s in partial) + "."
        )
    if truncated:
        lines.append(
            "\n**Omitted for length** (lowest-priority blocks, to meet the page target):\n"
        )
        lines.extend(f"- {t}" for t in truncated)
    if uncertainties:
        lines.append("\n**Stated uncertainties.**\n")
        lines.extend(f"- {u}" for u in uncertainties)
    if not lines:
        return "No degradation, gap, truncation or uncertainty was recorded for this run."
    return "\n".join(lines).strip()


def _date(value: object) -> str:
    return str(value)[:10] if value else "n/a"


def _grouped(citations: Sequence[Citation]) -> list[list[Citation]]:
    """Group citations that point at the same document with the same description.

    A statement table can cite thirty records from one API response; listing the response once with
    all its markers keeps the bibliography to what a reader needs (where, when, how reliable).
    Records that differ in title (which carries the as-of date), URL, accession, dates or tier stay
    apart, so no distinction a reader could use is lost.
    """
    groups: dict[tuple[object, ...], list[Citation]] = {}
    for c in citations:
        key = (
            c.source_type,
            c.title,
            c.url,
            c.accession,
            _date(c.published_at),
            _date(c.retrieved_at),
            c.tier,
        )
        groups.setdefault(key, []).append(c)
    return list(groups.values())


def sources_section(citations: Sequence[Citation], calcs: Sequence[CalcRecord]) -> str:
    """Write the bibliography of the evidence cited, and the calculation records used."""
    lines: list[str] = []
    if citations:
        lines += [
            "| Marker | Type | Title | Published | URL / accession | Retrieved | Tier |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for group in _grouped(citations):
            c = group[0]
            where = c.url or c.accession or ""
            if c.url and c.accession:
                where = f"{c.url} ({c.accession})"
            title = (c.title or "").replace("|", "\\|")
            markers = ", ".join(g.marker for g in group)
            lines.append(
                f"| {markers} | {c.source_type} | {title} | {_date(c.published_at)} | "
                f"{where} | {_date(c.retrieved_at)} | {c.tier} |"
            )
    else:
        lines.append("No evidence is cited in this report.")
    if calcs:
        lines += ["", "**Calculation records.**", ""]
        for calc in calcs:
            result = f"{calc.result.value} {calc.result.unit.value}"
            sources = ", ".join(f"{k}: {v}" for k, v in sorted(calc.input_evidence.items()))
            extra = f" Assumptions: {'; '.join(calc.assumptions)}." if calc.assumptions else ""
            warn = f" Warnings: {'; '.join(calc.warnings)}." if calc.warnings else ""
            lines.append(
                f"- [{calc.calc_id}] {calc.calc_type.value}: `{calc.formula}` = {result}. "
                f"Inputs from {sources or ', '.join(calc.input_evidence_ids)}.{extra}{warn}"
            )
    return "\n".join(lines)


def confidence_section(
    statements: Sequence[Statement],
    verification: Sequence[VerifResult],
    *,
    low_below: Decimal,
    omitted: Sequence[str] = (),
) -> tuple[str, tuple[str, ...]]:
    """Write Confidence & Verification Notes; also return warnings about the verification input.

    ``omitted`` are the claims whose block the length control dropped: they were checked, are not in
    the report, and are not an inconsistency in the verification input.
    """
    warnings: list[str] = []
    kinds = Counter(s.kind for s in statements)
    counts = ", ".join(f"{k.value} {kinds.get(k, 0)}" for k in ClaimKind)
    lines = [f"**Statements in this report:** {len(statements)} ({counts})."]
    if statements:
        mean = sum(s.confidence for s in statements) / len(statements)
        low = sum(1 for s in statements if Decimal(str(s.confidence)) < low_below)
        lines.append(f"Mean stated confidence {mean:.2f}; {low} statement(s) below {low_below}.")
    in_report = {s.claim_id for s in statements if s.claim_id}
    results = {v.claim_id: v for v in verification if v.claim_id in in_report}
    dropped = set(omitted)
    removed = [
        v for v in verification if v.claim_id not in in_report and v.verdict is Verdict.REMOVED
    ]
    left_out = [v for v in verification if v.claim_id in dropped and v not in removed]
    stray = len(verification) - len(results) - len(removed) - len(left_out)
    if stray:
        warnings.append(f"{stray} verification result(s) refer to claims not in this report")
    unverified = [s for s in statements if s.claim_id is None or s.claim_id not in results]
    lines.append("")
    if not verification:
        lines.append(
            "**No verification results were supplied for this report: every statement is an "
            "unverified draft.**"
        )
    else:
        tally = Counter(v.verdict for v in results.values())
        tally[Verdict.REMOVED] += len(removed)
        lines += ["| Verdict | Claims |", "| --- | --- |"]
        lines += [f"| {v.value} | {tally.get(v, 0)} |" for v in Verdict]
        lines.append(f"\n{len(unverified)} statement(s) carry no verification result.")
        flagged = [v for v in results.values() if v.verdict is not Verdict.VERIFIED]
        if flagged:
            lines += ["", "**Not simply verified.**", ""]
            lines += [f"- {v.claim_id} - {v.verdict.value}: {v.note or 'no note'}" for v in flagged]
        if left_out:
            lines += [
                "",
                f"**Omitted for length.** {len(left_out)} checked claim(s) are not in this report "
                "because their blocks were dropped to meet the page target (listed in Data "
                "Limitations); they are not counted above.",
            ]
        if removed:
            lines += ["", "**Removed from the draft (not in this report).**", ""]
            lines += [f"- {v.claim_id}: {v.note or 'no note'}" for v in removed]
    return "\n".join(lines), tuple(warnings)
