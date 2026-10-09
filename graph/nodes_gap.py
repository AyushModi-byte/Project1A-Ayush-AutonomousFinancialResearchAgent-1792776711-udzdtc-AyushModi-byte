"""The gap checker and the temporal re-check nodes (P26; PRD §57, FR-010, Blueprint §2).

``gap_checker`` is the one node that decides whether the run goes on, revises its plan, re-checks
volatile items, or synthesizes. It reads change signals from the tool results, maps evidence to
template sections, runs the self-reflection pass (once) and leaves its decision, with the reason, in
the state; the edge (:func:`graph.routing.after_gap_check`) only follows it. Every function it calls
is pure or injected, so each branch is a unit test.
"""

from __future__ import annotations

from datetime import date

from agent.plan_context import catalog_from_registry
from agent.plan_models import ToolCatalog
from ara.errors import AraError, BudgetExhaustedError
from ara.models.enums import CoverageState, ReportSection
from ara.models.evidence import ToolCallRecord
from ara.models.planning import PlanStep
from ara.models.report import DegradationNote
from graph.gap import GapDecision, check_gaps
from graph.gap_confidence import evidence_by_section, low_confidence_sections
from graph.gap_reflect import Reflection, ReflectionInput, reflect
from graph.gap_signals import detect_signals
from graph.gap_steps import SignalResponse, respond_to_signals
from graph.gap_temporal import TemporalStamp, latest_volatile, payload_digest, select_due
from graph.instrument import Delta, NodeFn
from graph.progress import pending_steps, steps_executed
from graph.routing import GapRoute, RouteDecision, decide_gap_route
from graph.runtime import GraphRuntime
from graph.state import GraphState, need

__all__ = ["gap_checker", "temporal_recheck"]

_RECHECK_STEP = "temporal_recheck"


def _weak_notes(weak: dict[str, str]) -> tuple[DegradationNote, ...]:
    return tuple(
        DegradationNote(
            section=ReportSection(section),
            cause=why[:500],
            tried=("the plan's steps ran and the self-reflection pass found no stronger source",),
            impact=f"the {section} section rests on penalised or fallback evidence; "
            "treat it with lower confidence",
            user_suggestion="Re-run later, or supply a primary source for this section.",
        )
        for section, why in weak.items()
    )


def gap_checker(rt: GraphRuntime) -> NodeFn:
    """Check coverage and change signals, reflect once, and decide the route (PRD §57)."""
    report_tool = rt.executor.config.report_tool
    composed = [s.value for s in rt.planning_config.report_composed]
    producers = {k.value: v for k, v in rt.planning_config.section_producers.items()}
    cfg = rt.gap_config

    async def node(state: GraphState) -> Delta:
        plan, ctx = need(state, "plan"), need(state, "plan_context")
        status = state.get("step_status", {})
        calls = state.get("tool_calls", ())
        required = [s.value for s in ctx.template.required_sections]
        researchable = [s for s in required if s not in composed]
        catalog = catalog_from_registry(rt.registry, state.get("circuit_state"))
        tickers = tuple(e.ticker for e in ctx.scope_entities if e.ticker)
        subject = ctx.scope_entities[0].name if ctx.scope_entities else "the company"

        signals = detect_signals(
            calls, cfg.signals, in_scope=frozenset(tickers), resolve=rt.name_resolver
        )
        response = respond_to_signals(
            signals,
            handled=state.get("signals_handled", frozenset()),
            plan=plan,
            catalog=catalog,
            producers=producers,
            config=cfg,
            subject=subject,
            tickers=tickers,
        )
        signal_reason = "change signals: " + "; ".join(response.reasons) if response.steps else None
        steps_left = rt.executor.budget_guard.steps_left(steps_executed(state))

        def decide(extra: str | None) -> GapDecision:
            return check_gaps(
                plan=plan,
                required=required,
                composed=composed,
                report_tool=report_tool,
                status=status,
                runs=list(state.get("step_runs", {}).values()),
                calls=calls,
                last=state.get("step_runs", {}).get(state.get("current_step", "")),
                replans=state.get("replans", 0),
                routing=rt.graph_config.routing,
                budget_reason=rt.executor.budget_guard.check(),
                steps_left=steps_left,
                already_degraded=state.get("degrade_reason"),
                extra_replan=extra,
            )

        decision = decide(signal_reason)
        add_steps = response.steps if decision.replan_reason == signal_reason else ()
        weak = low_confidence_sections(plan, calls, status, cfg.confidence)
        pending = pending_steps(plan, status, report_tool)

        reflection: Reflection | None = None
        quiet = not pending and not decision.replan_reason and not decision.degrade_reason
        if quiet and not state.get("reflected"):
            reflection = await _reflect(
                rt, state, decision, weak, researchable, producers, catalog, tickers, steps_left
            )
            if reflection.steps:
                why = f"self-reflection ({reflection.method}) added {len(reflection.steps)} step(s)"
                decision = decide(why)
                if decision.replan_reason == why:
                    add_steps = reflection.steps

        profile = need(state, "query_profile")
        temporal_due = (
            cfg.temporal.enabled
            and profile.temporal_sensitivity
            and not state.get("temporal_checked")
            and not pending
            and not decision.replan_reason
            and not decision.degrade_reason
        )
        pending_now = len(pending) if not decision.degrade_reason else 0
        route = decide_gap_route(
            degrade_reason=decision.degrade_reason,
            replan_reason=decision.replan_reason,
            pending=pending_now,
            temporal_due=temporal_due,
        )
        delta = _delta(rt, state, decision, route, response, add_steps, weak, reflection)
        flagged = cfg.temporal.enabled and profile.temporal_sensitivity
        if flagged and route.route is GapRoute.DEGRADE and not state.get("temporal_checked"):
            skipped = _recheck_note(f"the time-sensitive re-check was skipped: {route.reason}")
            delta["degradation_notes"] = (*delta.get("degradation_notes", ()), skipped)
        return delta

    return node


