"""The synthesizer node: detection and resolution are real, the rest of synthesis is not yet (P29).

Blueprint §2 draws one ``synthesizer`` node; PRD §33 gives it six jobs. P28 built detection and P29
builds resolution, triangulation and confidence: the node detects conflicts, resolves each by the
ordered rules (never averaging), triangulates figures by independence group, scores confidence, and
puts every decision in the state *and* in the trace with its rationale (disagreement tracking, PRD
§38). Sentiment-fact alignment and narrative threading (P30) do not exist yet, so the node keeps
returning the disclosed ``not_yet_implemented`` note for them.
"""

from __future__ import annotations

from ara.models.enums import ReportSection, SpanKind
from ara.models.report import DegradationNote
from ara.models.synthesis import Conflict, Resolution
from graph.instrument import Delta, NodeFn
from graph.placeholders import not_yet_implemented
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


def synthesizer(rt: GraphRuntime) -> NodeFn:
    """Detect, resolve and triangulate; disclose the stages that do not exist yet."""

    async def run(state: GraphState) -> Delta:
        delta: Delta = {"degradation_notes": (not_yet_implemented("synthesizer"),)}
        engine = rt.conflict_engine
        if engine is None:
            return delta
        evidence = list(state.get("evidence", ()))
        result = await engine.detect(evidence)
        delta["conflicts"] = result.conflicts
        delta["comparability"] = result.findings
        notes = list(result.notes)
        if rt.settler is not None:
            settlement = rt.settler.settle(
                evidence, result.conflicts, state.get("calculations", ()), now=rt.clock.now()
            )
            delta["resolutions"] = settlement.resolutions
            delta["triangulations"] = settlement.triangulations
            delta["confidence"] = settlement.confidence
            by_id = {c.conflict_id: c for c in result.conflicts}
            for resolution in settlement.resolutions:
                _trace(rt, by_id[resolution.conflict_id], resolution)
            notes.extend(settlement.notes)
        if notes:
            delta["degradation_notes"] = (
                *delta["degradation_notes"],
                DegradationNote(
                    section=ReportSection.CROSS_SOURCE_FINDINGS,
                    cause="conflict detection or scoring was incomplete",
                    tried=tuple(notes),
                    impact="some disagreements between sources may not have been looked for",
                    user_suggestion="Treat the absence of a listed conflict as 'not checked' for "
                    "the items named above.",
                    confidence_delta=0.0,
                ),
            )
        return delta

    return run
