"""Nodes of the research loop: step selector and executor (P25; Blueprint §2).

The gap checker and the temporal re-check are in :mod:`graph.nodes_gap`.

The loop is ``step_selector -> executor -> evidence_normalizer -> gap_checker -> (step_selector |
planner | synthesizer)``. Blueprint §2 draws ``tool_runner`` and ``memory_write_incremental`` inside
the loop; in this implementation they are the executor's own micro-loop (P24: every tool call goes
through :class:`~tools.executor.ToolExecutor`, and memory is consulted before it), so there is no
separate node to wire (ADR-083).
"""

from __future__ import annotations

from agent.exec_models import ExecEventKind, StepRun
from agent.exec_plan import dependency_block, skipped_run
from ara.models.enums import ReportSection, StepStatus
from ara.models.report import DegradationNote
from graph.gap import stopped_early
from graph.instrument import Delta, NodeFn
from graph.progress import next_step
from graph.runtime import GraphRuntime
from graph.state import GraphState, need

__all__ = ["evidence_normalizer", "executor", "step_selector"]


def step_selector(rt: GraphRuntime) -> NodeFn:
    """Pick the next runnable step, recording as skipped any whose dependency did not complete."""
    report_tool = rt.executor.config.report_tool

    async def node(state: GraphState) -> Delta:
        status = dict(state.get("step_status", {}))
        skipped: dict[str, StepRun] = {}
        probe: GraphState = {**state, "step_status": status}
        step = next_step(probe, report_tool)
        while step is not None:
            why = dependency_block(step, status)
            if why is None:
                break
            skipped[step.step_id] = skipped_run(step, why)
            status[step.step_id] = StepStatus.SKIPPED
            rt.context.mark_step(step.step_id, StepStatus.SKIPPED)
            probe = {**state, "step_status": status}
            step = next_step(probe, report_tool)
        return {
            "current_step": step.step_id if step else "",
            "step_status": dict.fromkeys(skipped, StepStatus.SKIPPED),
            "step_runs": skipped,
        }

    return node


def executor(rt: GraphRuntime) -> NodeFn:
    """Run the selected step's bounded Thought-Action-Observation loop (P24)."""

    async def node(state: GraphState) -> Delta:
        plan = need(state, "plan")
        step_id = need(state, "current_step")
        step = next(s for s in plan.steps if s.step_id == step_id)
        scope = tuple(dict.fromkeys(t for s in plan.steps for t in s.subject_tickers))
        run = await rt.executor.run_step(step, scope=scope)
        delta: Delta = {
            "step_status": {step_id: run.status},
            "step_runs": {step_id: run},
            "tool_calls": run.calls,
            "errors": (*run.errors, *((run.error,) if run.error else ())),
            "call_fingerprints": frozenset(c.args_fingerprint for c in run.calls),
        }
        _publish_breakers(rt, state, delta)
        if run.budget_exhausted:
            rt.executor.mark_degraded()
            why = next(
                (e.detail for e in run.events if e.kind is ExecEventKind.BUDGET_EXHAUSTED),
                "the run budget was exhausted",
            )
            delta["degrade_reason"] = f"during {step_id}: {why}"
            delta["degradation_notes"] = (stopped_early(delta["degrade_reason"]),)
        return delta

    return node


def _cascade_note(reason: str) -> DegradationNote:
    return DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause=reason[:500],
        tried=("each failing tool was retried, then its circuit opened and it was skipped",),
        impact="the remaining steps were not run; the report covers what was gathered before the "
        "failures and says what is missing",
        user_suggestion="Check the network or the providers' status pages, then re-run.",
        confidence_delta=0.0,
    )


def _publish_breakers(rt: GraphRuntime, state: GraphState, delta: Delta) -> None:
    """Put the circuit states in the state and degrade the run on a cascade (P35; PRD §53)."""
    if rt.breaker is None:
        return
    delta["circuit_state"] = rt.breaker.states()
    signal = rt.breaker.cascade()
    if signal.active and not state.get("degrade_reason") and "degrade_reason" not in delta:
        rt.executor.mark_degraded()
        delta["degrade_reason"] = f"circuit cascade: {signal.reason}"
        delta["degradation_notes"] = (
            *delta.get("degradation_notes", ()),
            _cascade_note(signal.reason),
        )


def _no_evidence_note(step_id: str, detail: str) -> DegradationNote:
    """Disclose that a step's successful calls yielded no evidence, and why."""
    return DegradationNote(
        section=ReportSection.SOURCES,
        cause=f"step {step_id}: tool results could not be turned into evidence ({detail})",
        tried=("each result was read by its tool's extractor; every item was rejected",),
        impact="nothing from this step can be cited; the sections that needed it are less certain",
        user_suggestion="Re-run with a narrower request, or check the run's normalisation counts.",
        confidence_delta=0.0,
    )


def evidence_normalizer(rt: GraphRuntime) -> NodeFn:
    """Put the evidence the step's calls produced into the state (P27).

    The records themselves were made as each call completed (the collector is the executor's
    evidence sink), because the executor needs their ids to judge coverage. This node publishes
    them to the shared state and discloses a step whose successful calls produced none.
    """

    async def node(state: GraphState) -> Delta:
        collector = rt.collector
        step_id = state.get("current_step", "")
        if collector is None:
            return {
                "degradation_notes": (
                    _no_evidence_note(step_id or "-", "no evidence normaliser is configured"),
                )
            }
        delta: Delta = {
            "evidence": collector.evidence_for_step(step_id),
            "memory_hits": collector.memory_hits_for_step(step_id),
        }
        dry = [
            r
            for r in collector.reports_for_step(step_id)
            if r.handled and r.emitted + r.duplicates == 0 and r.rejections
        ]
        if dry:
            codes = sorted({x.code for r in dry for x in r.rejections})
            delta["degradation_notes"] = (_no_evidence_note(step_id, ", ".join(codes)),)
        return delta

    return node