async def _reflect(
    rt: GraphRuntime,
    state: GraphState,
    decision: GapDecision,
    weak: dict[str, str],
    researchable: list[str],
    producers: dict[str, tuple[str, ...]],
    catalog: ToolCatalog,
    tickers: tuple[str, ...],
    steps_left: int | None,
) -> Reflection:
    """Run the one self-reflection pass over the current evidence."""
    calls = state.get("tool_calls", ())
    used = {
        s: frozenset(c.tool for c in items)
        for s, items in evidence_by_section(
            state.get("plan"), calls, state.get("step_status", {})
        ).items()
    }
    inp = ReflectionInput(
        question=state.get("query_raw", ""),
        today=rt.clock.now().date().isoformat(),
        researchable=researchable,
        coverage={k: v.value for k, v in decision.coverage.items()},
        weak=weak,
        producers=producers,
        catalog=catalog,
        used=used,
        calls_left=rt.budget.budgets.calls_remaining,
        steps_left=steps_left,
        tickers=tickers,
    )
    result = await reflect(inp, rt.gap_config.reflection, rt.reflection_llm)
    if result.tokens_used:
        rt.budget.add_tokens(result.tokens_used)
    return result


def _delta(
    rt: GraphRuntime,
    state: GraphState,
    decision: GapDecision,
    route: RouteDecision,
    response: SignalResponse,
    add_steps: tuple[PlanStep, ...],
    weak: dict[str, str],
    reflection: Reflection | None,
) -> Delta:
    final = route.route in (GapRoute.SYNTHESIZE, GapRoute.DEGRADE, GapRoute.REFRESH)
    coverage = dict(decision.coverage)
    notes = [*decision.notes, *response.notes]
    if final and weak:
        notes.extend(_weak_notes(weak))
        for section in weak:
            if coverage.get(section) is CoverageState.COMPLETE:
                coverage[section] = CoverageState.PARTIAL
    replanning = route.route is GapRoute.REPLAN
    delta: Delta = {
        "coverage_report": decision.report,
        "coverage": coverage,
        "replan_reason": decision.replan_reason,
        "replan_steps": add_steps if replanning else (),
        "route": route.route.value,
        "route_reason": route.reason[:500],
        "section_confidence": weak,
        "signals_handled": response.handled,
    }
    if reflection is not None:
        delta["reflected"] = True
        delta["reflection"] = reflection
    if decision.degrade_reason:
        rt.executor.mark_degraded()
        delta["degrade_reason"] = decision.degrade_reason
    if notes:
        delta["degradation_notes"] = tuple(notes)
    return delta


def temporal_recheck(rt: GraphRuntime) -> NodeFn:
    """Repeat the volatile calls once with the cache bypassed and stamp what is true as of when."""
    cfg = rt.gap_config.temporal

    async def node(state: GraphState) -> Delta:
        profile = need(state, "query_profile")
        now = rt.clock.now()
        as_of = profile.as_of_date or now.date()
        volatile = latest_volatile(state.get("tool_calls", ()), cfg)
        due = select_due(volatile, cfg, now=now)
        fresh: list[ToolCallRecord] = []
        stamps: dict[str, TemporalStamp] = {}
        notes: list[DegradationNote] = []
        stop: str | None = None
        for original in due:
            if stop is not None:
                break
            try:
                record = await rt.executor.refresh(original, step_id=_RECHECK_STEP)
            except BudgetExhaustedError as exc:
                stop = exc.message[:300]
                break
            except AraError as exc:
                stamps[original.call_id] = _stamp(original, as_of, None, None, exc.message[:200])
                continue
            fresh.append(record)
            if record.result.succeeded:
                changed = payload_digest(record) != payload_digest(original)
                note = (
                    "refreshed; the payload differs from the first retrieval"
                    if changed
                    else ("refreshed; the payload is unchanged")
                )
                stamps[original.call_id] = _stamp(original, as_of, record.call_id, changed, note)
            else:
                why = f"re-check failed ({record.result.error or record.result.status.value})"
                stamps[original.call_id] = _stamp(original, as_of, record.call_id, None, why[:300])
        for call in volatile:
            if call.call_id not in stamps:
                why = stop or "not due for a re-check (retrieved moments ago)"
                stamps[call.call_id] = _stamp(call, as_of, None, None, f"not re-checked: {why}")
        if stop is not None:
            notes.append(_recheck_note(f"the budget ended the re-check: {stop}"))
        delta: Delta = {
            "tool_calls": tuple(fresh),
            "temporal_checked": True,
            "temporal_stamps": tuple(stamps.values()),
        }
        if notes:
            delta["degradation_notes"] = tuple(notes)
        return delta

    return node


def _stamp(
    call: ToolCallRecord, as_of: date, by: str | None, changed: bool | None, note: str
) -> TemporalStamp:
    return TemporalStamp(
        call_id=call.call_id,
        tool=call.tool,
        as_of=as_of,
        retrieved_at=call.started_at,
        refreshed_by=by,
        changed=changed,
        note=note,
    )


def _recheck_note(why: str) -> DegradationNote:
    return DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause=why[:500],
        tried=(
            "the volatile calls were repeated with the cache bypassed until the budget ended it",
        ),
        impact="some time-sensitive observations are as of their first retrieval, "
        "not of the report",
        user_suggestion="Re-run for a fresher view if the situation is moving.",
    )
