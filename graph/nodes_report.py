"""The drafter and reporter nodes: from synthesis to the final cited, verified report (P37).

Blueprint §2: ``synthesizer -> drafter -> verifier <-> corrector -> reporter -> evaluator``.

The **drafter** writes the report document and its registered claims from the run's records
(:mod:`agent.drafter`); it writes nothing for a section the degradation protocol disclosed as a gap.
The **reporter** renders the document the verifier left - never the raw draft - through the report
generator, which refuses an uncited statement, writes Data Limitations, Sources and Confidence &
Verification Notes from the run, and applies the page limit. The scope and methodology sections are
written from recorded state (:mod:`agent.draft_record`). If the document cannot be rendered, or was
not verified, the reporter produces the disclosed-gap report instead: a report that states nothing
rather than something unchecked.
"""

from __future__ import annotations

from pathlib import Path

from agent.degradation import DegradationReport
from agent.draft_format import display_name
from agent.drafter import DraftInputs
from ara.errors import ToolNotFoundError
from ara.models.enums import ReportSection, SpanKind
from ara.models.report import DegradationNote, ReportDoc
from graph.instrument import Delta, NodeFn
from graph.report_build import (
    build_args,
    notes_for,
    template_of,
    with_final_confidence,
)
from graph.runtime import GraphRuntime
from graph.state import GraphState
from tools.report_models import ReportGeneratorData
from tools.report_render import ReportRenderError

__all__ = ["drafter", "reporter"]

_SUGGESTION = (
    "Run the research again with a tool that supplies this section's data, or consult the "
    "company's filings directly."
)


def _note(section: ReportSection, cause: str, tried: str, impact: str) -> DegradationNote:
    return DegradationNote(
        section=section,
        cause=cause,
        tried=(tried,),
        impact=impact,
        user_suggestion=_SUGGESTION,
    )


def _unexplained(
    sections: tuple[str, ...], report: DegradationReport | None, required: set[ReportSection]
) -> tuple[DegradationNote, ...]:
    """Notes for required sections the drafter had nothing to say for and nobody explained."""
    explained = {n.section for n in report.notes} if report is not None else set()
    return tuple(
        _note(
            ReportSection(name),
            "the run holds no recorded evidence, calculation or synthesis record this section "
            "could cite",
            "every evidence record, calculation and synthesis record of the run was examined for "
            "this section",
            "the section has no content; nothing was written for it",
        )
        for name in sections
        if ReportSection(name) in required and ReportSection(name) not in explained
    )


def drafter(rt: GraphRuntime) -> NodeFn:
    """Write the draft document and register its claims."""

    async def run(state: GraphState) -> Delta:
        if rt.drafter is None:
            return {
                "degradation_notes": (
                    _note(
                        ReportSection.EXECUTIVE_SUMMARY,
                        "no drafter was configured for this run",
                        "the drafter node ran without a drafter",
                        "no report draft was written",
                    ),
                )
            }
        template = template_of(state)
        report = state.get("degradation")
        draft = rt.drafter.draft(
            DraftInputs(
                report_id=rt.ids.report_id(),
                now=rt.clock.now(),
                template=template,
                policy=rt.report_policy,
                entities=tuple(state.get("entities", ())),
                evidence=tuple(state.get("evidence", ())),
                calculations=tuple(state.get("calculations", ())),
                bundle=state.get("bundle"),
                confidence=state.get("confidence", {}),
                degradation=report,
            )
        )
        with rt.tracer.span(
            SpanKind.REPORT,
            "draft",
            component="agent",
            attrs={
                "template": template.id,
                "written": list(draft.sections_written),
                "gap_rule": list(draft.sections_left_to_the_gap_rule),
                "drafter_rule": report.drafter_rule if report is not None else "",
                "nothing_to_say": list(draft.sections_with_nothing_to_say),
                "claims": len(draft.claims),
                "cited_evidence": len(draft.cited_evidence),
                "notes": list(draft.notes),
            },
        ):
            pass
        delta: Delta = {"draft_report": draft.doc, "claims": draft.claims}
        notes = _unexplained(
            draft.sections_with_nothing_to_say, report, set(template.required_sections)
        )
        if notes:
            delta["degradation_notes"] = notes
        return delta

    return run


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _title(state: GraphState, doc: ReportDoc | None, template_title: str) -> str:
    if doc is not None:
        return doc.title
    names = ", ".join(display_name(e) for e in tuple(state.get("entities", ()))[:3])
    return f"{names}: {template_title}" if names else template_title


def reporter(rt: GraphRuntime) -> NodeFn:
    """Render the verified document into the final report and write it to the output directory."""

    async def run(state: GraphState) -> Delta:
        template = template_of(state)
        report = state.get("degradation")
        doc = state.get("draft_report")
        status = state.get("verification_status", "not_run")
        extra: list[DegradationNote] = []
        if doc is not None and status != "passed":
            extra.append(
                _note(
                    ReportSection.CONFIDENCE_AND_VERIFICATION,
                    f"verification did not complete (status {status})",
                    "the verifier did not return a final verdict for the draft",
                    "the draft was withheld rather than shipped unverified",
                )
            )
            doc = None
        verified = with_final_confidence(doc, state.get("verified_claims", ())) if doc else None
        try:
            tool = rt.registry.get(rt.executor.config.report_tool)
        except ToolNotFoundError as exc:
            return {
                "degradation_notes": (
                    _note(
                        ReportSection.DATA_LIMITATIONS,
                        f"the report generator is unavailable: {exc.message}",
                        "the reporter asked the registry for the report generator",
                        "no final report was produced",
                    ),
                )
            }
        notes = (*notes_for(state, report), *extra)
        banners = report.banners if report is not None else {}
        title = _title(state, verified, template.title)
        report_id = verified.report_id if verified is not None else rt.ids.report_id()
        args = build_args(
            state,
            template,
            verified,
            title=title,
            report_id=report_id,
            notes=notes,
            banners=banners,
            memory_note=rt.memory_unavailable,
        )
        try:
            result = await tool.run(args)
        except ReportRenderError as exc:
            problem = _note(
                ReportSection.DATA_LIMITATIONS,
                f"the verified draft could not be rendered: {exc.message[:300]}",
                "the report generator checked every statement, table and chart against the run",
                "the draft was withheld; the report below contains no drafted content",
            )
            verified = None
            args = build_args(
                state,
                template,
                None,
                title=title,
                report_id=report_id,
                notes=(*notes, problem),
                banners=banners,
                memory_note=rt.memory_unavailable,
            )
            result = await tool.run(args)
            extra.append(problem)
        data = ReportGeneratorData.model_validate(result.data)
        cited = frozenset(data.citation_map.values())
        with rt.tracer.span(
            SpanKind.REPORT,
            "report_render",
            component="report",
            attrs={
                "template": data.template,
                "words": data.words,
                "pages": data.pages_estimate,
                "statements": data.statements_by_kind,
                "not_completed": [s.value for s in data.not_completed],
                "truncated": list(data.truncated),
                "warnings": list(data.warnings),
                "cited_evidence": len(cited),
                "content_withheld": verified is None and state.get("draft_report") is not None,
            },
        ):
            pass
        out = rt.options.output_dir
        if out is not None and data.report.markdown is not None:
            _write(out / rt.graph_config.output.report_filename, data.report.markdown)
        delta: Delta = {"final_report": data.report, "cited_evidence": cited}
        if extra:
            delta["degradation_notes"] = tuple(extra)
        return delta

    return run
