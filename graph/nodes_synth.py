"""The synthesizer node: detect, resolve, triangulate, derive, align, thread, insights (P30).

Blueprint §2 draws one ``synthesizer`` node and PRD §33 gives it its jobs. P28 detects conflicts,
P29 resolves them, triangulates and scores confidence, and P30 composes the rest: derived
calculations from the calculation engine, sentiment-fact alignment, cross-source insights and
narrative threads, all collected in a :class:`~synthesis.bundle.SynthesisBundle`. Nothing here
chooses a value by itself or does arithmetic; each stage is a class the composition root injects,
and a missing one is disclosed rather than skipped silently.

Every decision reaches the state and the trace: resolutions with their rationale, the calculations
requested, the threads and insights with the ids they rest on.
"""

from __future__ import annotations

from ara.models.enums import ReportSection, SpanKind
from ara.models.report import DegradationNote
from ara.models.synthesis import Conflict, Resolution
from graph.instrument import Delta, NodeFn
from graph.runtime import GraphRuntime
from graph.state import GraphState

__all__ = ["synthesizer"]


def _trace(rt: GraphRuntime, conflict: Conflict, resolution: Resolution) -> None:
    """Record one conflict and how it was settled, with the reasoning, in the trace."""
    with rt.tracer.span(
        SpanKind.CONFLICT,
        "conflict",
        component="synthesis",
        attrs={
            "conflict_id": conflict.conflict_id,
            "kind": conflict.kind.value,
            "entity": conflict.entity_id,
            "metric": conflict.metric,
            "members": list(conflict.members),
            "causes": [c.value for c in conflict.cause_candidates],
            "difference": None
            if conflict.max_relative_difference is None
            else str(conflict.max_relative_difference),
            "flagged": conflict.flagged,
        },
    ):
        pass
    with rt.tracer.span(
        SpanKind.RESOLUTION,
        "resolution",
        component="synthesis",
        attrs={
            "conflict_id": resolution.conflict_id,
            "method": resolution.method.value,
            "cause": resolution.cause.value,
            "chosen": list(resolution.chosen_evidence),
            "rejected": list(resolution.rejected_evidence),
            "superseded": list(resolution.superseded_evidence),
            "rationale": resolution.rationale,
            "residual_uncertainty": resolution.residual_uncertainty,
            "disclosure": resolution.disclosure_text,
            "confidence": resolution.confidence,
        },
    ):
        pass


def _trace_bundle(rt: GraphRuntime, delta: Delta) -> None:
    """Record the composed threads and insights, so each can be traced to its premises."""
    for thread in delta.get("narrative_threads", ()):
        with rt.tracer.span(
            SpanKind.EVIDENCE,
            "thread",
            component="synthesis",
            attrs={
                "thread_id": thread.thread_id,
                "theme": thread.theme,
                "source_types": list(thread.source_types),
                "single_source": thread.single_source,
                "counter_evidence": list(thread.counter_evidence_ids),
                "confidence": thread.confidence,
            },
        ):
            pass
    for insight in delta.get("insights", ()):
        with rt.tracer.span(
            SpanKind.EVIDENCE,
            "insight",
            component="synthesis",
            attrs={
                "insight_id": insight.insight_id,
                "kind": insight.kind.value,
                "rule": insight.rule,
                "label": insight.label.value,
                "evidence": list(insight.evidence_ids),
                "calcs": list(insight.calc_ids),
                "premises": [p.text for p in insight.premises],
            },
        ):
            pass


def synthesizer(rt: GraphRuntime) -> NodeFn:
    """Detect, resolve, triangulate, derive, align and thread; disclose what could not run."""

    async def run(state: GraphState) -> Delta:
        delta: Delta = {}
        engine = rt.conflict_engine
        if engine is None:
            return delta
        evidence = list(state.get("evidence", ()))
        detection = await engine.detect(evidence)
        delta["conflicts"] = detection.conflicts
        delta["comparability"] = detection.findings
        notes = list(detection.notes)
        if rt.settler is not None:
            calcs = tuple(state.get("calculations", ()))
            settlement = rt.settler.settle(evidence, detection.conflicts, calcs, now=rt.clock.now())
            delta["resolutions"] = settlement.resolutions
            delta["triangulations"] = settlement.triangulations
            delta["confidence"] = settlement.confidence
            by_id = {c.conflict_id: c for c in detection.conflicts}
            for resolution in settlement.resolutions:
                _trace(rt, by_id[resolution.conflict_id], resolution)
            notes.extend(settlement.notes)
            if rt.composer is not None:
                bundle = await rt.composer.compose(
                    evidence=evidence,
                    detection=detection,
                    settlement=settlement,
                    calculations=calcs,
                )
                delta["bundle"] = bundle
                delta["calculations"] = bundle.calculations
                delta["narrative_threads"] = bundle.threads
                delta["insights"] = bundle.insights
                delta["confidence"] = bundle.confidence
                _trace_bundle(rt, delta)
                notes = [n for n in bundle.notes if n not in notes] + notes
        if notes:
            delta["degradation_notes"] = (
                DegradationNote(
                    section=ReportSection.CROSS_SOURCE_FINDINGS,
                    cause="synthesis was incomplete",
                    tried=tuple(dict.fromkeys(notes)),
                    impact="some disagreements, trends or cross-source observations may be missing",
                    user_suggestion="Treat the absence of a listed conflict, insight or thread as "
                    "not checked for the items named above.",
                    confidence_delta=0.0,
                ),
            )
        return delta

    return run
