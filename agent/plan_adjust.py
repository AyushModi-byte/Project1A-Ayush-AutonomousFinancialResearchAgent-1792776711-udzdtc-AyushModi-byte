"""Deterministic adjustments applied to every plan, whoever wrote it (P23; PRD §15, §20).

A model's plan is a proposal; these functions make it respect facts the model cannot be trusted to
remember: which tools an edge-case policy has excluded (a private company has no SEC filings), what
episodic memory learned about tool order (PRD §20 heuristic 6), which circuits are open, and that a
fast-moving subject needs a recheck before the report (FR-010). They are applied identically to a
model plan and to the default plan, so the two cannot disagree about policy.
"""

from __future__ import annotations

from collections.abc import Sequence

from agent.edge_models import PolicyEffects
from agent.plan_config import PlanningConfig
from agent.plan_models import PlanContext, PlanFlag, PlanFlagCode
from agent.plan_validator import is_report_step
from ara.models.enums import ReportSection
from ara.models.planning import PlanStep
from memory.episodic_hints import order_candidates
from memory.episodic_models import RankedHint

__all__ = ["apply_breakers", "apply_hints", "apply_policy", "ensure_recheck"]


def apply_policy(
    steps: Sequence[PlanStep], effects: Sequence[PolicyEffects], config: PlanningConfig
) -> tuple[list[PlanStep], list[PlanFlag], dict[str, str]]:
    """Remove excluded tools, put preferred ones first, drop steps left with no tool.

    Returns:
        The steps, the flags, and the sections that lost their producers with the reason, so the
        caller can declare them as gaps instead of failing validation.
    """
    excluded = {t for e in effects for t in e.exclude_tools}
    preferred = [t for e in effects for t in e.prefer_tools]
    flags: list[PlanFlag] = []
    lost: dict[str, str] = {}
    out: list[PlanStep] = []
    dropped: set[str] = set()
    for step in steps:
        if is_report_step(step, config):
            out.append(step)
            continue
        kept = tuple(t for t in step.tool_candidates if t not in excluded)
        if not kept:
            dropped.add(step.step_id)
            flags.append(
                PlanFlag(
                    code=PlanFlagCode.STEP_DROPPED,
                    detail=f"{step.step_id} dropped: every tool it could use is excluded by policy "
                    f"({', '.join(sorted(set(step.tool_candidates) & excluded))})",
                )
            )
            for section in step.target_sections:
                lost.setdefault(
                    section,
                    f"its only sources are excluded by policy ({', '.join(sorted(excluded))})",
                )
            continue
        ordered = tuple(sorted(kept, key=lambda t: (t not in preferred, kept.index(t))))
        removed = set(step.tool_candidates) - set(kept)
        if ordered != step.tool_candidates:
            flags.append(
                PlanFlag(
                    code=PlanFlagCode.TOOL_EXCLUDED,
                    detail=f"{step.step_id}: "
                    + (f"removed {', '.join(sorted(removed))}; " if removed else "")
                    + f"candidates now {', '.join(ordered)}",
                )
            )
        out.append(step.model_copy(update={"tool_candidates": ordered}))
    out = [
        s.model_copy(update={"depends_on": tuple(d for d in s.depends_on if d not in dropped)})
        for s in out
    ]
    return out, flags, lost


def apply_hints(
    steps: Sequence[PlanStep], hints: Sequence[RankedHint], config: PlanningConfig
) -> tuple[list[PlanStep], list[PlanFlag]]:
    """Reorder each step's candidates by episodic hints (prefer-early first, avoid-first last)."""
    if not hints:
        return list(steps), []
    out: list[PlanStep] = []
    flags: list[PlanFlag] = []
    for step in steps:
        if is_report_step(step, config):
            out.append(step)
            continue
        ordered = order_candidates(step.tool_candidates, hints)
        if ordered.order != step.tool_candidates:
            flags.append(
                PlanFlag(
                    code=PlanFlagCode.HINTS_APPLIED,
                    detail=f"{step.step_id}: {', '.join(step.tool_candidates)} -> "
                    f"{', '.join(ordered.order)} "
                    f"(hints {', '.join(ordered.applied_hint_ids)})",
                )
            )
            step = step.model_copy(update={"tool_candidates": ordered.order})
        out.append(step)
    return out, flags


def apply_breakers(
    steps: Sequence[PlanStep], ctx: PlanContext, config: PlanningConfig
) -> tuple[list[PlanStep], list[PlanFlag]]:
    """Move tools that cannot be called right now (open circuit, disabled) behind those that can."""
    out: list[PlanStep] = []
    flags: list[PlanFlag] = []
    for step in steps:
        if is_report_step(step, config):
            out.append(step)
            continue
        cands = step.tool_candidates
        ordered = tuple(sorted(cands, key=lambda t: (not ctx.catalog.usable(t), cands.index(t))))
        if ordered != cands:
            flags.append(
                PlanFlag(
                    code=PlanFlagCode.TOOL_DEMOTED,
                    detail=f"{step.step_id}: {', '.join(cands)} -> {', '.join(ordered)} "
                    "(a tool is unavailable or its circuit is open)",
                )
            )
            step = step.model_copy(update={"tool_candidates": ordered})
        out.append(step)
    return out, flags


def ensure_recheck(
    steps: Sequence[PlanStep], effects: Sequence[PolicyEffects], config: PlanningConfig
) -> tuple[list[PlanStep], list[PlanFlag]]:
    """Add a recheck step before the report when the subject is fast-moving (FR-010)."""
    tools = next((e.recheck_tools for e in effects if e.recheck_tools), ())
    if not tools or any(s.step_id == "recheck" for s in steps):
        return list(steps), []
    report = [s for s in steps if is_report_step(s, config)]
    research = [s for s in steps if not is_report_step(s, config)]
    if not report or not research:
        return list(steps), []
    recheck = PlanStep(
        step_id="recheck",
        objective=(
            "Recheck news and web sources just before the report is finalised, so "
            "time-sensitive facts are current"
        ),
        tool_candidates=tools,
        expected_output="Any developments since the first pass, with dates",
        depends_on=tuple(s.step_id for s in research),
        success_criteria=(
            "News and web searches repeated; changes since the first pass recorded or none found"
        ),
        priority=2,
        est_calls=2,
        target_sections=(ReportSection.KEY_DEVELOPMENTS.value,),
        tool_rationale="FR-010: a fast-moving subject must be rechecked near the end of the run",
    )
    last = report[-1]
    updated = [
        s.model_copy(update={"depends_on": (*s.depends_on, "recheck")}) if s is last else s
        for s in steps
    ]
    insert_at = updated.index(next(s for s in updated if s.step_id == last.step_id))
    updated.insert(insert_at, recheck)
    return updated, [
        PlanFlag(
            code=PlanFlagCode.RECHECK_ADDED,
            detail="a recheck step was added before the report (rapid-change policy)",
        )
    ]
