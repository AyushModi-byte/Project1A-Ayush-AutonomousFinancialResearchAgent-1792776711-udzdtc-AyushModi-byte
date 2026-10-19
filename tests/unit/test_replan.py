"""Replanning (P23): completed steps are preserved; the revision records what changed and why."""

from __future__ import annotations

from typing import Any

import pytest

from agent.plan_models import PlanContext, PlanFlagCode, ReplanResult
from agent.planner import Planner
from ara.errors import PlanningError
from ara.models.enums import StepStatus, ToolStatus
from ara.models.evidence import ToolCallRecord, ToolResult
from ara.models.planning import PlanStep, ResearchPlan
from ara.models.state import ResearchState
from tests.unit.plan_support import NOW, budgets, catalog, context, planner, step

MSFT = "Create a comprehensive profile of Microsoft Corporation including business overview."


def call(
    call_id: str, step_id: str, tool: str, status: ToolStatus = ToolStatus.ERROR
) -> ToolCallRecord:
    return ToolCallRecord(
        call_id=call_id,
        step_id=step_id,
        tool=tool,
        args_fingerprint="a" * 12,
        reason="test",
        result=ToolResult(
            tool=tool,
            status=status,
            error="HTTP 503" if status is ToolStatus.ERROR else None,
            data={} if status is ToolStatus.ERROR else {"x": 1},
        ),
        started_at=NOW,
    )


async def setup(query: str = MSFT, **kw: Any) -> tuple[Planner, PlanContext, ResearchPlan]:
    _, _, ctx = await context(query, **kw)
    pl = planner(None)
    result = await pl.plan(ctx)
    return pl, ctx, result.plan


def state(
    plan: ResearchPlan, status: dict[str, StepStatus], calls: tuple[ToolCallRecord, ...] = ()
) -> ResearchState:
    return ResearchState(plan=plan, step_status=status, tool_calls=calls)


def statuses(plan: ResearchPlan, **by_id: StepStatus) -> dict[str, StepStatus]:
    base = {s.step_id: StepStatus.PENDING for s in plan.steps}
    base.update(by_id)
    return base


# ---------------------------------------- preservation
async def test_completed_steps_are_preserved_exactly_and_in_order() -> None:
    pl, ctx, plan = await setup()
    status = statuses(
        plan, s1=StepStatus.DONE, s2=StepStatus.DONE, s3=StepStatus.SATISFIED_BY_MEMORY
    )
    out = pl.replan(state(plan, status), ctx, reason="coverage gap", trigger="gap_checker")
    for sid in ("s1", "s2", "s3"):
        assert out.plan.step(sid) == plan.step(sid)
    order = [s.step_id for s in out.plan.steps]
    assert order[:3] == ["s1", "s2", "s3"]
    assert set(out.delta.kept) == {"s1", "s2", "s3"}


async def test_a_step_in_progress_and_a_skipped_step_are_also_left_alone() -> None:
    pl, ctx, plan = await setup()
    status = statuses(plan, s1=StepStatus.IN_PROGRESS, s2=StepStatus.SKIPPED)
    calls = (call("c1", "s1", "company_profile"), call("c2", "s2", "financial_data_api"))
    out = pl.replan(state(plan, status, calls), ctx, reason="r", trigger="t")
    assert out.plan.step("s1") == plan.step("s1")
    assert out.plan.step("s2") == plan.step("s2")


async def test_an_unchanged_state_replans_to_the_same_steps_with_a_new_version() -> None:
    pl, ctx, plan = await setup()
    out = pl.replan(state(plan, statuses(plan)), ctx, reason="periodic check", trigger="timer")
    assert out.plan.steps == plan.steps
    assert out.plan.version == plan.version + 1
    assert out.plan.plan_id == plan.plan_id
    assert out.revision.steps_added == ()
    assert out.revision.steps_removed == ()
    assert out.revision.steps_changed == ()


# ---------------------------------------- the revision record
async def test_the_revision_records_reason_trigger_version_and_time() -> None:
    pl, ctx, plan = await setup()
    out = pl.replan(
        state(plan, statuses(plan)),
        ctx,
        reason="SEC search was down for s2",
        trigger="tool_failure",
    )
    rev = out.revision
    assert (rev.version, rev.trigger) == (2, "tool_failure")
    assert rev.reason == "SEC search was down for s2"
    assert rev.revised_at == pl._clock.now()  # the injected clock
    assert "Revision 2" in out.plan.rationale


async def test_revisions_chain_versions() -> None:
    pl, ctx, plan = await setup()
    first = pl.replan(state(plan, statuses(plan)), ctx, reason="a", trigger="t")
    second = pl.replan(state(first.plan, statuses(first.plan)), ctx, reason="b", trigger="t")
    assert (first.plan.version, second.plan.version) == (2, 3)


