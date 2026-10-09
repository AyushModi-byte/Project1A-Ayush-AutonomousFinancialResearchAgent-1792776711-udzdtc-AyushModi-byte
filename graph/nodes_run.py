"""Nodes of the research loop: step selector, executor and gap checker (P25; Blueprint §2).

The loop is ``step_selector -> executor -> evidence_normalizer -> gap_checker -> (step_selector |
planner | synthesizer)``. Blueprint §2 draws ``tool_runner`` and ``memory_write_incremental`` inside
the loop; in this implementation they are the executor's own micro-loop (P24: every tool call goes
through :class:`~tools.executor.ToolExecutor`, and memory is consulted before it), so there is no
separate node to wire (ADR-083).
"""

from __future__ import annotations

from agent.exec_models import ExecEventKind, StepRun
from agent.exec_plan import dependency_block, skipped_run
from ara.models.enums import StepStatus
from graph.gap import check_gaps, stopped_early
from graph.instrument import Delta, NodeFn
from graph.progress import next_step, steps_executed
from graph.runtime import GraphRuntime
from graph.state import GraphState, need

__all__ = ["executor", "gap_checker", "step_selector"]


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
        run = await rt.executor.run_step(step)
        delta: Delta = {
            "step_status": {step_id: run.status},
            "step_runs": {step_id: run},
            "tool_calls": run.calls,
            "errors": (run.error,) if run.error else (),
            "call_fingerprints": frozenset(c.args_fingerprint for c in run.calls),
        }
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


def gap_checker(rt: GraphRuntime) -> NodeFn:
    """Check coverage and decide: next step, replan, or synthesize (PRD §57, ERR-005)."""
    report_tool = rt.executor.config.report_tool
    composed = [s.value for s in rt.planning_config.report_composed]

    async def node(state: GraphState) -> Delta:
        plan, ctx = need(state, "plan"), need(state, "plan_context")
        decision = check_gaps(
            plan=plan,
            required=[s.value for s in ctx.template.required_sections],
            composed=composed,
            report_tool=report_tool,
            status=state.get("step_status", {}),
            runs=list(state.get("step_runs", {}).values()),
            calls=state.get("tool_calls", ()),
            last=state.get("step_runs", {}).get(state.get("current_step", "")),
            replans=state.get("replans", 0),
            routing=rt.graph_config.routing,
            budget_reason=rt.executor.budget_guard.check(),
            steps_left=rt.executor.budget_guard.steps_left(steps_executed(state)),
            already_degraded=state.get("degrade_reason"),
        )
        delta: Delta = {
            "coverage_report": decision.report,
            "coverage": decision.coverage,
            "replan_reason": decision.replan_reason,
        }
        if decision.degrade_reason:
            rt.executor.mark_degraded()
            delta["degrade_reason"] = decision.degrade_reason
        if decision.notes:
            delta["degradation_notes"] = decision.notes
        return delta

    return node
