"""Nodes from intake to the plan validator (P25; Blueprint §2, first half).

Each factory returns one ``async (state) -> delta`` closure over the injected runtime. A node reads
the state, makes **one** call into the package that owns the behaviour, and returns what changed.
Anything that looks like a decision (ask or assume, which tools, how to plan) is in the called
function, where it has its own tests; the node only moves data.
"""

from __future__ import annotations

from langgraph.types import interrupt

from agent.disambig_models import DecisionRecord
from agent.intake import build_request, plan_budget
from agent.plan_context import build_context, catalog_from_registry
from agent.plan_models import BudgetView, PlanFlagCode
from ara.errors import GraphStateError
from ara.models.enums import EntityKind, QueryType, ReportSection, StepStatus
from ara.models.planning import Request
from ara.models.primitives import EntityRef
from ara.models.report import DegradationNote
from ara.models.state import new_state
from graph.gap import stopped_early
from graph.instrument import Delta, NodeFn
from graph.memory_scope import scope_to_memory
from graph.progress import pending_steps
from graph.runtime import GraphRuntime
from graph.state import GraphState, need

__all__ = [
    "clarify",
    "disambiguator",
    "intake",
    "memory_recall",
    "plan_validator",
    "planner",
    "query_analyzer",
]


def _control_defaults(mode: str) -> Delta:
    """The control fields' starting values (see :class:`~graph.state.GraphState`)."""
    return {
        "analysis": None,
        "decision": None,
        "plan_context": None,
        "plan_method": "",
        "plan_valid": False,
        "plan_repairs": 0,
        "replans": 0,
        "replan_reason": None,
        "route": "continue",
        "route_reason": None,
        "replan_steps": (),
        "signals_handled": frozenset(),
        "reflected": False,
        "reflection": None,
        "section_confidence": {},
        "temporal_checked": False,
        "temporal_stamps": (),
        "degrade_reason": None,
        "corrections": 0,
        "step_runs": {},
        "coverage_report": None,
        "verification_status": "not_run",
        "mode": mode,
    }


def intake(rt: GraphRuntime) -> NodeFn:
    """Build the request and the empty state (Blueprint §3 producer of ``request``)."""

    async def node(state: GraphState) -> Delta:
        opts = rt.options
        request = build_request(
            state["query_raw"],
            config=rt.analysis_config,
            budgets=rt.budgets_config,
            clock=rt.clock,
            stakeholder=opts.stakeholder,
            urgency=opts.urgency,
            output_format=opts.output_format,
            interactive=opts.interactive,
        )
        initial = new_state(
            session_id=state["session_id"],
            trace_id=state["trace_id"],
            query_raw=state["query_raw"],
            request=request,
            budgets=rt.budget.budgets.model_copy(deep=True),
        )
        return {**initial, **_control_defaults(opts.mode)}

    return node


def _apply_depth_budget(rt: GraphRuntime, request: Request, query_type: QueryType) -> None:
    """Re-derive the run's limits from the query type, keeping what has already been spent.

    The query type is only known after analysis, so the runtime starts with a provisional budget;
    this replaces its limits (calls, attempts, tokens, deadline) with the depth-scaled ones. The
    executors hold the :class:`~ara.budget.TaskBudget` itself, so they see the new limits at once.
    """
    derived, _ = plan_budget(
        request,
        query_type,
        config=rt.analysis_config,
        budgets=rt.budgets_config,
        clock=rt.clock,
    )
    live = rt.budget.budgets
    rt.budget.budgets = derived.budgets.model_copy(
        update={
            "logical_calls_used": live.logical_calls_used,
            "attempts_used": live.attempts_used,
            "tokens_used": live.tokens_used,
            "degraded": live.degraded,
        }
    )


def query_analyzer(rt: GraphRuntime) -> NodeFn:
    """Classify and structure the request, then size the budget to it."""

    async def node(state: GraphState) -> Delta:
        analysis = await rt.analyzer.analyze(state["request"])
        _apply_depth_budget(rt, state["request"], analysis.profile.query_type)
        return {
            "analysis": analysis,
            "query_profile": analysis.profile,
            "entities": analysis.profile.entities,
        }

    return node


def _chosen_entities(
    record: DecisionRecord, current: tuple[EntityRef, ...]
) -> tuple[EntityRef, ...] | None:
    """Return the companies of the reading the run proceeds on, when the request named none.

    "What's happening with the banks?" names a sector, so the analyzer holds one sector entity. The
    assumed reading (six US large-cap banks) is what the plan must research, with the CIKs the
    disambiguator resolved; without this the planner sees only the word "banks".
    """
    if record.chosen is None or any(e.kind is EntityKind.COMPANY for e in current):
        return None
    for reading in record.report.interpretations:
        if reading.label == record.chosen:
            companies = tuple(e for e in reading.entities if e.kind is EntityKind.COMPANY)
            return companies or None
    return None