# ---------------------------------------- failed tools
async def test_a_tool_that_failed_for_a_step_is_removed_from_its_candidates() -> None:
    pl, ctx, plan = await setup()
    primary = plan.step("s2").tool_candidates[0]
    out = pl.replan(
        state(plan, statuses(plan, s2=StepStatus.FAILED), (call("c1", "s2", primary),)),
        ctx,
        reason=f"{primary} failed",
        trigger="tool_failure",
    )
    assert primary not in out.plan.step("s2").tool_candidates
    assert out.plan.step("s2").tool_candidates == plan.step("s2").tool_candidates[1:]
    assert out.revision.steps_changed == ("s2",)


async def test_a_successful_earlier_call_does_not_remove_its_tool() -> None:
    pl, ctx, plan = await setup()
    primary = plan.step("s2").tool_candidates[0]
    out = pl.replan(
        state(
            plan, statuses(plan, s2=StepStatus.FAILED), (call("c1", "s2", primary, ToolStatus.OK),)
        ),
        ctx,
        reason="r",
        trigger="t",
    )
    assert out.plan.step("s2").tool_candidates == plan.step("s2").tool_candidates


async def test_a_step_whose_every_tool_failed_is_removed_and_its_section_declared_a_gap() -> None:
    pl, ctx, plan = await setup()
    tools = plan.step("s3").tool_candidates
    calls = tuple(call(f"c{i}", "s3", t) for i, t in enumerate(tools))
    out = pl.replan(
        state(plan, statuses(plan, s3=StepStatus.FAILED), calls),
        ctx,
        reason="all news sources failed",
        trigger="tool_failure",
    )
    assert "s3" not in {s.step_id for s in out.plan.steps}
    assert "s3" in out.revision.steps_removed
    assert any(g.section == "key_developments" and "failed" in g.reason for g in out.plan.gaps)
    assert out.report.ok  # the gap is declared, so coverage still validates
    assert "s3" not in out.plan.steps[-1].depends_on  # the report no longer waits for it


# ---------------------------------------- add and drop
async def test_added_steps_go_before_the_report_and_the_report_depends_on_them() -> None:
    pl, ctx, plan = await setup()
    extra = step(
        "s_new",
        ("web_search", "news_sentiment"),
        objective="Search for the executive team changes",
        depends_on=("s1",),
        target_sections=("company_overview",),
    )
    out = pl.replan(
        state(plan, statuses(plan, s1=StepStatus.DONE)),
        ctx,
        reason="executives missing",
        trigger="gap_checker",
        add_steps=[extra],
    )
    ids = [s.step_id for s in out.plan.steps]
    assert ids[-2:] == ["s_new", "report"]
    assert "s_new" in out.plan.step("report").depends_on
    assert out.revision.steps_added == ("s_new",)
    assert out.plan.est_total_calls == sum(s.est_calls for s in out.plan.steps)


async def test_dropped_steps_disappear_and_their_dependents_lose_the_edge() -> None:
    pl, ctx, plan = await setup()
    out = pl.replan(
        state(plan, statuses(plan)), ctx, reason="not needed", trigger="planner", drop=["s4"]
    )
    assert "s4" not in {s.step_id for s in out.plan.steps}
    assert "s4" not in out.plan.step("report").depends_on
    assert out.revision.steps_removed == ("s4",)


# ---------------------------------------- budget and circuits
async def test_the_remaining_budget_prunes_pending_steps_by_priority_but_never_a_done_one() -> None:
    pl, ctx, plan = await setup("Compare Apple and Microsoft")
    done = {s.step_id: StepStatus.DONE for s in plan.steps[:4]}
    tight = ctx.model_copy(update={"budget": ctx.budget.model_copy(update={"calls_remaining": 6})})
    out = pl.replan(
        state(plan, statuses(plan, **done)), tight, reason="budget nearly spent", trigger="budget"
    )
    assert out.pruned
    assert PlanFlagCode.BUDGET_PRUNED in {f.code for f in out.flags}
    for sid in done:
        assert sid in {s.step_id for s in out.plan.steps}
    spent = {s.step_id for s in out.plan.steps if s.step_id in done}
    remaining = sum(
        s.est_calls
        for s in out.plan.steps
        if s.step_id not in spent and not s.satisfiable_from_memory
    )
    assert remaining <= 6
    assert out.plan.steps[-1].step_id == "report"


async def test_a_circuit_that_opened_demotes_the_tool_in_pending_steps_only() -> None:
    pl, ctx, plan = await setup()
    opened = ctx.model_copy(update={"catalog": catalog(open_circuits=("financial_data_api",))})
    status = statuses(plan, s1=StepStatus.DONE)
    out = pl.replan(state(plan, status), opened, reason="breaker opened", trigger="circuit")
    assert out.plan.step("s2").tool_candidates[0] != "financial_data_api"
    assert PlanFlagCode.TOOL_DEMOTED in {f.code for f in out.flags}
    assert out.plan.step("s1") == plan.step("s1")


