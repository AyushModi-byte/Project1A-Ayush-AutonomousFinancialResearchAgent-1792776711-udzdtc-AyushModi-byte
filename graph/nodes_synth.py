"""The synthesizer node: conflict detection is real, the rest of synthesis is not yet (P28).

Blueprint §2 draws one ``synthesizer`` node; PRD §33 gives it six jobs. P28 builds the first
(detect conflicts and comparability differences); resolution (P29), triangulation and sentiment
alignment (P30) and narrative threading (P30) are still missing, so the node keeps returning the
disclosed ``not_yet_implemented`` note for them. Detecting is not resolving: the conflicts are
published for the next stage, and nothing here chooses a value, so the report cannot yet claim a
disagreement is settled.
"""

from __future__ import annotations

from ara.models.enums import ReportSection
from ara.models.report import DegradationNote
from graph.instrument import Delta, NodeFn
from graph.placeholders import not_yet_implemented
from graph.runtime import GraphRuntime
from graph.state import GraphState

__all__ = ["synthesizer"]


def synthesizer(rt: GraphRuntime) -> NodeFn:
    """Detect conflicts in the run's evidence; disclose the stages that do not exist yet."""

    async def run(state: GraphState) -> Delta:
        delta: Delta = {"degradation_notes": (not_yet_implemented("synthesizer"),)}
        engine = rt.conflict_engine
        if engine is None:
            return delta
        result = await engine.detect(list(state.get("evidence", ())))
        delta["conflicts"] = result.conflicts
        delta["comparability"] = result.findings
        if result.notes:
            delta["degradation_notes"] = (
                *delta["degradation_notes"],
                DegradationNote(
                    section=ReportSection.CROSS_SOURCE_FINDINGS,
                    cause="conflict detection was incomplete",
                    tried=result.notes,
                    impact="some disagreements between sources may not have been looked for",
                    user_suggestion="Treat the absence of a listed conflict as 'not checked' for "
                    "the items named above.",
                    confidence_delta=0.0,
                ),
            )
        return delta

    return run
