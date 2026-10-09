"""Running a whole plan's research steps (P24; PRD §17, §54, §57).

The plan-level loop around :meth:`~agent.core.StepExecutor.run_step`: steps run in plan order; a
step
whose dependency failed is **skipped with the reason disclosed**, not run on missing inputs; a
replan request or an exhausted budget ends the run cleanly with the reason; and the run stops
**before the report step**, which is the reporter's, once the coverage checklist is computed.

Failures never abort the run: a failed step is recorded and the run continues with what it can do
(graceful degradation, PRD §54), so the checklist can say which sections are satisfied and which are
disclosed gaps.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from agent.exec_models import ExecEvent, ExecEventKind, ExecutionReport, StepRun
from agent.guards import CoverageChecklist
from ara.models.enums import StepStatus
from ara.models.planning import PlanStep, ResearchPlan

if TYPE_CHECKING:
    from agent.core import StepExecutor

__all__ = ["run_plan"]

_NOT_RUN = (None, StepStatus.PENDING)


def _skipped(step: PlanStep, why: str) -> StepRun:
    return StepRun(
        step_id=step.step_id,
        status=StepStatus.SKIPPED,
        iterations=0,
        events=(ExecEvent(kind=ExecEventKind.DEPENDENCY_FAILED, detail=why),),
    )


async def run_plan(
    executor: StepExecutor,
    plan: ResearchPlan,
    *,
    required_sections: Sequence[str],
    composed: Sequence[str] = (),
    status: Mapping[str, StepStatus] | None = None,
) -> ExecutionReport:
    """Run the plan's research steps in order and report coverage.

    Args:
        executor: The step executor.
        plan: The plan; its steps are in dependency order.
        required_sections: The template's required sections, for the coverage checklist.
        composed: Sections the report step writes itself (not on the checklist).
        status: Step statuses so far (a resume or a replan); only pending steps are run.
    """
    cfg = executor.config
    current: dict[str, StepStatus] = {s.step_id: StepStatus.PENDING for s in plan.steps}
    current.update(status or {})
    runs: list[StepRun] = []
    evidenced: dict[str, bool] = {}
    disclosed: dict[str, str] = {}
    stopped: str | None = None
    replan_reason: str | None = None
    exhausted = False
    for step in plan.steps:
        if step.tool_candidates[0] == cfg.report_tool:
            stopped = step.step_id
            break
        if current.get(step.step_id) not in _NOT_RUN:
            continue
        executed = sum(1 for r in runs if r.status is not StepStatus.SKIPPED)
        if executor.budget_guard.steps_left(executed) == 0:
            exhausted, stopped = True, step.step_id
            break
        bad = [
            d for d in step.depends_on if current.get(d) in (StepStatus.FAILED, StepStatus.SKIPPED)
        ]
        if bad:
            why = f"dependency {', '.join(bad)} did not complete"
            runs.append(_skipped(step, why))
            current[step.step_id] = StepStatus.SKIPPED
            disclosed[step.step_id] = why
            continue
        run = await executor.run_step(step)
        runs.append(run)
        current[step.step_id] = run.status
        evidenced[step.step_id] = run.observations > 0
        if run.status is StepStatus.FAILED:
            disclosed[step.step_id] = run.error.message if run.error else "the step failed"
        if run.replan_requested:
            replan_reason, stopped = run.replan_reason, step.step_id
            executor.call_guard.reset_blocked()
            break
        if run.budget_exhausted:
            exhausted, stopped = True, step.step_id
            executor.mark_degraded()
            break
    checklist = CoverageChecklist(plan, required_sections, composed, report_tool=cfg.report_tool)
    return ExecutionReport(
        runs=tuple(runs),
        step_status=current,
        coverage=checklist.report(current, evidenced=evidenced, disclosed=disclosed),
        replan_requested=replan_reason is not None,
        replan_reason=replan_reason,
        budget_exhausted=exhausted,
        stopped_before=stopped,
        calls_made=sum(len(r.calls) for r in runs),
        duplicates_blocked=sum(
            1 for r in runs for e in r.events if e.kind is ExecEventKind.DUPLICATE_CALL
        ),
        substitutions=sum(len(r.substitutions) for r in runs),
    )
