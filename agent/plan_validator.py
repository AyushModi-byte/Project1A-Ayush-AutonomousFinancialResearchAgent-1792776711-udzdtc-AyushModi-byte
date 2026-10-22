"""Plan validation, PRD §20 lint and budget pruning (P23; PRD §16, §20, ADR-007).

A plan is validated before anything runs. Checks fall in three tiers:

* **errors** make a plan unusable and are fed back to the model for repair: a malformed step, a
  cycle, a tool that does not exist or cannot be called, a plan over the call budget, a required
  report section nobody produces and nobody declared a gap, a memory claim no recalled record
  supports, an exact duplicate step, a missing report step;
* **warnings** are the PRD §20 anti-patterns (web search for numbers a structured tool supplies,
  no independent verification, web over-reliance, a single ratio where full statements are
  needed, ignored memory, too few fallbacks) and near-duplicates. They are reported and fed to the
  AB-3 judge, not repaired, because a human analyst might do the same with a reason;
* **pruning** (:func:`fit_budget`) is the remedy for an over-budget plan: the least important steps
  go first (priority 5 before 1), a step that is the only producer of a required section goes
  last, and any section left with no producer becomes a *declared gap*, so a smaller plan is
  disclosed and never silently incomplete.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime

from pydantic import ValidationError

from agent.plan_config import PlanningConfig
from agent.plan_memory import SubstitutionPolicyView, supporting_hits
from agent.plan_models import (
    IssueCode,
    PlanContext,
    PlanDraft,
    PrunedStep,
    ValidationIssue,
    ValidationReport,
)
from ara.models.enums import EntityKind, ReportSection
from ara.models.planning import PlanGap, PlanStep, ResearchPlan

__all__ = ["build_plan", "covered_sections", "fit_budget", "is_report_step", "validate_plan"]

_WORD = re.compile(r"[a-z0-9]+")


def _issue(
    code: IssueCode, message: str, step_id: str | None = None, *, error: bool = True
) -> ValidationIssue:
    return ValidationIssue(
        code=code, severity="error" if error else "warning", message=message[:500], step_id=step_id
    )


def is_report_step(step: PlanStep, config: PlanningConfig) -> bool:
    """Return True for the step that composes the report."""
    return step.tool_candidates[0] == config.report_tool


# ---------------------------------------------------------------------------- building
def build_plan(
    draft: PlanDraft, *, plan_id: str, created_at: datetime, version: int = 1
) -> tuple[ResearchPlan | None, ValidationReport]:
    """Turn a model draft into a :class:`ResearchPlan`, reporting structural faults as issues.

    The :class:`ResearchPlan` model itself rejects a cycle or an unknown dependency by raising;
    here each fault becomes an issue naming the step, so it can be sent back for repair.
    """
    issues: list[ValidationIssue] = []
    if not draft.steps:
        return None, ValidationReport(issues=(_issue(IssueCode.NO_STEPS, "the plan has no steps"),))
    ids = [s.step_id for s in draft.steps]
    seen: dict[str, int] = {}
    for index, step in enumerate(draft.steps):
        if step.step_id in seen:
            issues.append(
                _issue(
                    IssueCode.DUPLICATE_ID, f"step id {step.step_id!r} is used twice", step.step_id
                )
            )
        seen.setdefault(step.step_id, index)
    for index, step in enumerate(draft.steps):
        for dep in step.depends_on:
            if dep == step.step_id:
                issues.append(
                    _issue(
                        IssueCode.SELF_DEPENDENCY, "a step cannot depend on itself", step.step_id
                    )
                )
            elif dep not in seen:
                issues.append(
                    _issue(
                        IssueCode.UNKNOWN_DEPENDENCY,
                        f"depends on {dep!r}, which is not a step",
                        step.step_id,
                    )
                )
            elif seen[dep] >= index:
                issues.append(
                    _issue(
                        IssueCode.DEPENDENCY_ORDER,
                        f"depends on {dep!r}, which is not earlier in the plan "
                        "(a cycle or a wrong order)",
                        step.step_id,
                    )
                )
    steps: list[PlanStep] = []
    for step in draft.steps:
        try:
            steps.append(
                PlanStep(
                    step_id=step.step_id,
                    objective=step.objective,
                    tool_candidates=step.tool_candidates,
                    expected_output=step.expected_output,
                    depends_on=step.depends_on,
                    success_criteria=step.success_criteria,
                    priority=step.priority,
                    est_calls=step.est_calls,
                    satisfiable_from_memory=step.satisfiable_from_memory,
                    memory_rationale=step.memory_rationale,
                    target_sections=step.target_sections,
                    tool_rationale=step.tool_rationale,
                    subject_tickers=step.subject_tickers,
                )
            )
        except ValidationError as exc:
            for err in exc.errors():
                where = ".".join(str(p) for p in err["loc"])
                issues.append(
                    _issue(IssueCode.SCHEMA, f"{where or 'step'}: {err['msg']}", step.step_id)
                )
    if issues or len(steps) != len(draft.steps) or len(set(ids)) != len(ids):
        return None, ValidationReport(issues=tuple(issues))
    try:
        plan = ResearchPlan(
            plan_id=plan_id,
            version=version,
            steps=tuple(steps),
            created_at=created_at,
            rationale=draft.rationale or "no rationale given",
            est_total_calls=sum(s.est_calls for s in steps),
            gaps=draft.gaps,
        )
    except ValidationError as exc:
        return None, ValidationReport(
            issues=tuple(_issue(IssueCode.SCHEMA, e["msg"]) for e in exc.errors())
        )
    return plan, ValidationReport()


# ---------------------------------------------------------------------------- coverage
def covered_sections(plan: ResearchPlan, config: PlanningConfig) -> set[str]:
    """Return the sections some step produces with a tool that can produce them.

    Report-composed sections count as covered when a report step exists.
    """
    covered: set[str] = set()
    if any(is_report_step(s, config) for s in plan.steps):
        covered |= {s.value for s in config.report_composed}
    for step in plan.steps:
        for section in step.target_sections:
            producers = (
                config.section_producers.get(ReportSection(section))
                if _is_section(section)
                else None
            )
            if producers and set(step.tool_candidates) & set(producers):
                covered.add(section)
    return covered


def _is_section(name: str) -> bool:
    return name in {s.value for s in ReportSection}


# ---------------------------------------------------------------------------- validation
def _tokens(text: str) -> frozenset[str]:
    return frozenset(_WORD.findall(text.lower()))


def _similarity(a: str, b: str) -> float:
    left, right = _tokens(a), _tokens(b)
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def validate_plan(
    plan: ResearchPlan,
    ctx: PlanContext,
    config: PlanningConfig,
    substitution: SubstitutionPolicyView,
    *,
    done: frozenset[str] = frozenset(),
) -> ValidationReport:
    """Validate a plan against the registry, the budget, the template and memory.

    Args:
        plan: A structurally valid plan (see :func:`build_plan`).
        ctx: The planning context (catalog, budget, template, memory hits).
        config: Section producers and lint thresholds.
        substitution: Which tools memory may replace, and the confidence a record needs.
        done: Steps already executed (a replan): their calls are spent and not counted again.
    """
    issues: list[ValidationIssue] = []
    issues += _check_tools(plan, ctx, done)
    issues += _check_budget(plan, ctx, done)
    issues += _check_report_and_coverage(plan, ctx, config)
    issues += _check_memory(plan, ctx, substitution)
    issues += _check_duplicates(plan, config)
    issues += _lint(plan, ctx, config, substitution)
    return ValidationReport(issues=tuple(issues))


def _check_tools(
    plan: ResearchPlan, ctx: PlanContext, done: frozenset[str] = frozenset()
) -> list[ValidationIssue]:
    out: list[ValidationIssue] = []
    for step in plan.steps:
        if step.step_id in done:
            continue  # already run: what its tools are now no longer matters
        unknown = [t for t in step.tool_candidates if not ctx.catalog.knows(t)]
        for tool in unknown:
            out.append(
                _issue(
                    IssueCode.UNKNOWN_TOOL, f"{tool!r} is not a tool in the registry", step.step_id
                )
            )
        known = [t for t in step.tool_candidates if ctx.catalog.knows(t)]
        available = [t for t in known if ctx.catalog.tools[t].available]
        for tool in set(known) - set(available):
            out.append(
                _issue(
                    IssueCode.UNAVAILABLE_TOOL,
                    f"{tool!r} is disabled, locked or not registered",
                    step.step_id,
                    error=False,
                )
            )
        if known and not available:
            out.append(
                _issue(
                    IssueCode.NO_USABLE_TOOL,
                    "none of the candidate tools can be called",
                    step.step_id,
                )
            )
        elif available and not any(ctx.catalog.usable(t) for t in available):
            out.append(
                _issue(
                    IssueCode.UNAVAILABLE_TOOL,
                    "every candidate's circuit is open right now",
                    step.step_id,
                    error=False,
                )
            )
    return out


def _call_limit(ctx: PlanContext) -> int:
    return int(ctx.budget.calls_remaining * ctx.budget_multiplier)


def _plan_calls(steps: Sequence[PlanStep], done: frozenset[str] = frozenset()) -> int:
    """Calls still to make: a step memory can answer is free (ADR-076), a done step is spent."""
    return sum(
        s.est_calls for s in steps if not s.satisfiable_from_memory and s.step_id not in done
    )


def _check_budget(
    plan: ResearchPlan, ctx: PlanContext, done: frozenset[str]
) -> list[ValidationIssue]:
    out: list[ValidationIssue] = []
    calls, limit = _plan_calls(plan.steps, done), _call_limit(ctx)
    if calls > limit:
        out.append(
            _issue(
                IssueCode.BUDGET_CALLS,
                f"the plan expects {calls} logical calls but {limit} remain (ADR-007); "
                "reduce est_calls, drop low-priority steps or let memory answer more",
            )
        )
    if len(plan.steps) > ctx.budget.max_steps:
        out.append(
            _issue(
                IssueCode.BUDGET_STEPS,
                f"the plan has {len(plan.steps)} steps; the limit is {ctx.budget.max_steps}",
            )
        )
    return out


def _check_entity_coverage(
    plan: ResearchPlan, ctx: PlanContext, config: PlanningConfig
) -> list[ValidationIssue]:
    """Require financial-analysis steps that each cover a few companies at most.

    One step that names six banks gets three iterations for all of them, so only the first gets
    figures; the remedy is a step per company (or per pair), which the template plan already is.
    A company with no step is only a warning: the token fit may have dropped it on purpose, and the
    pruning record then says so.
    """
    rule = config.entity_coverage
    companies = [e for e in ctx.scope_entities if e.kind is EntityKind.COMPANY and e.ticker]
    if ctx.template.id not in rule.templates or len(companies) < 2:
        return []
    financial = [
        s
        for s in plan.steps
        if ReportSection.FINANCIAL_ANALYSIS.value in s.target_sections
        and not s.step_id.startswith(rule.exempt_prefixes)
    ]
    out: list[ValidationIssue] = []
    for step in financial:
        if len(step.subject_tickers) > rule.max_companies_per_step:
            out.append(
                _issue(
                    IssueCode.ENTITY_UNCOVERED,
                    f"is about {len(step.subject_tickers)} companies; give each company its own "
                    f"step (at most {rule.max_companies_per_step} per step)",
                    step.step_id,
                )
            )
    focused = {
        t
        for s in financial
        if len(s.subject_tickers) <= rule.max_companies_per_step
        for t in s.subject_tickers
    }
    missing = [e for e in companies if e.ticker not in focused]
    if missing:
        names = ", ".join(f"{e.name} ({e.ticker})" for e in missing)
        out.append(
            _issue(
                IssueCode.ENTITY_UNCOVERED,
                f"no financial-analysis step names {names} in subject_tickers; every company in "
                "scope needs a step of its own",
                error=False,
            )
        )
    return out


def _check_report_and_coverage(
    plan: ResearchPlan, ctx: PlanContext, config: PlanningConfig
) -> list[ValidationIssue]:
    out: list[ValidationIssue] = []
    report_steps = [s for s in plan.steps if is_report_step(s, config)]
    if not report_steps:
        out.append(
            _issue(
                IssueCode.NO_REPORT_STEP, f"no step uses {config.report_tool} to compose the report"
            )
        )
    elif plan.steps[-1] is not report_steps[-1]:
        out.append(
            _issue(
                IssueCode.REPORT_NOT_LAST,
                "the report step must be the last step",
                report_steps[-1].step_id,
            )
        )
    covered = covered_sections(plan, config)
    declared = {g.section for g in plan.gaps}
    for step in plan.steps:
        for section in step.target_sections:
            producers = (
                config.section_producers.get(ReportSection(section))
                if _is_section(section)
                else None
            )
            if producers is not None and not set(step.tool_candidates) & set(producers):
                out.append(
                    _issue(
                        IssueCode.SECTION_UNPRODUCIBLE,
                        f"targets {section!r} but none of its tools can produce it "
                        f"({', '.join(producers)})",
                        step.step_id,
                        error=False,
                    )
                )
    out.extend(_check_entity_coverage(plan, ctx, config))
    for section in ctx.template.required_sections:
        if section.value not in covered and section.value not in declared:
            out.append(
                _issue(
                    IssueCode.SECTION_UNCOVERED,
                    f"required section {section.value!r} of template {ctx.template.id!r} has no "
                    "producing step and is not declared as a gap",
                )
            )
    return out


def _check_memory(
    plan: ResearchPlan, ctx: PlanContext, substitution: SubstitutionPolicyView
) -> list[ValidationIssue]:
    out: list[ValidationIssue] = []
    for step in plan.steps:
        if not step.satisfiable_from_memory:
            continue
        if step.tool_candidates[0] not in substitution.tools:
            out.append(
                _issue(
                    IssueCode.MEMORY_NOT_SUBSTITUTABLE,
                    f"memory cannot replace {step.tool_candidates[0]!r} "
                    f"(only {', '.join(sorted(substitution.tools))} can be answered from memory)",
                    step.step_id,
                )
            )
            continue
        support = supporting_hits(step, ctx.memory_hits, substitution)
        cited = any(h.record_id in (step.memory_rationale or "") for h in support)
        if not support or not cited:
            out.append(
                _issue(
                    IssueCode.MEMORY_UNSUPPORTED,
                    "claims memory can answer it, but "
                    + (
                        "no recalled record qualifies"
                        if not support
                        else "the rationale cites none of them"
                    ),
                    step.step_id,
                )
            )
    return out


def _check_duplicates(plan: ResearchPlan, config: PlanningConfig) -> list[ValidationIssue]:
    out: list[ValidationIssue] = []
    for i, a in enumerate(plan.steps):
        for b in plan.steps[i + 1 :]:
            if a.tool_candidates[0] != b.tool_candidates[0] or is_report_step(a, config):
                continue
            same_subject = set(a.subject_tickers) == set(b.subject_tickers)
            sim = _similarity(a.objective, b.objective)
            if same_subject and _tokens(a.objective) == _tokens(b.objective):
                out.append(
                    _issue(
                        IssueCode.DUPLICATE_STEP,
                        f"repeats step {a.step_id} (same tool, subject and objective)",
                        b.step_id,
                    )
                )
            elif same_subject and sim >= config.lint.near_duplicate_similarity:
                out.append(
                    _issue(
                        IssueCode.NEAR_DUPLICATE,
                        f"is {sim:.0%} similar to step {a.step_id} with the same primary tool",
                        b.step_id,
                        error=False,
                    )
                )
    return out


def _lint(
    plan: ResearchPlan,
    ctx: PlanContext,
    config: PlanningConfig,
    substitution: SubstitutionPolicyView,
) -> list[ValidationIssue]:
    """The PRD §20 anti-patterns as warnings."""
    lint = config.lint
    out: list[ValidationIssue] = []
    research = [s for s in plan.steps if not is_report_step(s, config)]
    numeric = [
        s
        for s in research
        if any(
            k in f"{s.objective} {s.expected_output}".lower()
            for k in lint.structured_numeric_keywords
        )
    ]
    for step in numeric:
        primary = step.tool_candidates[0]
        if primary in lint.web_tools and not step.tool_rationale:
            alt = next((t for t in lint.structured_tools if ctx.catalog.usable(t)), None)
            out.append(
                _issue(
                    IssueCode.WEB_FOR_STRUCTURED,
                    "uses web search first for numeric data"
                    + (f" although {alt} is available" if alt else "")
                    + "; prefer the structured tool or give a tool_rationale",
                    step.step_id,
                    error=False,
                )
            )
    if numeric and not any(
        set(s.tool_candidates[:1]) & set(lint.verification_tools) for s in research
    ):
        out.append(
            _issue(
                IssueCode.NO_VERIFICATION,
                "numeric claims are planned but no step verifies them with an independent source",
                error=False,
            )
        )
    if research:
        share = sum(1 for s in research if s.tool_candidates[0] in lint.web_tools) / len(research)
        if share > lint.web_overreliance_share:
            out.append(
                _issue(
                    IssueCode.WEB_OVERRELIANCE,
                    f"{share:.0%} of research steps lead with web search "
                    f"(limit {lint.web_overreliance_share:.0%})",
                    error=False,
                )
            )
    for step in research:
        text = f"{step.objective} {step.expected_output}".lower()
        if step.tool_candidates[0] in lint.structured_tools and any(
            p in text for p in lint.single_metric_phrases
        ):
            out.append(
                _issue(
                    IssueCode.WRONG_GRANULARITY,
                    "fetches a single metric; retrieve the full statements once",
                    step.step_id,
                    error=False,
                )
            )
        if (
            not step.satisfiable_from_memory
            and step.tool_candidates[0] in substitution.tools
            and supporting_hits(step, ctx.memory_hits, substitution)
        ):
            out.append(
                _issue(
                    IssueCode.IGNORED_MEMORY,
                    "memory holds a qualifying record but the step does not use it",
                    step.step_id,
                    error=False,
                )
            )
        local = step.tool_candidates[0] in {
            "calculation_engine",
            "vector_db_search",
            "vector_db_store",
        }
        distinct = {t for t in step.tool_candidates if ctx.catalog.usable(t)}
        if not local and len(distinct) < lint.min_candidates:
            out.append(
                _issue(
                    IssueCode.FEW_CANDIDATES,
                    f"has {len(distinct)} usable tool(s); list a primary and at least "
                    f"{lint.min_candidates - 1} fallback",
                    step.step_id,
                    error=False,
                )
            )
    return out


# ---------------------------------------------------------------------------- budget pruning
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
    limit = _call_limit(ctx)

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
        return (
            _plan_calls(steps, done) > limit or len(steps) > ctx.budget.max_steps or over_tokens()
        )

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
                if _plan_calls(steps, done) > limit:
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
