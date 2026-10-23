"""Budget pruning for a research plan (P23; split out of ``plan_validator`` in P57).

An over-budget plan is repaired by removing its least important steps, never the report step, and a
step that is the only producer of a required section goes last. Whatever is removed is listed, and
a required section left without a producer is added to the plan's ``gaps`` so the shortfall is
disclosed. The validator (:mod:`agent.plan_validator`) says whether a plan fits; this makes it fit.
fit.
"""

from __future__ import annotations

from collections.abc import Sequence

from agent.plan_config import PlanningConfig
from agent.plan_models import PlanContext, PrunedStep
from agent.plan_validator import call_limit, covered_sections, is_report_step, plan_calls
from ara.models.planning import PlanGap, PlanStep, ResearchPlan

__all__ = ["fit_budget"]


def fit_budget(
    plan: ResearchPlan,
    ctx: PlanContext,
    config: PlanningConfig,
    *,
    done: frozenset[str] = frozenset(),
) -> tuple[ResearchPlan, tuple[PrunedStep, ...]]:
    """Remove the least important steps until the plan fits the call and step budgets.

    The report step is never removed. A step that is the only producer of a required section is
    removed last, and any required section left without a producer is added to ``gaps`` so the
    shortfall is disclosed. A removed step takes its dependents with it (they cannot run), except
    the report step, which just loses the edge. Steps in ``done`` are never removed and cost
    nothing (a replan keeps what has already run).
    """
    steps = list(plan.steps)
    pruned: list[PrunedStep] = []
    limit = call_limit(ctx)

    def over_tokens() -> bool:
        remaining = ctx.budget.tokens_remaining
        if remaining is None:
            return False
        est = config.token_estimate
        running = [
            s
            for s in steps
            if not is_report_step(s, config)
            and s.step_id not in done
            and not s.satisfiable_from_memory
            and not set(s.tool_candidates) <= set(est.free_tools)
        ]
        return est.overhead + est.per_step * len(running) > remaining

    def over() -> bool:
        return plan_calls(steps, done) > limit or len(steps) > ctx.budget.max_steps or over_tokens()

    while over():
        candidates = [s for s in steps if not is_report_step(s, config) and s.step_id not in done]
        if not candidates:
            break
        protected = _sole_producers(steps, ctx, config)
        pool = [s for s in candidates if s.step_id not in protected] or candidates
        victim = max(pool, key=lambda s: (s.priority, steps.index(s)))
        doomed = {victim.step_id}
        grew = True
        while grew:
            grew = False
            for s in steps:
                if (
                    s.step_id not in doomed
                    and not is_report_step(s, config)
                    and doomed & set(s.depends_on)
                ):
                    doomed.add(s.step_id)
                    grew = True
        for s in steps:
            if s.step_id in doomed:
                if plan_calls(steps, done) > limit:
                    why = "over the call budget"
                elif len(steps) > ctx.budget.max_steps:
                    why = "over the step limit"
                else:
                    why = "over the token budget"
                note = "" if s.step_id == victim.step_id else f" (depended on {victim.step_id})"
                pruned.append(
                    PrunedStep(
                        step_id=s.step_id,
                        reason=f"lowest priority {why}{note}",
                        est_calls=s.est_calls,
                        objective=s.objective,
                    )
                )
        steps = [
            s.model_copy(update={"depends_on": tuple(d for d in s.depends_on if d not in doomed)})
            for s in steps
            if s.step_id not in doomed
        ]
    if not pruned:
        return plan, ()
    trimmed = plan.model_copy(update={"steps": tuple(steps)})
    covered = covered_sections(trimmed, config)
    declared = {g.section for g in plan.gaps}
    removed_ids = ", ".join(p.step_id for p in pruned)
    new_gaps = tuple(
        PlanGap(
            section=s.value, reason=f"its steps were removed to fit the call budget ({removed_ids})"
        )
        for s in ctx.template.required_sections
        if s.value not in covered and s.value not in declared
    )
    rebuilt = ResearchPlan(
        plan_id=plan.plan_id,
        version=plan.version,
        steps=tuple(steps),
        created_at=plan.created_at,
        rationale=plan.rationale,
        est_total_calls=sum(s.est_calls for s in steps),
        gaps=(*plan.gaps, *new_gaps),
    )
    return rebuilt, tuple(pruned)


def _sole_producers(
    steps: Sequence[PlanStep], ctx: PlanContext, config: PlanningConfig
) -> set[str]:
    """Step ids that are the only producer of some required (non-composed) section."""
    composed = {s.value for s in config.report_composed}
    protected: set[str] = set()
    for section in ctx.template.required_sections:
        if section.value in composed:
            continue
        producers = [
            s.step_id
            for s in steps
            if section.value in s.target_sections
            and set(s.tool_candidates) & set(config.section_producers.get(section, ()))
        ]
        if len(producers) == 1:
            protected.add(producers[0])
    return protected
