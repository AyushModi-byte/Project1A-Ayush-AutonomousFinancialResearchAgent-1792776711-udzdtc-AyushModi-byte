"""The episode a finished run leaves in episodic memory (P25; PRD §25, MEM-003).

A pure function of the final state, so the memory-writer node stays a one-line call and the episode
content is testable without a store. Everything in it is read off the run: the signature from the
analysed profile, the tools and their outcomes from the logical-call trace, the errors from the
error list. No quality score or metric is invented - the skeleton computes none (TD-137), so
``metrics`` is empty and ``quality_score`` is ``None``, which the hint ranking already treats as
"unknown".
"""

from __future__ import annotations

from datetime import datetime

from ara.models.memory import Episode
from graph.state import GraphState, need
from memory.episodic_hints import signature_from_profile
from memory.episodic_trace import outcomes_from_calls, tool_sequence

__all__ = ["episode_from_state"]

_MAX_ERRORS = 20


def episode_from_state(state: GraphState, now: datetime) -> Episode:
    """Build the episode for a finished (or degraded) run."""
    profile = need(state, "query_profile")
    plan = need(state, "plan")
    calls = tuple(state.get("tool_calls", ()))
    errors = tuple(
        f"{e.exception_type} in {e.component}: {e.message}"
        for e in tuple(state.get("errors", ()))[:_MAX_ERRORS]
    )
    method = state.get("plan_method") or "unknown"
    summary = f"{method} plan with {len(plan.steps)} steps. {plan.rationale}"
    return Episode(
        episode_id=f"ep-{state['session_id']}",
        session_id=state["session_id"],
        query_signature=signature_from_profile(profile),
        plan_summary=summary[:4000],
        tool_sequence=tool_sequence(calls),
        outcomes=outcomes_from_calls(calls),
        errors_and_recovery=errors,
        metrics={k: r.value for k, r in state.get("metrics", {}).items() if r.value is not None},
        recorded_at=now,
    )
