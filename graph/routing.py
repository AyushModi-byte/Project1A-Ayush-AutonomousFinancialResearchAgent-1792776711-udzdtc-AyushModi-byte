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

from enum import StrEnum
from typing import NamedTuple

from graph.config import RoutingConfig
from graph.progress import pending_steps
from graph.state import GraphState

__all__ = [
    "GapRoute",
    "RouteDecision",
    "after_disambiguation",
    "after_gap_check",
    "after_plan_validation",
    "after_step_selection",
    "after_verification",
    "budget_guard",
    "decide_gap_route",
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


class GapRoute(StrEnum):
    """Where the gap checker sends the run (PRD §57, Blueprint §2 ``after_gap_check``)."""

    CONTINUE = "continue"
    REPLAN = "replan"
    REFRESH = "refresh"
    SYNTHESIZE = "synthesize"
    DEGRADE = "degrade"


class RouteDecision(NamedTuple):
    """A route and the reason for it (always recorded, so a trace can explain every edge)."""

    route: GapRoute
    reason: str


def decide_gap_route(
    *,
    degrade_reason: str | None,
    replan_reason: str | None,
    pending: int,
    temporal_due: bool,
) -> RouteDecision:
    """Choose the next move after a gap check; the first rule that applies wins.

    1. **Degrade** - a budget, circuit or replan limit stopped the work: synthesize what exists
       with every gap disclosed.
    2. **Replan** - the executor, a change signal (restatement, segment change, new entity), a
       retryable failure or the reflection pass asked for a revision, and the bound allows it
       (the bound is applied by :func:`graph.gap.check_gaps`, which turns an unaffordable replan
       into rule 1).
    3. **Continue** - steps remain.
    4. **Refresh** - the query is time-sensitive and its volatile items have not been re-checked.
    5. **Synthesize** - everything planned has run and every section is covered or disclosed.
    """
    if degrade_reason:
        return RouteDecision(GapRoute.DEGRADE, degrade_reason)
    if replan_reason:
        return RouteDecision(GapRoute.REPLAN, replan_reason)
    if pending:
        return RouteDecision(GapRoute.CONTINUE, f"{pending} planned step(s) remain")
    if temporal_due:
        return RouteDecision(GapRoute.REFRESH, "time-sensitive query: re-check the volatile items")
    return RouteDecision(
        GapRoute.SYNTHESIZE, "every planned step ran; coverage is satisfied or disclosed"
    )


_TARGET = {
    GapRoute.CONTINUE: "step_selector",
    GapRoute.REPLAN: "planner",
    GapRoute.REFRESH: "temporal_recheck",
    GapRoute.SYNTHESIZE: "synthesizer",
    GapRoute.DEGRADE: "synthesizer",
}


def after_gap_check(state: GraphState, report_tool: str) -> str:
    """Send the run where the gap checker decided; ``budget_guard`` wins over everything.

    The gap checker records its decision in ``state['route']``. A state without one (a node ran
    out of order in a test) is routed by what it holds, so the edge never has a gap of its own.
    """
    if budget_guard(state):
        return "synthesizer"
    if state.get("replan_reason"):
        return "planner"
    route = state.get("route")
    if route in {r.value for r in GapRoute} and route != GapRoute.CONTINUE:
        return _TARGET[GapRoute(route)]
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
