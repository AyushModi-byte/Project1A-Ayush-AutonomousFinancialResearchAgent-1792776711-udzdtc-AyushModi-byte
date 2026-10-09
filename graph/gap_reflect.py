"""The self-reflection pass of the gap checker (P26; PRD §57, source A7.2).

Once the plan's steps have all run, the run asks one more question - "is there anything cheap that
would make this report better?" - and may add a few steps. The model **proposes** gaps and extra
steps; **rules dispose**: a step is kept only if its section is a researchable section of the
template, its tool is one the section's producers list names, is registered with a closed circuit
and has not already succeeded for that section, and the call and step budgets can pay for it. A
rejected proposal is recorded with the reason, never silently dropped. With no model (or when the
model's call fails) the same rules run on the recorded weaknesses alone, and the result says
``method="rules"``. The pass runs at most once per run and its output is bounded by
``reflection.max_extra_steps``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import Field

from agent.plan_models import ToolCatalog
from agent.query_analyzer import StructuredLLM
from ara.errors import AraError
from ara.models.base import AraModel
from ara.models.planning import PlanStep
from graph.gap_config import ReflectionConfig
from graph.gap_prompts import REFLECTION_SYSTEM, render_reflection

__all__ = ["Reflection", "ReflectionDraft", "ReflectionInput", "reflect"]


class _Gap(AraModel):
    section: str = Field(max_length=60)
    issue: str = Field(max_length=300)


class _Proposal(AraModel):
    section: str = Field(max_length=60)
    tool: str = Field(max_length=64)
    objective: str = Field(max_length=300)
    rationale: str = Field(default="", max_length=300)


class ReflectionDraft(AraModel):
    """What the model returns."""

    gaps: tuple[_Gap, ...] = Field(default=(), max_length=10)
    extra_steps: tuple[_Proposal, ...] = Field(default=(), max_length=6)


class Reflection(AraModel):
    """What the pass concluded."""

    method: Literal["llm", "rules", "skipped"]
    gaps: dict[str, str] = Field(default_factory=dict)
    steps: tuple[PlanStep, ...] = ()
    rejected: tuple[str, ...] = ()
    skipped_because: str | None = None
    notes: tuple[str, ...] = ()
    tokens_used: int = Field(default=0, ge=0)


@dataclass(frozen=True, slots=True)
class ReflectionInput:
    """Everything the pass reads."""

    question: str
    today: str
    researchable: Sequence[str]
    """Template sections a research step can produce (required, not written by the report step)."""
    coverage: Mapping[str, str]
    """Section to coverage state value."""
    weak: Mapping[str, str]
    """Low-confidence section to why."""
    producers: Mapping[str, tuple[str, ...]]
    catalog: ToolCatalog
    used: Mapping[str, frozenset[str]]
    """Section to the tools that already succeeded for it."""
    calls_left: int | None
    steps_left: int | None
    tickers: tuple[str, ...] = ()
    notes: list[str] = field(default_factory=list)


def _available(inp: ReflectionInput, section: str) -> tuple[str, ...]:
    return tuple(
        t
        for t in inp.producers.get(section, ())
        if inp.catalog.usable(t) and t not in inp.used.get(section, frozenset())
    )


def _skip(config: ReflectionConfig, inp: ReflectionInput) -> str | None:
    if not config.enabled:
        return "reflection is disabled in config/gap.yaml"
    if config.max_extra_steps == 0:
        return "no extra steps are allowed"
    if inp.calls_left is not None and inp.calls_left < max(1, config.min_calls_remaining):
        return f"only {inp.calls_left} logical calls remain"
    if inp.steps_left is not None and inp.steps_left < max(1, config.min_steps_remaining):
        return f"only {inp.steps_left} steps remain"
    return None


def _step(
    inp: ReflectionInput, n: int, section: str, tool: str, objective: str, why: str
) -> PlanStep:
    others = tuple(t for t in _available(inp, section) if t != tool)
    return PlanStep(
        step_id=f"refl{n}_{section}"[:40],
        objective=objective[:500],
        tool_candidates=(tool, *others)[:3],
        expected_output=f"Additional evidence for the {section} section"[:500],
        success_criteria=f"New, sourced evidence for {section}, or the gap stays disclosed"[:500],
        priority=3,
        est_calls=1,
        target_sections=(section,),
        tool_rationale=(why or "chosen by the self-reflection pass")[:300],
        subject_tickers=inp.tickers,
    )


def _dispose(
    inp: ReflectionInput, config: ReflectionConfig, proposals: Sequence[_Proposal]
) -> tuple[tuple[PlanStep, ...], list[str]]:
    """Keep the proposals the rules allow; return them with a reason for each one dropped."""
    steps: list[PlanStep] = []
    rejected: list[str] = []
    cap = config.max_extra_steps
    for limit in (inp.steps_left, inp.calls_left):
        if limit is not None:
            cap = min(cap, limit)
    taken: set[tuple[str, str]] = set()
    for p in proposals:
        why: str | None = None
        if p.section not in inp.researchable:
            why = f"{p.section!r} is not a section a research step can produce"
        elif p.tool not in _available(inp, p.section):
            why = f"{p.tool} is not an available producer for {p.section}"
        elif (p.section, p.tool) in taken:
            why = f"{p.tool} for {p.section} was already proposed"
        elif len(steps) >= cap:
            why = f"the extra-step cap ({cap}) is reached"
        if why is not None:
            rejected.append(f"{p.section}/{p.tool}: {why}")
            continue
        taken.add((p.section, p.tool))
        steps.append(_step(inp, len(steps) + 1, p.section, p.tool, p.objective, p.rationale))
    return tuple(steps), rejected


def _rule_proposals(inp: ReflectionInput) -> tuple[list[_Proposal], dict[str, str]]:
    """The model-free pass: every weak or uncovered section with an unused producer."""
    gaps: dict[str, str] = {}
    proposals: list[_Proposal] = []
    for section in inp.researchable:
        state = inp.coverage.get(section, "")
        if state == "complete" and section not in inp.weak:
            continue
        issue = inp.weak.get(section) or f"the section is {state or 'not covered'}"
        gaps[section] = issue
        options = _available(inp, section)
        if options:
            proposals.append(
                _Proposal(
                    section=section,
                    tool=options[0],
                    objective=f"Strengthen the {section} section: {issue}",
                    rationale="rules: an unused producer exists for a weak or missing section",
                )
            )
    return proposals, gaps


def _render(inp: ReflectionInput, config: ReflectionConfig) -> str:
    lines = [
        f"- {s}: {inp.coverage.get(s, 'unknown')}; "
        f"{('weak - ' + inp.weak[s]) if s in inp.weak else 'no weakness recorded'}; "
        f"tools used: {', '.join(sorted(inp.used.get(s, ()))) or 'none'}"
        for s in inp.researchable
    ]
    tools = [f"- {s}: {', '.join(_available(inp, s)) or '(none)'}" for s in inp.researchable]
    return render_reflection(
        today=inp.today,
        question=inp.question[:500],
        sections="\n".join(lines),
        tools="\n".join(tools),
        max_steps=config.max_extra_steps,
        calls_left=inp.calls_left if inp.calls_left is not None else 0,
        steps_left=inp.steps_left if inp.steps_left is not None else 0,
    )


async def reflect(
    inp: ReflectionInput, config: ReflectionConfig, llm: StructuredLLM | None
) -> Reflection:
    """Run the self-reflection pass once; a model failure falls back to the rules, never raises."""
    skip = _skip(config, inp)
    if skip is not None:
        return Reflection(method="skipped", skipped_because=skip)
    if llm is not None:
        try:
            result = await llm.generate_model(
                "reason",
                _render(inp, config),
                ReflectionDraft,
                system=REFLECTION_SYSTEM,
                max_output_tokens=config.max_output_tokens,
            )
        except AraError as exc:
            inp.notes.append(f"the reflection model failed ({exc.message[:120]}); rules were used")
        else:
            draft = result.value
            steps, rejected = _dispose(inp, config, draft.extra_steps)
            return Reflection(
                method="llm",
                gaps={g.section: g.issue for g in draft.gaps if g.section in inp.researchable},
                steps=steps,
                rejected=tuple(rejected),
                tokens_used=result.usage.billed_tokens,
            )
    proposals, gaps = _rule_proposals(inp)
    steps, rejected = _dispose(inp, config, proposals)
    return Reflection(
        method="rules",
        gaps=gaps,
        steps=steps,
        rejected=tuple(rejected),
        notes=tuple(inp.notes),
    )
