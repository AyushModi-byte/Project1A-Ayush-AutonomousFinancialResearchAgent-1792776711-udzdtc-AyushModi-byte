"""The deterministic default plan (P23; PRD §16, error handling).

When no valid model plan can be obtained (two repair passes spent, or the model layer is down), the
planner builds this one from ``config/planning.yaml``: the recipe for the query type, expanded once
per company, trimmed to what the report template actually renders, ending in the report step. It is
a real plan - the executor can run it - but it is generic, and the planner flags it as a fallback so
the report discloses that the plan was not model-tailored.

Nothing here depends on a model, a clock beyond the injected ``created_at``, or a tool call.
"""

from __future__ import annotations

from datetime import datetime

from agent.plan_config import PlanningConfig, RecipeStep
from agent.plan_models import PlanContext
from ara.models.enums import EntityKind
from ara.models.planning import PlanGap, PlanStep, ResearchPlan
from ara.models.primitives import EntityRef

__all__ = ["build_default_plan"]


def _wanted(recipe: RecipeStep, template_sections: set[str]) -> bool:
    """A step is wanted if it targets no section (support work) or one the template renders."""
    return not recipe.sections or any(s.value in template_sections for s in recipe.sections)


def _add_fillers(
    steps: list[PlanStep],
    expansion: dict[str, list[tuple[str | None, str]]],
    companies: list[EntityRef],
    ctx: PlanContext,
    config: PlanningConfig,
) -> list[PlanGap]:
    """Add a generic step for each required section no step produces; declare the rest as gaps."""
    composed = {s.value for s in config.report_composed}
    gaps: list[PlanGap] = []
    for section in ctx.template.required_sections:
        if section.value in composed or any(section.value in s.target_sections for s in steps):
            continue
        filler = config.fillers.get(section)
        if filler is None:
            gaps.append(
                PlanGap(section=section.value, reason="no research step produces this section")
            )
            continue
        subjects: list[EntityRef | None] = (
            list(companies) if filler.scope == "per_entity" else [None]
        )
        if filler.scope == "per_entity" and not companies:
            gaps.append(
                PlanGap(section=section.value, reason="no company is in scope for this section")
            )
            continue
        feeders = [
            s for s in steps if any(a.value in s.target_sections for a in filler.after_sections)
        ]
        for subject in subjects:
            same = [
                s
                for s in feeders
                if subject and subject.ticker and subject.ticker in s.subject_tickers
            ]
            steps.append(
                PlanStep(
                    step_id=f"s{len(steps) + 1}",
                    objective=filler.objective.format(company=subject.name)
                    if subject
                    else filler.objective,
                    tool_candidates=filler.tools,
                    expected_output=filler.expected,
                    depends_on=tuple(s.step_id for s in (same or feeders)),
                    success_criteria=filler.success,
                    priority=filler.priority,
                    est_calls=filler.calls,
                    target_sections=(section.value,),
                    tool_rationale=filler.rationale,
                    subject_tickers=(subject.ticker,) if subject and subject.ticker else (),
                )
            )
    return gaps


def build_default_plan(
    ctx: PlanContext,
    config: PlanningConfig,
    *,
    plan_id: str,
    created_at: datetime,
    version: int = 1,
) -> ResearchPlan:
    """Build the recipe-based plan for the context's query type and template."""
    profile = ctx.profile
    renders = {s.value for s in ctx.template.section_names}
    companies: list[EntityRef] = [e for e in ctx.scope_entities if e.kind is EntityKind.COMPANY][
        : config.max_entities
    ]
    recipes = [
        r
        for r in config.recipes[profile.query_type]
        if _wanted(r, renders) and not (r.without_companies and companies)
    ]
    expansion: dict[str, list[tuple[str | None, str]]] = {}
    steps: list[PlanStep] = []
    for recipe in recipes:
        subjects: list[EntityRef | None] = (
            list(companies) if recipe.scope == "per_entity" else [None]
        )
        for subject in subjects:
            step_id = f"s{len(steps) + 1}"
            key = (subject.cik or subject.name) if subject else None
            deps: list[str] = []
            for dep in recipe.after:
                targets = expansion.get(dep, [])
                same = [sid for k, sid in targets if k == key and key is not None]
                deps += same or [sid for _, sid in targets]
            steps.append(
                PlanStep(
                    step_id=step_id,
                    objective=recipe.objective.format(company=subject.name)
                    if subject
                    else recipe.objective,
                    tool_candidates=recipe.tools,
                    expected_output=recipe.expected,
                    depends_on=tuple(dict.fromkeys(deps)),
                    success_criteria=recipe.success,
                    priority=recipe.priority,
                    est_calls=recipe.calls,
                    target_sections=tuple(s.value for s in recipe.sections),
                    tool_rationale=recipe.rationale,
                    subject_tickers=(subject.ticker,) if subject and subject.ticker else (),
                )
            )
            expansion.setdefault(recipe.id, []).append((key, step_id))
    gaps = _add_fillers(steps, expansion, companies, ctx, config)
    composed = tuple(s.value for s in ctx.template.section_names if s in config.report_composed)
    steps.append(
        PlanStep(
            step_id="report",
            objective=(
                f"Compose the {ctx.template.title.lower()} report from the gathered evidence, "
                "with every required section present or disclosed as a gap"
            ),
            tool_candidates=(config.report_tool,),
            expected_output="The final report with citations, limitations and verification notes",
            depends_on=tuple(s.step_id for s in steps),
            success_criteria=(
                "Every required section is present or declared as a gap; every claim is cited"
            ),
            priority=1,
            est_calls=1,
            target_sections=composed,
        )
    )
    names = ", ".join(c.name for c in companies) or "no company"
    return ResearchPlan(
        plan_id=plan_id,
        version=version,
        steps=tuple(steps),
        created_at=created_at,
        rationale=(
            f"Default plan for a {profile.query_type.value} request ({names}), built from the "
            f"{ctx.template.id} template's recipe because no valid model plan was available; "
            "generic, not tailored to the wording of the request."
        ),
        est_total_calls=sum(s.est_calls for s in steps),
        gaps=tuple(gaps),
    )
