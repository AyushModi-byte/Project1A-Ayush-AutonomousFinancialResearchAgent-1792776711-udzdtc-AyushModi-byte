"""Plan-quality self-check: the data behind the AB-3 rubric (P23; PRD §62).

AB-3 is "whether the agent's initial plan covers all necessary research steps and whether plan
revisions are reasonable", assessed qualitatively (source A5.2). A judge needs facts to be
qualitative about, not a number invented here, so this module gathers them: how much of the
template the plan covers (or declares as a gap), how many steps have a fallback, how much memory
is used, which PRD §20 anti-patterns fired, whether the plan was repaired or fell back to the
default, and the reasons for each revision. It scores nothing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from agent.plan_config import PlanningConfig
from agent.plan_models import PlanContext, PlanQuality, ValidationReport
from agent.plan_validator import covered_sections, is_report_step
from ara.models.planning import PlanRevision, ResearchPlan

__all__ = ["assess_plan"]


def assess_plan(
    plan: ResearchPlan,
    report: ValidationReport,
    ctx: PlanContext,
    config: PlanningConfig,
    *,
    method: str,
    repairs: int,
    history: Sequence[PlanRevision] = (),
) -> PlanQuality:
    """Summarise a plan for the AB-3 judge.

    Args:
        plan: The plan assessed.
        report: Its validation report (errors and lint warnings).
        ctx: The planning context.
        config: Planning policy.
        method: How the plan was produced (``llm``, ``llm_repaired`` or ``default``).
        repairs: Repair passes used.
        history: Revisions made so far, oldest first.
    """
    required = [s.value for s in ctx.template.required_sections]
    covered = covered_sections(plan, config)
    declared = {g.section for g in plan.gaps}
    covered_required = sum(1 for s in required if s in covered)
    accounted = sum(1 for s in required if s in covered or s in declared)
    research = [s for s in plan.steps if not is_report_step(s, config)]
    with_fallback = sum(
        1 for s in research if len({t for t in s.tool_candidates if ctx.catalog.usable(t)}) >= 2
    )
    calls = sum(s.est_calls for s in plan.steps if not s.satisfiable_from_memory)
    budget = int(ctx.budget.calls_remaining * ctx.budget_multiplier)
    return PlanQuality(
        required_sections=len(required),
        covered_sections=covered_required,
        declared_gaps=sum(1 for s in required if s in declared and s not in covered),
        section_coverage=round(accounted / len(required), 3) if required else 1.0,
        steps=len(plan.steps),
        steps_with_fallback=with_fallback,
        memory_satisfiable_steps=sum(1 for s in plan.steps if s.satisfiable_from_memory),
        verification_steps=sum(
            1 for s in research if s.tool_candidates[0] in config.lint.verification_tools
        ),
        est_calls=calls,
        call_budget=budget,
        budget_utilisation=round(calls / budget, 3) if budget else 0.0,
        lint_warnings=dict(Counter(i.code.value for i in report.warnings)),
        errors=len(report.errors),
        method=method,
        repairs=repairs,
        revisions=len(history),
        revision_reasons=tuple(r.reason for r in history),
    )
