"""Helpers for the drafter and reporter nodes: turn graph state into report inputs (P37).

Pure functions of the state, so the nodes stay thin (Blueprint §2 "no business logic in nodes") and
each step is testable without a graph: the template the run planned for, the facts the scope and
methodology records read, the verified document with each statement's final confidence, and the
arguments of ``report_generator``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from agent.degradation import DegradationReport
from agent.draft_record import RunFacts, methodology_record, scope_record
from ara.models.enums import CoverageState, ReportSection
from ara.models.report import Claim, DegradationNote, ReportDoc
from ara.models.report_blocks import (
    Block,
    CalloutBlock,
    ChartBlock,
    ParagraphBlock,
    TableBlock,
)
from graph.state import GraphState
from tools.report_config import ReportTemplate, load_template
from tools.report_models import ReportGeneratorArgs, SectionInput

__all__ = [
    "build_args",
    "cited_in",
    "run_facts",
    "template_of",
    "with_final_confidence",
]

DEFAULT_TEMPLATE = "full_report"


def template_of(state: GraphState) -> ReportTemplate:
    """Return the template the run planned for (the full report when none was recorded)."""
    context = state.get("plan_context")
    return context.template if context is not None else load_template(DEFAULT_TEMPLATE)


def cited_in(doc: ReportDoc | None) -> tuple[str, ...]:
    """Return the evidence ids the document's blocks cite, in order, without repeats."""
    if doc is None:
        return ()
    ids: list[str] = []
    for node in doc.sections:
        for block in node.blocks:
            if isinstance(block, TableBlock | ChartBlock):
                ids.extend(block.evidence_ids)
            if isinstance(block, ParagraphBlock | CalloutBlock):
                ids.extend(i for s in block.statements for i in s.evidence_ids)
    return tuple(dict.fromkeys(ids))


def with_final_confidence(doc: ReportDoc, claims: Sequence[Claim]) -> ReportDoc:
    """Return ``doc`` with each statement showing the confidence verification gave its claim."""
    final = {c.claim_id: c.confidence for c in claims}
    if not final:
        return doc

    def block(item: Block) -> Block:
        if not isinstance(item, ParagraphBlock | CalloutBlock):
            return item
        statements = tuple(
            s.model_copy(update={"confidence": final[s.claim_id]}) if s.claim_id in final else s
            for s in item.statements
        )
        return item.model_copy(update={"statements": statements})

    sections = tuple(
        node.model_copy(update={"blocks": tuple(block(b) for b in node.blocks)})
        for node in doc.sections
    )
    return doc.model_copy(update={"sections": sections})


def run_facts(
    state: GraphState,
    template: ReportTemplate,
    cited: Sequence[str],
    memory_note: str | None = None,
) -> RunFacts:
    """Collect what the scope and methodology records read from the state."""
    plan = state.get("plan")
    budgets = state.get("budgets")
    return RunFacts(
        query=state.get("query_raw", ""),
        mode=state.get("mode", "test"),
        template_title=template.title,
        max_pages=template.max_pages,
        entities=tuple(state.get("entities", ())),
        assumptions=tuple(state.get("assumptions", ())),
        tool_calls=tuple(state.get("tool_calls", ())),
        evidence=tuple(state.get("evidence", ())),
        cited_evidence=frozenset(cited),
        memory_hits=tuple(state.get("memory_hits", ())),
        memory_note=memory_note,
        plan_method=state.get("plan_method"),
        plan_version=plan.version if plan is not None else None,
        replans=state.get("replans", 0),
        budgets=budgets,
        errors=tuple(state.get("errors", ())),
        bundle=state.get("bundle"),
        stop_reason=state.get("degrade_reason"),
    )


def _sections(doc: ReportDoc | None) -> list[SectionInput]:
    if doc is None:
        return []
    return [
        SectionInput(
            section=node.section,
            blocks=node.blocks,
            partial=node.coverage is CoverageState.PARTIAL,
        )
        for node in doc.sections
        if node.blocks
    ]


def build_args(
    state: GraphState,
    template: ReportTemplate,
    doc: ReportDoc | None,
    *,
    title: str,
    report_id: str | None,
    notes: Sequence[DegradationNote],
    banners: Mapping[str, str],
    memory_note: str | None,
) -> ReportGeneratorArgs:
    """Return the arguments of ``report_generator`` for the verified ``doc`` (or no content).

    With ``doc`` ``None`` no section is supplied, so every required section renders as ``Not
    completed`` with its note and the report contains nothing the run could not support.
    """
    cited = cited_in(doc)
    facts = run_facts(state, template, cited, memory_note)
    records: dict[ReportSection, str] = {}
    if ReportSection.SCOPE_AND_ASSUMPTIONS in template.section_names:
        records[ReportSection.SCOPE_AND_ASSUMPTIONS] = scope_record(facts)
    if ReportSection.RESEARCH_METHODOLOGY in template.section_names:
        records[ReportSection.RESEARCH_METHODOLOGY] = methodology_record(facts)
    return ReportGeneratorArgs(
        template=template.id,
        title=title,
        sections=_sections(doc),
        sources=list(doc.citations) if doc is not None else [],
        calculations=list(state.get("calculations", ())),
        degradations=list(notes),
        banners={ReportSection(k): v for k, v in banners.items()},
        run_records=records,
        verification=list(state.get("verification_results", ())),
        report_id=report_id,
        version=doc.version if doc is not None else 1,
    )


def notes_for(state: GraphState, report: DegradationReport | None) -> tuple[DegradationNote, ...]:
    """Return the notes the report lists: the protocol's, plus every later recorded note."""
    recorded = tuple(state.get("degradation_notes", ()))
    return report.notes_with(recorded) if report is not None else recorded