def disambiguator(rt: GraphRuntime) -> NodeFn:
    """Decide ask or assume (PRD §15). The decision is data; the edge reads it."""

    async def node(state: GraphState) -> Delta:
        record = rt.disambiguator.decide(state["request"], need(state, "analysis"))
        delta: Delta = {
            "decision": record,
            "ambiguity": record.report,
            "assumptions": record.assumptions,
            "clarification": record.clarification if record.needs_answer else None,
        }
        chosen = _chosen_entities(record, state["entities"])
        if chosen is not None:
            delta["entities"] = chosen
        return delta

    return node


def clarify(rt: GraphRuntime) -> NodeFn:
    """Ask the one clarifying question and wait: the graph's only interrupt (Blueprint §2).

    Everything before :func:`~langgraph.types.interrupt` is re-run when the graph resumes, so this
    node does nothing before it. The question was decided by the disambiguator node; the answer is
    applied by :meth:`~agent.disambiguation.Disambiguator.apply_answer`.
    """

    async def node(state: GraphState) -> Delta:
        record = need(state, "decision")
        if record.clarification is None:
            raise GraphStateError("clarify ran with no pending question")
        answer = interrupt(
            {
                "question": record.clarification.question,
                "options": list(record.options),
                "session_id": state["session_id"],
            }
        )
        resolved = rt.disambiguator.apply_answer(
            record, state["request"], need(state, "analysis"), str(answer)
        )
        delta: Delta = {
            "decision": resolved,
            "ambiguity": resolved.report,
            "assumptions": resolved.assumptions,
            "clarification": resolved.clarification,
        }
        chosen = _chosen_entities(resolved, state["entities"])
        if chosen is not None:
            delta["entities"] = chosen
        return delta

    return node


def memory_recall(rt: GraphRuntime) -> NodeFn:
    """Recall what memory already holds and the strategy hints for this kind of request."""

    async def node(state: GraphState) -> Delta:
        profile = state["query_profile"]
        delta: Delta = {}
        notes: list[DegradationNote] = []
        if rt.memory is None:
            notes.append(
                DegradationNote(
                    section=ReportSection.DATA_LIMITATIONS,
                    cause=(
                        f"long-term memory is not available: {rt.memory_unavailable}"
                        if rt.memory_unavailable
                        else "long-term memory is not configured for this run"
                    ),
                    tried=("memory_recall found no memory service to consult",),
                    impact="no earlier research was reused, so every figure is fetched afresh",
                    user_suggestion="Enable the vector store to let repeat requests reuse "
                    "verified findings.",
                )
            )
        else:
            scoped, why_not = await scope_to_memory(rt, profile)
            if scoped is not None:
                profile = scoped.profile
                delta["query_profile"] = profile
                delta["entities"] = profile.entities
                delta["assumptions"] = scoped.assumptions
            elif why_not is not None:
                notes.append(_scope_note(why_not))
            report = await rt.memory.plan_recall(profile, query=state["request"].query)
            delta["memory_hits"] = report.hits
        if rt.episodic is not None:
            ranked = await rt.episodic.strategy_hints(profile)
            delta["strategy_hints"] = tuple(r.hint for r in ranked)
            delta["ranked_hints"] = tuple(ranked)
        if notes:
            delta["degradation_notes"] = tuple(notes)
        return delta

    return node


def _scope_note(why: str) -> DegradationNote:
    return DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause=f"memory could not be scoped to the requested sector: {why}",
        tried=("memory_recall looked for the companies memory holds in the sector",),
        impact="the request is answered without a fixed set of companies drawn from memory",
        user_suggestion="Name the companies to draw on.",
    )


def _budget_view(state: GraphState) -> BudgetView:
    budgets = state["budgets"]
    return BudgetView(
        calls_remaining=budgets.calls_remaining,
        max_steps=budgets.max_steps,
        tokens_remaining=max(0, budgets.max_tokens - budgets.tokens_used),
    )


