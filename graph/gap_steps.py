"""From change signals to plan steps (P26; PRD §57).

A signal (:mod:`graph.gap_signals`) says the plan may rest on a stale picture. The response is a
**step**, built from ``config/gap.yaml`` ``responses``: confirm a restated figure against the latest
filing, re-establish the reportable segments, profile a company the research discovered. Rules
decide whether the step can exist: the tool must be a producer of the section, registered and not
circuit-open; the plan may not already hold a step for that response; and a run adds at most
``max_new_entities`` discovered companies. When no step can be built the cue is *disclosed*, not
dropped, so the report says a possible change was seen and not investigated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agent.plan_models import ToolCatalog
from ara.models.enums import ReportSection
from ara.models.planning import PlanStep, ResearchPlan
from ara.models.report import DegradationNote
from graph.gap_config import GapConfig, ResponseConfig
from graph.gap_signals import ChangeSignal

__all__ = ["SignalResponse", "respond_to_signals"]


@dataclass(frozen=True, slots=True)
class SignalResponse:
    """What the gap checker does about the new signals."""

    steps: tuple[PlanStep, ...]
    notes: tuple[DegradationNote, ...]
    handled: frozenset[str]
    reasons: tuple[str, ...]
    """One clause per signal acted on, strongest first; the replan reason is built from them."""


_ORDER = {"segment_change": 0, "restatement": 1, "new_entity": 2}


def _build(
    step_id: str,
    cfg: ResponseConfig,
    tools: tuple[str, ...],
    company: str,
    cue: str,
    tickers: tuple[str, ...],
) -> PlanStep:
    fmt = {"company": company, "cue": cue}
    return PlanStep(
        step_id=step_id[:40],
        objective=cfg.objective.format(**fmt)[:500],
        tool_candidates=tools[:3],
        expected_output=cfg.expected[:500],
        success_criteria=cfg.success.format(**fmt)[:500],
        priority=cfg.priority,
        est_calls=1,
        target_sections=(cfg.section,),
        tool_rationale=f"added because the research surfaced: {cue}"[:300],
        subject_tickers=tickers,
    )


def _undone(signal: ChangeSignal, why: str) -> DegradationNote:
    return DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause=f"{signal.kind.replace('_', ' ')} cue in {signal.tool} ({signal.cue!r}): {why}"[:500],
        tried=("the gap checker looked for a registered, available tool to investigate it",),
        impact="the report may rest on figures or a company structure that changed; "
        "this was seen and not investigated",
        user_suggestion="Check the latest filing for this change before relying on the section.",
    )


def respond_to_signals(
    signals: Sequence[ChangeSignal],
    *,
    handled: frozenset[str],
    plan: ResearchPlan,
    catalog: ToolCatalog,
    producers: Mapping[str, tuple[str, ...]],
    config: GapConfig,
    subject: str,
    tickers: tuple[str, ...],
) -> SignalResponse:
    """Turn the signals not yet acted on into steps, disclosures and a replan reason.

    Args:
        signals: Every signal detected so far.
        handled: Keys of signals already acted on.
        plan: The current plan (a step id already in it is not added again).
        catalog: Tool availability and circuit state.
        producers: Section to the tools that can produce it.
        config: Responses and bounds.
        subject: The company the request is about, for the objective text.
        tickers: Tickers the added steps are about.
    """
    fresh = sorted(
        (s for s in signals if s.key not in handled), key=lambda s: _ORDER.get(s.kind, 9)
    )
    have = {s.step_id for s in plan.steps}
    new_entities = sum(1 for sid in have if sid.startswith("sig_entity_"))
    steps: list[PlanStep] = []
    notes: list[DegradationNote] = []
    reasons: list[str] = []
    done: set[str] = set()
    for signal in fresh:
        done.add(signal.key)
        cfg = getattr(config.responses, signal.kind)
        if signal.kind == "new_entity":
            ref = signal.entity
            if ref is None or ref.ticker is None:
                continue
            step_id = f"sig_entity_{ref.ticker.lower()}"
            company = f"{ref.name} ({ref.ticker})"
            if new_entities >= config.signals.max_new_entities and step_id not in have:
                notes.append(
                    _undone(signal, "the per-run limit on discovered companies was reached")
                )
                continue
            sub: tuple[str, ...] = (ref.ticker,)
        else:
            step_id = f"sig_{signal.kind}"
            company, sub = subject, tickers
        if step_id in have or any(s.step_id == step_id for s in steps):
            continue
        allowed = producers.get(cfg.section, ())
        tools = tuple(t for t in cfg.tools if t in allowed and catalog.usable(t))
        if not tools:
            notes.append(_undone(signal, "no suitable tool is available"))
            continue
        steps.append(_build(step_id, cfg, tools, company, signal.cue, sub))
        new_entities += signal.kind == "new_entity"
        reasons.append(f"{signal.kind.replace('_', ' ')} cue {signal.cue!r} in {signal.tool}")
    return SignalResponse(tuple(steps), tuple(notes), frozenset(done), tuple(reasons))
