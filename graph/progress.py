"""Plan-progress queries shared by the step selector, the gap checker and the routers (P25).

Pure functions over the state, so the node that *changes* progress and the edge that *reads* it
cannot disagree about what "pending" means.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ara.models.enums import StepStatus, ToolStatus
from ara.models.evidence import ToolCallRecord
from ara.models.planning import PlanStep, ResearchPlan
from graph.state import GraphState

__all__ = [
    "is_research_step",
    "next_step",
    "pending_steps",
    "retryable_failures",
    "steps_executed",
]

_NOT_RUN = (None, StepStatus.PENDING)
_FINISHED = (StepStatus.DONE, StepStatus.SATISFIED_BY_MEMORY)


def is_research_step(step: PlanStep, report_tool: str) -> bool:
    """Return True for a step the executor runs (the report step is the reporter's)."""
    return step.tool_candidates[0] != report_tool


def pending_steps(
    plan: ResearchPlan | None, status: Mapping[str, StepStatus], report_tool: str
) -> tuple[PlanStep, ...]:
    """Return the research steps that have not run, in plan order."""
    if plan is None:
        return ()
    return tuple(
        s
        for s in plan.steps
        if is_research_step(s, report_tool) and status.get(s.step_id) in _NOT_RUN
    )


def next_step(state: GraphState, report_tool: str) -> PlanStep | None:
    """Return the first pending research step, or ``None`` when every one has run."""
    pending = pending_steps(state.get("plan"), state.get("step_status", {}), report_tool)
    return pending[0] if pending else None


def steps_executed(state: GraphState) -> int:
    """Return how many steps ran for real (a skipped step spent nothing)."""
    return sum(1 for r in state.get("step_runs", {}).values() if r.status is not StepStatus.SKIPPED)


def retryable_failures(
    plan: ResearchPlan | None,
    status: Mapping[str, StepStatus],
    calls: Sequence[ToolCallRecord],
) -> tuple[str, ...]:
    """Return failed steps that still have a candidate tool no call of theirs has failed with.

    Those are the only failures a replan can plausibly fix, so they are what lets the gap checker
    ask for one without looping on a step nothing can change.
    """
    if plan is None:
        return ()
    tried: dict[str, set[str]] = {}
    for call in calls:
        if call.step_id and call.result.status is ToolStatus.ERROR:
            tried.setdefault(call.step_id, set()).add(call.tool)
    return tuple(
        s.step_id
        for s in plan.steps
        if status.get(s.step_id) is StepStatus.FAILED
        and set(s.tool_candidates) - tried.get(s.step_id, set())
    )