def planner(rt: GraphRuntime) -> NodeFn:
    """Plan (first visit) or revise the plan (when the gap checker asked for a replan)."""

    async def node(state: GraphState) -> Delta:
        reason = state.get("replan_reason")
        if reason and state.get("plan") is not None and state.get("plan_context") is not None:
            return _replan(rt, state, reason)
        catalog = catalog_from_registry(rt.registry, state.get("circuit_state"))
        ctx = build_context(
            request=state["request"],
            profile=state["query_profile"],
            config=rt.planning_config,
            catalog=catalog,
            budgets=state["budgets"],
            record=state.get("decision"),
            memory_hits=state.get("memory_hits", ()),
            hints=state.get("ranked_hints", ()),
        )
        result = await rt.planner.plan(ctx)
        rt.context.set_plan(result.plan)
        gaps = tuple(
            DegradationNote(
                section=ReportSection(g.section),
                cause=g.reason,
                tried=("the planner could not schedule a step that produces this section",),
                impact=f"the {g.section} section will be reported as a disclosed gap",
                user_suggestion="Ask for this section separately or supply a source for it.",
            )
            for g in result.plan.gaps
        )
        gaps += tuple(
            DegradationNote(
                section=ReportSection.DATA_LIMITATIONS,
                cause=f"the planner used its template plan: {flag.detail}",
                tried=("asking the model for a plan, then repairing it",),
                impact="the plan is generic, not tailored to the wording of the request",
                user_suggestion="Re-run later or with a larger budget for a tailored plan.",
            )
            for flag in result.flags
            if flag.code is PlanFlagCode.DEFAULT_PLAN
        )
        return {
            "plan": result.plan,
            "plan_context": ctx,
            "plan_method": result.method,
            "plan_valid": result.report.ok,
            "step_status": {
                s.step_id: StepStatus.PENDING
                for s in result.plan.steps
                if s.step_id not in state.get("step_status", {})
            },
            "degradation_notes": gaps,
        }

    return node


def _replan(rt: GraphRuntime, state: GraphState, reason: str) -> Delta:
    """Apply a replan: preserve finished steps, drop failed tools, re-fit the remaining budget."""
    ctx = need(state, "plan_context")
    fresh = ctx.model_copy(update={"budget": _budget_view(state)})
    wanted = state.get("replan_steps", ())
    result = rt.planner.replan(state, fresh, reason=reason, trigger="gap_check", add_steps=wanted)
    rt.executor.call_guard.reset_blocked()
    rt.context.set_plan(result.plan)
    reopened = {
        sid: StepStatus.PENDING
        for sid in result.revision.steps_changed
        if state.get("step_status", {}).get(sid) is StepStatus.FAILED
    }
    added = dict.fromkeys(result.revision.steps_added, StepStatus.PENDING)
    status = {**state.get("step_status", {}), **added, **reopened}
    delta: Delta = {
        "plan": result.plan,
        "plan_context": fresh,
        "plan_valid": result.report.ok,
        "plan_history": (result.revision,),
        "replans": state.get("replans", 0) + 1,
        "replan_reason": None,
        "replan_steps": (),
        "step_status": {**added, **reopened},
    }
    if result.report.ok and not pending_steps(result.plan, status, rt.executor.config.report_tool):
        # Nothing can run, so asking again would only spend the replan bound (P26): stop and say so.
        why = f"the revised plan left nothing runnable: {reason}"[:500]
        delta["degrade_reason"] = why
        delta["degradation_notes"] = (stopped_early(why),)
        rt.executor.mark_degraded()
    return delta


def plan_validator(rt: GraphRuntime) -> NodeFn:
    """Validate the plan against the registry, budget, template and memory (PRD §16)."""

    async def node(state: GraphState) -> Delta:
        plan, ctx = need(state, "plan"), need(state, "plan_context")
        done = frozenset(
            sid
            for sid, st in state.get("step_status", {}).items()
            if st in (StepStatus.DONE, StepStatus.SATISFIED_BY_MEMORY, StepStatus.SKIPPED)
        )
        report = rt.planner.validate(plan, ctx, done=done)
        repairs = state.get("plan_repairs", 0) + (0 if report.ok else 1)
        delta: Delta = {"plan_valid": report.ok, "plan_repairs": repairs}
        mid_run = bool(state.get("step_runs"))
        if not report.ok and (mid_run or repairs > rt.graph_config.routing.max_plan_repairs):
            what = "the revised plan" if mid_run else f"the plan ({repairs} attempts)"
            why = f"{what} failed validation: {report.feedback()[:300]}"
            delta["degrade_reason"] = why
            delta["degradation_notes"] = (
                DegradationNote(
                    section=ReportSection.DATA_LIMITATIONS,
                    cause=why,
                    tried=(
                        f"the planner produced {repairs} plans and the validator rejected each",
                    ),
                    impact="no further research was run, because executing an invalid plan could "
                    "overspend the budget or call unavailable tools",
                    user_suggestion="Re-run the request; if it persists, report the validator "
                    "feedback above.",
                ),
            )
        return delta

    return node
