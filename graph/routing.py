"""The conditional edges of the Blueprint §2 graph (P25).

Each router is a pure function of the state (and, where a bound applies, the routing config), so
every branch is a plain unit test with a hand-built state and no graph. They return the name of the
*next node* (or :data:`END`), which is what LangGraph's conditional edges take.

**Every cycle is bounded** (``config/graph.yaml``): planner <-> validator, gap checker -> replan,
and verifier -> corrector. Reaching a bound routes forward to synthesis with the cause disclosed; it
never loops and never raises, which is what makes "the run always terminates" a property of the
graph.
"""

from __future__ import annotations

from graph.config import RoutingConfig
from graph.progress import pending_steps
from graph.state import GraphState

__all__ = [
    "after_disambiguation",
    "after_gap_check",
    "after_plan_validation",
    "after_step_selection",
    "after_verification",
    "budget_guard",
]


def after_disambiguation(state: GraphState) -> str:
    """Ask only when the disambiguator needs an answer; otherwise proceed on the assumptions."""
    decision = state.get("decision")
    return "clarify" if decision is not None and decision.needs_answer else "memory_recall"


def after_plan_validation(state: GraphState, routing: RoutingConfig) -> str:
    """Execute a valid plan; re-plan an invalid one up to the bound; otherwise degrade.

    A degrade reason set by the validator (the repairs ran out, or steps had already run so the
    plan cannot be made again from scratch) wins over another planning attempt.
    """
    if state.get("plan_valid", False):
        return "step_selector"
    if budget_guard(state):
        return "synthesizer"
    if state.get("plan_repairs", 0) <= routing.max_plan_repairs:
        return "planner"
    return "synthesizer"


def after_step_selection(state: GraphState) -> str:
    """Run the selected step; with nothing left to select, go to the gap checker."""
    return "executor" if state.get("current_step") else "gap_checker"


def budget_guard(state: GraphState) -> str | None:
    """Return the reason the run must degrade to synthesis now, or ``None`` (Blueprint §2).

    Any node may set ``degrade_reason``; this is the one place the edge reads it, so the "any node
    -> degrade -> synthesizer" rule has a single implementation.
    """
    reason = state.get("degrade_reason")
    if reason:
        return reason
    budgets = state.get("budgets")
    if budgets is not None and budgets.degraded:
        return "a budget or circuit limit forced degradation"
    return None


def after_gap_check(state: GraphState, report_tool: str) -> str:
    """Continue with the next step, replan, or synthesize (``budget_guard`` wins over both)."""
    if budget_guard(state):
        return "synthesizer"
    if state.get("replan_reason"):
        return "planner"
    pending = pending_steps(state.get("plan"), state.get("step_status", {}), report_tool)
    return "step_selector" if pending else "synthesizer"


def after_verification(state: GraphState, routing: RoutingConfig) -> str:
    """Correct claims the verifier rejected, up to the bound; otherwise report.

    ``not_run`` (no verifier yet) reports: there is nothing to correct, and the reporter discloses
    that verification did not happen.
    """
    failed = state.get("verification_status") == "failed"
    if failed and state.get("corrections", 0) < routing.max_corrections:
        return "corrector"
    return "reporter"
