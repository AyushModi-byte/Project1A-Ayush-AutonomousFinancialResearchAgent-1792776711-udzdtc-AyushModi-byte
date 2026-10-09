"""Running a whole plan's research steps (P24; PRD §17, §54, §57).

The plan-level loop around :meth:`~agent.core.StepExecutor.run_step`: steps run in plan order; a
step whose dependency failed is **skipped with the reason disclosed**, not run on missing inputs;
a replan request or an exhausted budget ends the run cleanly with the reason; and the run stops
**before the report step**, which is the reporter's, once the coverage checklist is computed.

The pieces the LangGraph nodes also need (P25) are public: :func:`dependency_block`,
:func:`skipped_run` and :func:`coverage_report`, so the graph and :func:`run_plan` apply one rule.

Failures never abort the run: a failed step is recorded and the run continues with what it can do
(graceful degradation, PRD §54), so the checklist can say which sections are satisfied and which are
disclosed gaps.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING

from agent.exec_models import ExecEvent, ExecEventKind, ExecutionReport, StepRun
from agent.guards import CoverageChecklist, CoverageReport
from ara.models.enums import StepStatus
from ara.models.planning import PlanStep, ResearchPlan

if TYPE_CHECKING:
    from agent.core import StepExecutor

__all__ = ["coverage_report", "dependency_block", "run_plan", "skipped_run"]

_NOT_RUN = (None, StepStatus.PENDING)


def dependency_block(step: PlanStep, status: Mapping[str, StepStatus]) -> str | None:
    """Return why ``step`` must not run (a dependency failed or was skipped), else ``None``."""
    bad = [d for d in step.depends_on if status.get(d) in (StepStatus.FAILED, StepStatus.SKIPPED)]
    return f"dependency {', '.join(bad)} did not complete" if bad else None


def skipped_run(step: PlanStep, why: str) -> StepRun:
    """Return the record of a step skipped without running, with the reason disclosed."""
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
        why = dependency_block(step, current)
        if why is not None:
            runs.append(skipped_run(step, why))
            current[step.step_id] = StepStatus.SKIPPED
            continue
        run = await executor.run_step(step)
        runs.append(run)
        current[step.step_id] = run.status
        if run.replan_requested:
            replan_reason, stopped = run.replan_reason, step.step_id
            executor.call_guard.reset_blocked()
            break
        if run.budget_exhausted:
            exhausted, stopped = True, step.step_id
            executor.mark_degraded()
            break
    return ExecutionReport(
        runs=tuple(runs),
        step_status=current,
        coverage=coverage_report(
            plan, required_sections, composed, cfg.report_tool, current, runs=runs
        ),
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


def coverage_report(
    plan: ResearchPlan,
    required_sections: Sequence[str],
    composed: Sequence[str],
    report_tool: str,
    status: Mapping[str, StepStatus],
    *,
    runs: Sequence[StepRun],
) -> CoverageReport:
    """Return the PRD §57 checklist for ``plan`` given the step statuses and what the runs observed.

    A step is *evidenced* when it observed something; a failed or skipped step closes its section as
    a disclosed gap only when its run states a reason.
    """
    evidenced = {r.step_id: r.observations > 0 for r in runs}
    disclosed: dict[str, str] = {}
    for run in runs:
        if run.status is StepStatus.FAILED:
            disclosed[run.step_id] = run.error.message if run.error else "the step failed"
        elif run.status is StepStatus.SKIPPED and run.events:
            disclosed[run.step_id] = run.events[0].detail
    checklist = CoverageChecklist(plan, required_sections, composed, report_tool=report_tool)
    return checklist.report(status, evidenced=evidenced, disclosed=disclosed)
