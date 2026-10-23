"""The planner: validated, memory-aware research plans (P23; PRD §16, §20, FR-001, AB-3).

Flow, for :meth:`Planner.plan`:

1. The model is asked for a :class:`~agent.plan_models.PlanDraft` from the planning context
   (request profile, assumptions, memory, episodic hints, tool availability and circuit states,
   budget, the template's required sections).
2. The draft becomes a :class:`~ara.models.planning.ResearchPlan` (structural faults are issues),
   then **deterministic adjustments** are applied whoever wrote it: edge-case policy exclusions,
   episodic tool ordering, open circuits demoted, memory marking from real recalled records, a
   recheck step for fast-moving subjects. The plan is then pruned to the call budget by priority.
3. The validator runs. Errors go back to the model for **up to two repair passes**; if the plan
   is still invalid, or the model layer is down, the **default plan** is built from
   ``config/planning.yaml`` and the result says so (``method="default"``, a flag).
4. :func:`~agent.plan_quality.assess_plan` gathers the AB-3 rubric data.

:meth:`Planner.replan` revises a plan mid-run, preserving every step that has already run.

The planner makes no tool call. It plans; the executor (P24) runs.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agent.plan_adjust import apply_breakers, apply_hints, apply_policy, ensure_recheck
from agent.plan_config import PlanningConfig
from agent.plan_default import build_default_plan
from agent.plan_fit import fit_budget
from agent.plan_memory import mark_memory
from agent.plan_models import (
    PlanContext,
    PlanDelta,
    PlanDraft,
    PlanFlag,
    PlanFlagCode,
    PlanResult,
    PrunedStep,
    ReplanResult,
    ToolCatalog,
    ValidationReport,
)
from agent.plan_quality import assess_plan
from agent.plan_validator import (
    build_plan,
    covered_sections,
    is_report_step,
    validate_plan,
)
from agent.prompts import (
    PLANNER_SYSTEM,
    PLANNER_VERSION,
    render_planner,
    render_planner_repair,
)
from agent.query_analyzer import StructuredLLM, response_problems
from ara.budget import TaskBudget
from ara.clock import Clock, SystemClock
from ara.errors import LLMError, LLMResponseError, PlanningError
from ara.ids import content_hash
from ara.models.enums import StepStatus, ToolStatus
from ara.models.planning import PlanGap, PlanRevision, PlanStep, ResearchPlan
from ara.models.state import ResearchState
from memory.recall_policy import SubstitutionPolicy
from tools.peer_config import load_segment_mapping

__all__ = ["Planner", "render_context"]

_REPAIR_PASSES = 2
_FROZEN = frozenset(
    {StepStatus.DONE, StepStatus.SATISFIED_BY_MEMORY, StepStatus.SKIPPED, StepStatus.IN_PROGRESS}
)


def render_context(ctx: PlanContext, config: PlanningConfig, *, today: str) -> str:
    """Return the context as compact JSON for the planning prompt (data, not instructions)."""
    profile = ctx.profile
    excluded = sorted({t for e in ctx.policy for t in e.exclude_tools})
    recheck = sorted({t for e in ctx.policy for t in e.recheck_tools})
    payload = {
        "today": today,
        "request": ctx.request.query,
        "format": ctx.request.output_format.value,
        "query_type": profile.query_type.value,
        "complexity": profile.complexity,
        "ambiguity": profile.ambiguity,
        "entities": [
            {"name": e.name, "kind": e.kind.value, "ticker": e.ticker} for e in ctx.scope_entities
        ],
        "timeframe": profile.timeframe_note,
        "metric_focus": list(profile.metric_focus),
        "assumptions": [{"dimension": a.dimension, "chosen": a.chosen} for a in ctx.assumptions],
        "template": {
            "id": ctx.template.id,
            "required_sections": [s.value for s in ctx.template.required_sections],
            "written_by_the_report_step": [s.value for s in config.report_composed],
            "producing_tools": {k.value: list(v) for k, v in config.section_producers.items()},
        },
        "tools": [
            {
                "name": t.name,
                "available": t.available,
                "circuit": t.breaker.value,
                "fallbacks": list(t.fallbacks),
            }
            for t in ctx.catalog.tools.values()
        ],
        "memory": [
            {
                "record_id": h.record_id,
                "ticker": h.ticker,
                "source_type": h.source_type.value if h.source_type else None,
                "verified": h.verified,
                "stale": h.stale,
                "age_days": round(h.age_days),
            }
            for h in ctx.memory_hits[:15]
        ],
        "episodic_hints": [h.hint.text for h in ctx.hints],
        "budget": {
            "logical_calls_remaining": int(ctx.budget.calls_remaining * ctx.budget_multiplier),
            "max_steps": ctx.budget.max_steps,
        },
        "policy": {"excluded_tools": excluded, "recheck_before_report": recheck},
        "segment_groups": {
            name: [f"{m.ticker}: {m.segment}" for m in group.members]
            for name, group in load_segment_mapping().groups.items()
        },
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


@dataclass(slots=True)
class _Attempt:
    """What one run of :meth:`Planner.plan` accumulated."""

    flags: list[PlanFlag]
    pruned: list[PrunedStep]
    tokens: int = 0
    provider: str | None = None
    model: str | None = None


def _registered(catalog: ToolCatalog, name: str) -> bool:
    """Return True when ``name`` is wired in this run (an open circuit is demoted, not removed)."""
    info = catalog.tools.get(name)
    return info is not None and info.available


class Planner:
    """Produces and revises research plans.

    Args:
        llm: Structured-output client, or None to always use the default plan.
        config: Planning policy.
        recall_policy: Which tools memory may replace (``recall.yaml`` ``substitution``).
        clock: Injected time source.
        budget: Optional task budget; model tokens are charged to it (TD-025).
    """

    def __init__(
        self,
        *,
        llm: StructuredLLM | None,
        config: PlanningConfig,
        recall_policy: SubstitutionPolicy,
        clock: Clock | None = None,
        budget: TaskBudget | None = None,
    ) -> None:
        self._llm = llm
        self._cfg = config
        self._recall = recall_policy
        self._clock = clock or SystemClock()
        self._budget = budget

    # ------------------------------------------------------------------ plan
    async def plan(self, ctx: PlanContext) -> PlanResult:
        """Produce a validated plan for ``ctx``.

        Never raises for a model failure or an invalid model plan: those are repairs and then the
        default plan, flagged. A configuration error still propagates.
        """
        now = self._clock.now()
        plan_id = (
            f"plan-{content_hash(ctx.request.query + ctx.request.received_at.isoformat())[:10]}"
        )
        run = _Attempt(flags=[], pruned=[])
        plan: ResearchPlan | None = None
        report = ValidationReport()
        repairs = 0
        method = "default"

        if self._llm is not None and not self._tokens_spent():
            context = render_context(ctx, self._cfg, today=now.date().isoformat())
            problems = ""
            for attempt in range(_REPAIR_PASSES + 1):
                repairs = attempt
                prompt = (
                    render_planner(context=context, today=now.date().isoformat())
                    if attempt == 0
                    else render_planner_repair(
                        context=context, today=now.date().isoformat(), problems=problems
                    )
                )
                try:
                    result = await self._llm.generate_model(
                        "reason", prompt, PlanDraft, system=PLANNER_SYSTEM
                    )
                except LLMResponseError as exc:
                    problems = f"- [schema] {response_problems(exc)}"
                    continue
                except LLMError as exc:
                    run.flags.append(
                        PlanFlag(
                            code=PlanFlagCode.DEFAULT_PLAN,
                            detail=f"the model layer failed: {exc.message}",
                        )
                    )
                    break
                run.tokens += result.usage.billed_tokens
                if self._budget is not None:
                    self._budget.add_tokens(result.usage.billed_tokens)
                run.provider, run.model = result.provider, result.model
                built, build_report = build_plan(result.value, plan_id=plan_id, created_at=now)
                if built is None:
                    problems = build_report.feedback()
                    continue
                candidate, flags, pruned = self._finish(built, ctx)
                cand_report = validate_plan(candidate, ctx, self._cfg, self._recall)
                if cand_report.ok:
                    plan, report, method = (
                        candidate,
                        cand_report,
                        "llm" if attempt == 0 else "llm_repaired",
                    )
                    run.flags += flags
                    run.pruned += pruned
                    if attempt:
                        run.flags.append(
                            PlanFlag(
                                code=PlanFlagCode.LLM_REPAIRED,
                                detail=f"valid after {attempt} repair pass(es)",
                            )
                        )
                    break
                problems = cand_report.feedback()
            else:
                run.flags.append(
                    PlanFlag(
                        code=PlanFlagCode.DEFAULT_PLAN,
                        detail=f"no valid model plan after {_REPAIR_PASSES} repair passes; "
                        f"last problems: {problems[:300]}",
                    )
                )
        elif self._llm is not None:
            run.flags.append(
                PlanFlag(code=PlanFlagCode.DEFAULT_PLAN, detail="the task token allowance is spent")
            )

        if plan is None:
            default = build_default_plan(ctx, self._cfg, plan_id=plan_id, created_at=now)
            plan, flags, pruned = self._finish(default, ctx)
            report = validate_plan(plan, ctx, self._cfg, self._recall)
            run.flags += flags
            run.pruned += pruned
            if self._llm is None:
                run.flags.append(
                    PlanFlag(
                        code=PlanFlagCode.DEFAULT_PLAN,
                        detail="no model was configured; planned from the template recipe",
                    )
                )
            method = "default"

        quality = assess_plan(plan, report, ctx, self._cfg, method=method, repairs=repairs)
        return PlanResult(
            plan=plan,
            report=report,
            method=method,  # type: ignore[arg-type]
            repairs=repairs,
            template_id=ctx.template.id,
            flags=tuple(run.flags),
            pruned=tuple(run.pruned),
            quality=quality,
            provider=run.provider,
            model=run.model,
            tokens_used=run.tokens,
            prompt_version=PLANNER_VERSION,
        )

    def _tokens_spent(self) -> bool:
        return self._budget is not None and self._budget.budgets.tokens_remaining == 0

    # ------------------------------------------------------------------ adjustments
    def _finish(
        self, plan: ResearchPlan, ctx: PlanContext, *, done: frozenset[str] = frozenset()
    ) -> tuple[ResearchPlan, list[PlanFlag], list[PrunedStep]]:
        """Apply the deterministic adjustments, declare policy-caused gaps, and fit the budget."""
        steps, flags, lost = apply_policy(plan.steps, ctx.policy, self._cfg)
        steps, f2 = apply_hints(steps, ctx.hints, self._cfg)
        steps, f3 = apply_breakers(steps, ctx, self._cfg)
        steps, f4 = mark_memory(steps, ctx.memory_hits, self._recall)
        steps, f5 = ensure_recheck(steps, ctx.policy, self._cfg)
        gaps = list(plan.gaps)
        declared = {g.section for g in gaps}
        for section, why in lost.items():
            if section not in declared and any(
                s.value == section for s in ctx.template.required_sections
            ):
                gaps.append(PlanGap(section=section, reason=why))
                flags.append(
                    PlanFlag(
                        code=PlanFlagCode.SECTION_GAP, detail=f"{section} declared as a gap: {why}"
                    )
                )
        rebuilt = ResearchPlan(
            plan_id=plan.plan_id,
            version=plan.version,
            steps=tuple(steps),
            created_at=plan.created_at,
            rationale=plan.rationale,
            est_total_calls=sum(s.est_calls for s in steps),
            gaps=tuple(gaps),
        )
        fitted, pruned = fit_budget(rebuilt, ctx, self._cfg, done=done)
        extra: list[PlanFlag] = []
        if pruned:
            extra.append(
                PlanFlag(
                    code=PlanFlagCode.BUDGET_PRUNED,
                    detail="pruned to fit the budget: "
                    + "; ".join(
                        f"{p.step_id} ({p.objective[:70]})" if p.objective else p.step_id
                        for p in pruned
                    ),
                )
            )
            extra += [
                PlanFlag(
                    code=PlanFlagCode.SECTION_GAP,
                    detail=f"{g.section} declared as a gap: {g.reason}",
                )
                for g in fitted.gaps
                if g.section not in declared and g.section not in lost
            ]
        return fitted, [*flags, *f2, *f3, *f4, *f5, *extra], list(pruned)

    # ------------------------------------------------------------------ validate
    def validate(
        self, plan: ResearchPlan, ctx: PlanContext, *, done: frozenset[str] = frozenset()
    ) -> ValidationReport:
        """Validate ``plan`` against ``ctx`` with this planner's policy (the validator node)."""
        return validate_plan(plan, ctx, self._cfg, self._recall, done=done)

    # ------------------------------------------------------------------ replan
    def replan(
        self,
        state: ResearchState,
        ctx: PlanContext,
        *,
        reason: str,
        trigger: str,
        add_steps: Sequence[PlanStep] = (),
        drop: Sequence[str] = (),
    ) -> ReplanResult:
        """Revise the plan in ``state``, preserving every step that has already run.

        Steps whose status is done, satisfied by memory, skipped or in progress are kept exactly,
        in the same order. A pending or failed step loses the tools that already failed for it
        (read from ``state['tool_calls']``) and any tool that is not registered, and is removed if
        none remains (kept unchanged, as history, when a finished step depends on it); ``drop``
        removes steps on request; ``add_steps`` are inserted before the report step. Policy, hints,
        circuit states, memory and the *remaining* call budget are then re-applied.

        Raises:
            PlanningError: ``state`` holds no plan, or the revision altered a completed step (a
                planner bug, not a bad plan).
        """
        old = state.get("plan")
        if old is None:
            raise PlanningError("there is no plan to revise", context={"trigger": trigger})
        status: Mapping[str, StepStatus] = state.get("step_status", {})
        frozen = frozenset(sid for sid, st in status.items() if st in _FROZEN)
        done = frozenset(
            sid for sid, st in status.items() if st in _FROZEN and st is not StepStatus.IN_PROGRESS
        )
        failed: dict[str, set[str]] = {}
        for call in state.get("tool_calls", ()):
            if call.step_id and call.result.status is ToolStatus.ERROR:
                failed.setdefault(call.step_id, set()).add(call.tool)

        # A finished step may depend on one that failed: that one is history and cannot be removed.
        held = {d for s in old.steps if s.step_id in frozen for d in s.depends_on}
        exhausted: set[str] = set()
        kept: list[PlanStep] = []
        removed: list[str] = []
        changed: list[str] = []
        lost: dict[str, str] = {}
        for step in old.steps:
            if step.step_id in frozen or is_report_step(step, self._cfg):
                kept.append(step)
            elif step.step_id in drop:
                removed.append(step.step_id)
            else:
                tried = failed.get(step.step_id, set())
                left = tuple(
                    t
                    for t in step.tool_candidates
                    if t not in tried and _registered(ctx.catalog, t)
                )
                if not left:
                    if step.step_id in held:
                        kept.append(step)
                        exhausted.add(step.step_id)
                    else:
                        removed.append(step.step_id)
                    gone = sorted(set(step.tool_candidates) - tried)
                    for section in step.target_sections:
                        lost.setdefault(
                            section,
                            f"no usable tool is left for {step.step_id} (failed: "
                            f"{', '.join(sorted(tried)) or 'none'}; unavailable: "
                            f"{', '.join(gone) or 'none'})",
                        )
                elif left != step.tool_candidates:
                    kept.append(step.model_copy(update={"tool_candidates": left}))
                    changed.append(step.step_id)
                else:
                    kept.append(step)
        frozen, done = frozen | exhausted, done | exhausted
        added = [s.step_id for s in add_steps]
        report_at = next((i for i, s in enumerate(kept) if is_report_step(s, self._cfg)), len(kept))
        kept[report_at:report_at] = list(add_steps)
        survivors = {s.step_id for s in kept}
        kept = [
            s.model_copy(update={"depends_on": tuple(d for d in s.depends_on if d in survivors)})
            if (s.step_id not in frozen and set(s.depends_on) - survivors)
            else s
            for s in kept
        ]
        if added:
            kept = [
                s.model_copy(update={"depends_on": (*s.depends_on, *added)})
                if is_report_step(s, self._cfg)
                else s
                for s in kept
            ]
        gaps = list(old.gaps)
        for section, why in lost.items():
            if any(s.value == section for s in ctx.template.required_sections) and section not in {
                g.section for g in gaps
            }:
                gaps.append(PlanGap(section=section, reason=why))
        now = self._clock.now()
        draft = ResearchPlan(
            plan_id=old.plan_id,
            version=old.version + 1,
            steps=tuple(kept),
            created_at=now,
            rationale=f"Revision {old.version + 1} of {old.plan_id}: {reason}"[:2000],
            est_total_calls=sum(s.est_calls for s in kept),
            gaps=tuple(gaps),
        )
        # A step can keep a tool that no longer produces its section (producer unregistered):
        # the section is then declared a gap rather than leaving the revised plan invalid.
        covered = covered_sections(draft, self._cfg)
        declared = {g.section for g in draft.gaps}
        orphaned = [
            PlanGap(
                section=s.value,
                reason="no tool left in the plan can produce this section (its producing tools "
                "are unavailable or already failed)",
            )
            for s in ctx.template.required_sections
            if s.value not in covered and s.value not in declared
        ]
        if orphaned:
            draft = draft.model_copy(update={"gaps": (*draft.gaps, *orphaned)})
        new, flags, pruned = self._finish_replan(draft, ctx, frozen, done)
        self._assert_preserved(old, new, frozen)
        before = {s.step_id: s for s in old.steps}
        after = {s.step_id: s for s in new.steps}
        pruned_ids = {p.step_id for p in pruned}
        revision = PlanRevision(
            version=new.version,
            reason=reason[:1000],
            trigger=trigger[:120],
            revised_at=now,
            steps_added=tuple(sid for sid in after if sid not in before),
            steps_removed=tuple(
                dict.fromkeys([*removed, *pruned_ids, *(sid for sid in before if sid not in after)])
            ),
            steps_changed=tuple(
                sid for sid in after if sid in before and after[sid] != before[sid]
            ),
        )
        report = validate_plan(new, ctx, self._cfg, self._recall, done=done)
        return ReplanResult(
            plan=new,
            revision=revision,
            delta=PlanDelta(
                kept=tuple(sid for sid in before if sid in done),
                added=revision.steps_added,
                removed=revision.steps_removed,
                changed=revision.steps_changed,
            ),
            report=report,
            flags=tuple(flags),
            pruned=tuple(pruned),
        )

    def _finish_replan(
        self, plan: ResearchPlan, ctx: PlanContext, frozen: frozenset[str], done: frozenset[str]
    ) -> tuple[ResearchPlan, list[PlanFlag], list[PrunedStep]]:
        """Re-apply the adjustments to the steps that have not started; leave frozen steps alone."""
        movable = [s for s in plan.steps if s.step_id not in frozen]
        fixed = {s.step_id: s for s in plan.steps if s.step_id in frozen}
        steps, flags, lost = apply_policy(movable, ctx.policy, self._cfg)
        steps, f2 = apply_hints(steps, ctx.hints, self._cfg)
        steps, f3 = apply_breakers(steps, ctx, self._cfg)
        steps, f4 = mark_memory(steps, ctx.memory_hits, self._recall)
        merged: list[PlanStep] = []
        by_id = {s.step_id: s for s in steps}
        for s in plan.steps:
            if s.step_id in fixed:
                merged.append(fixed[s.step_id])
            elif s.step_id in by_id:
                merged.append(by_id[s.step_id])
        gaps = list(plan.gaps)
        for section, why in lost.items():
            if any(x.value == section for x in ctx.template.required_sections) and section not in {
                g.section for g in gaps
            }:
                gaps.append(PlanGap(section=section, reason=why))
        rebuilt = plan.model_copy(
            update={
                "steps": tuple(merged),
                "gaps": tuple(gaps),
                "est_total_calls": sum(s.est_calls for s in merged),
            }
        )
        fitted, pruned = fit_budget(rebuilt, ctx, self._cfg, done=done)
        extra = (
            [
                PlanFlag(
                    code=PlanFlagCode.BUDGET_PRUNED,
                    detail="pruned to fit the remaining budget: "
                    + ", ".join(p.step_id for p in pruned),
                )
            ]
            if pruned
            else []
        )
        return fitted, [*flags, *f2, *f3, *f4, *extra], list(pruned)

    @staticmethod
    def _assert_preserved(old: ResearchPlan, new: ResearchPlan, frozen: frozenset[str]) -> None:
        """Every frozen step must survive unchanged and in the same relative order."""
        before = [s for s in old.steps if s.step_id in frozen]
        after = [s for s in new.steps if s.step_id in frozen]
        if before != after:
            raise PlanningError(
                "a replan altered or reordered a step that had already run",
                context={"frozen": sorted(frozen)},
            )
