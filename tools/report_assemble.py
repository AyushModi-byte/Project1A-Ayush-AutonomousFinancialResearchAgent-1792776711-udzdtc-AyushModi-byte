"""Assembling the markdown of one report pass (T10).

``assemble`` renders every slot, then writes the three sections that describe the run (Data
Limitations, Sources, Confidence & Verification Notes) from what the pass actually used, and joins
the lot in template order. It is pure given its inputs, so the length control can call it again
after dropping a block and compare word counts.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ara.models.enums import CoverageState, ReportSection
from ara.models.report import DegradationNote, ReportSectionNode
from ara.models.report_blocks import Block, ChartSpec, Statement, TableBlock
from tools.report_auto import (
    LEGEND,
    confidence_section,
    limitations_section,
    not_completed_text,
    sources_section,
)
from tools.report_config import ReportPolicy, ReportTemplate
from tools.report_models import ReportGeneratorArgs
from tools.report_render import Grounding, RenderState, render_block

__all__ = ["ChartFn", "Pass", "Slot", "assemble", "statements_of", "stmts_of"]

ChartFn = Callable[[ChartSpec], str]


@dataclass(slots=True)
class Slot:
    """One template section as supplied, with the blocks that survive length control."""

    section: ReportSection
    required: bool
    blocks: list[Block]
    partial: bool
    supplied: bool


@dataclass(slots=True)
class Pass:
    """The result of one full render."""

    markdown: str
    nodes: tuple[ReportSectionNode, ...]
    state: RenderState
    statements: list[Statement]
    coverage: dict[ReportSection, CoverageState]
    not_completed: tuple[ReportSection, ...]


def statements_of(blocks: Sequence[Block]) -> list[Statement]:
    """Return every statement in ``blocks`` (tables carry none)."""
    return [s for b in blocks if not isinstance(b, TableBlock) for s in stmts_of(b)]


def stmts_of(block: Block) -> tuple[Statement, ...]:
    """Return the statements of one block; charts and tables have none."""
    return block.statements if hasattr(block, "statements") else ()


def assemble(
    args: ReportGeneratorArgs,
    template: ReportTemplate,
    slots: Sequence[Slot],
    grounding: Grounding,
    chart: ChartFn,
    policy: ReportPolicy,
    dropped: Sequence[str] = (),
) -> Pass:
    """Render all slots and the run-derived sections; see the module docstring."""
    state = RenderState(grounding, policy.low_confidence_below, chart)
    notes: dict[ReportSection, DegradationNote] = {n.section: n for n in args.degradations}
    bodies: dict[ReportSection, str] = {}
    nodes: dict[ReportSection, ReportSectionNode] = {}
    coverage: dict[ReportSection, CoverageState] = {}
    statements: list[Statement] = []
    for slot in slots:
        if slot.blocks:
            files_before = len(state.chart_files)
            parts = [render_block(b, state) for b in slot.blocks]
            if slot.partial:
                note = notes.get(slot.section)
                parts.append(
                    f"_Partial: {note.cause.strip()}_"
                    if note
                    else "_Partial: this section is incomplete._"
                )
            state_cov = CoverageState.PARTIAL if slot.partial else CoverageState.COMPLETE
            statements.extend(statements_of(slot.blocks))
            claim_ids = tuple(
                dict.fromkeys(s.claim_id for s in statements_of(slot.blocks) if s.claim_id)
            )
            bodies[slot.section] = "\n\n".join(parts)
            nodes[slot.section] = ReportSectionNode(
                section=slot.section,
                heading=policy.headings[slot.section],
                claim_ids=claim_ids,
                body_markdown=bodies[slot.section],
                coverage=state_cov,
                tables=tuple(b.title for b in slot.blocks if isinstance(b, TableBlock)),
                chart_paths=tuple(f"assets/{n}" for n in state.chart_files[files_before:]),
                blocks=tuple(slot.blocks),
            )
            coverage[slot.section] = state_cov
        else:
            bodies[slot.section] = not_completed_text(notes.get(slot.section))
            coverage[slot.section] = CoverageState.DISCLOSED_GAP
            nodes[slot.section] = ReportSectionNode(
                section=slot.section,
                heading=policy.headings[slot.section],
                body_markdown=bodies[slot.section],
                coverage=CoverageState.DISCLOSED_GAP,
            )
    not_completed = tuple(s.section for s in slots if s.required and not s.blocks)
    partial = tuple(s.section for s in slots if s.blocks and s.partial)
    uncertainties = [
        f"{s.text.strip()} {''.join(_marks(state, s))}".strip()
        for s in statements
        if s.kind.value == "UNCERTAINTY"
    ]
    auto: dict[ReportSection, str] = {}
    for section, record in args.run_records.items():
        auto[section] = record.strip()
    # Claims supplied but whose block the length control dropped: verified, yet not in the report.
    supplied = {
        s.claim_id for sec in args.sections for s in statements_of(sec.blocks) if s.claim_id
    }
    omitted = sorted(supplied - {s.claim_id for s in statements if s.claim_id})
    confidence, warn = confidence_section(
        statements, args.verification, low_below=policy.low_confidence_below, omitted=omitted
    )
    state.warnings.extend(warn)
    auto[ReportSection.CONFIDENCE_AND_VERIFICATION] = confidence
    auto[ReportSection.DATA_LIMITATIONS] = limitations_section(
        args.degradations,
        headings=policy.headings,
        not_completed=not_completed,
        partial=partial,
        truncated=dropped,
        uncertainties=uncertainties,
    )
    used = [grounding.citations[e] for e in sorted(state.evidence_used, key=_idnum)]
    calcs = [grounding.calcs[c] for c in sorted(state.calcs_used, key=_idnum)]
    auto[ReportSection.SOURCES] = sources_section(used, calcs)
    for section, text in auto.items():
        bodies[section] = text
        coverage[section] = CoverageState.COMPLETE
        nodes[section] = ReportSectionNode(
            section=section,
            heading=policy.headings[section],
            body_markdown=text,
            coverage=CoverageState.COMPLETE,
        )
    for section, banner in args.banners.items():
        if section in bodies and banner.strip():
            bodies[section] = f"> **{banner.strip()}**\n\n{bodies[section]}"
            nodes[section] = nodes[section].model_copy(update={"body_markdown": bodies[section]})
    ordered = [s for s in template.section_names if s in bodies]
    head = [
        f"# {args.title.strip()}",
        f"_{template.title} · report {args.report_id or '(unnumbered)'} v{args.version}_",
        f"> {policy.disclaimer.strip()}",
        LEGEND,
    ]
    body = [f"## {policy.headings[s]}\n\n{bodies[s]}" for s in ordered]
    return Pass(
        "\n\n".join([*head, *body]) + "\n",
        tuple(nodes[s] for s in ordered),
        state,
        statements,
        coverage,
        not_completed,
    )


def _marks(state: RenderState, stmt: Statement) -> list[str]:
    out = [state.grounding.citations[e].marker for e in stmt.evidence_ids]
    return out + [f"[{c}]" for c in stmt.calc_ids]


def _idnum(identifier: str) -> tuple[int, str]:
    """Sort ``E2`` before ``E10``: numeric where the id ends in digits."""
    digits = "".join(ch for ch in identifier if ch.isdigit())
    return (int(digits) if digits else 0, identifier)