# ---------------------------------------- invariants
async def test_replanning_without_a_plan_is_a_planning_error() -> None:
    pl, ctx, _ = await setup()
    with pytest.raises(PlanningError, match="no plan to revise"):
        pl.replan(ResearchState(), ctx, reason="r", trigger="t")


async def test_altering_a_completed_step_is_caught_as_a_planner_bug() -> None:
    _, _, plan = await setup()
    tampered = plan.model_copy(
        update={
            "steps": tuple(
                s.model_copy(update={"priority": 5}) if s.step_id == "s1" else s for s in plan.steps
            )
        }
    )
    with pytest.raises(PlanningError, match="altered or reordered"):
        Planner._assert_preserved(plan, tampered, frozenset({"s1"}))
    reordered = plan.model_copy(update={"steps": (plan.steps[1], plan.steps[0], *plan.steps[2:])})
    with pytest.raises(PlanningError):
        Planner._assert_preserved(plan, reordered, frozenset({"s1", "s2"}))


async def test_the_replan_result_round_trips_through_json() -> None:
    pl, ctx, plan = await setup()
    out = pl.replan(state(plan, statuses(plan)), ctx, reason="r", trigger="t")
    assert ReplanResult.model_validate_json(out.model_dump_json()) == out
    _ = (PlanStep, budgets)


# ---------------------------------------- tools that are not registered, and history (P25 findings)
async def test_a_candidate_that_is_not_registered_is_dropped_from_a_pending_step() -> None:
    _, _, ctx = await context(MSFT, cat=catalog(unavailable=("vector_db_search",)))
    pl = planner(None)
    plan = (await pl.plan(ctx)).plan
    probe = plan.steps[0].model_copy(update={"tool_candidates": ("web_search", "vector_db_search")})
    steps = (probe, *plan.steps[1:])
    revised = plan.model_copy(update={"steps": steps})
    out = pl.replan(state(revised, statuses(revised)), ctx, reason="r", trigger="t")
    assert out.plan.step(probe.step_id).tool_candidates == ("web_search",)
    assert probe.step_id in out.revision.steps_changed


async def test_a_step_left_with_only_unregistered_tools_is_removed_not_left_invalid() -> None:
    _, _, ctx = await context(MSFT, cat=catalog(unavailable=("vector_db_search",)))
    pl = planner(None)
    plan = (await pl.plan(ctx)).plan
    probe = plan.steps[0].model_copy(update={"tool_candidates": ("web_search", "vector_db_search")})
    revised = plan.model_copy(update={"steps": (probe, *plan.steps[1:])})
    calls = (call("c1", probe.step_id, "web_search"),)
    status = statuses(revised, **{probe.step_id: StepStatus.FAILED})
    out = pl.replan(state(revised, status, calls), ctx, reason="r", trigger="t")
    assert probe.step_id in out.revision.steps_removed
    assert out.report.ok


async def test_a_failed_step_that_a_finished_step_depends_on_stays_in_the_plan_as_history() -> None:
    pl, ctx, plan = await setup()
    first, second = plan.steps[0], plan.steps[1]
    failing = first.model_copy(update={"tool_candidates": ("web_search",)})
    skipped = second.model_copy(update={"depends_on": (failing.step_id,)})
    revised = plan.model_copy(update={"steps": (failing, skipped, *plan.steps[2:])})
    status = statuses(revised, **{failing.step_id: StepStatus.FAILED})
    status[skipped.step_id] = StepStatus.SKIPPED
    calls = (call("c1", failing.step_id, "web_search"),)  # its only tool failed
    out = pl.replan(state(revised, status, calls), ctx, reason="r", trigger="t")
    assert out.plan.step(failing.step_id) == failing  # kept exactly, so the SKIPPED step is valid
    assert out.plan.step(skipped.step_id) == skipped
    assert failing.step_id not in out.revision.steps_removed
    assert failing.step_id in out.delta.kept


# ---------------------------------------- a section whose producers are gone
async def test_a_section_left_without_a_producing_tool_is_declared_a_gap_not_an_invalid_plan() -> (
    None
):
    """Live Challenge 1 (2026-10-17): fact_checker was unregistered, so the step kept only a tool
    that does not produce cross_source_findings and the revised plan failed validation."""
    pl, ctx, plan = await setup()
    target = next(s for s in plan.steps if "financial_analysis" in s.target_sections)
    narrowed = plan.model_copy(
        update={
            "steps": tuple(
                s.model_copy(update={"tool_candidates": ("web_search",)})
                if s.step_id == target.step_id
                else s
                for s in plan.steps
            )
        }
    )
    status = statuses(narrowed, s1=StepStatus.DONE)
    out = pl.replan(state(narrowed, status), ctx, reason="r", trigger="t")
    assert "financial_analysis" in {g.section for g in out.plan.gaps}
    assert out.report.ok, out.report.feedback()
