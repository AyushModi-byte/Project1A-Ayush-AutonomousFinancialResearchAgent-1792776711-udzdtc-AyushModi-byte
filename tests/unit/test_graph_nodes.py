"""Individual graph nodes, called directly with a state built from a real run (P25).

The nodes are thin, so these tests check the contract that matters: what each puts in its delta,
what it leaves alone, and the bugs found while wiring (a re-plan must not reset finished steps; a
revised plan that fails validation must degrade rather than be planned again from scratch).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from ara.models.enums import ReportSection, StepStatus
from ara.models.report import DegradationNote
from graph.nodes import build_nodes
from graph.runtime import RunOptions
from graph.state import GraphState
from memory.recall_models import FinalizeReport, PlanRecallReport
from tests.unit.disambig_support import analysed
from tests.unit.episodic_support import store
from tests.unit.graph_support import MICROSOFT, SESSION, Rig, initial, make_runtime, run_graph
from tests.unit.plan_support import plan_of, step
from tests.unit.query_support import NOW


@pytest.fixture
async def finished(tmp_path: Path) -> tuple[Rig, GraphState]:
    """A fresh runtime and the final state of an earlier, complete run.

    The earlier run's context was closed by its memory writer, so nodes under test get their own.
    """
    state = await run_graph(make_runtime(), tmp_path)
    return make_runtime(), state


def node(rig: Rig, name: str) -> Any:
    return build_nodes(rig.rt)[name]


# ---------------------------------------------------------------------------- intake and analysis
async def test_intake_builds_the_request_and_every_blueprint_field() -> None:
    rig = make_runtime(options=RunOptions(interactive=False, urgency=_urgent()))
    delta = await node(rig, "intake")(initial())
    assert delta["request"].query == MICROSOFT
    assert delta["request"].interactive is False
    assert delta["request"].urgency.value == "urgent"
    assert delta["session_id"] == SESSION
    assert delta["evidence"] == ()
    assert delta["step_runs"] == {}
    assert delta["verification_status"] == "not_run"
    assert delta["replans"] == 0
    assert delta["mode"] == "test"


def _urgent() -> Any:
    from ara.models.enums import Urgency

    return Urgency.URGENT


async def test_analysis_resizes_the_budget_and_keeps_what_was_already_spent() -> None:
    rig = make_runtime()
    state = cast(GraphState, {**initial(), **(await node(rig, "intake")(initial()))})
    rig.budget.add_tokens(77)
    delta = await node(rig, "query_analyzer")(state)
    live = rig.budget.budgets
    assert delta["query_profile"].query_type.value == "company_profile"
    assert live.max_logical_calls == 20  # single_company_brief x the standard depth factor
    assert live.tokens_used == 77
    assert live.deadline == state["request"].deadline


# ---------------------------------------------------------------------------- memory recall
class FakeMemory:
    def __init__(self) -> None:
        self.finalized: list[Any] = []
        self.asked: list[str] = []

    async def plan_recall(self, profile: Any, *, query: str | None = None) -> PlanRecallReport:
        self.asked.append(query or "")
        return PlanRecallReport(hits=())

    async def finalize_session(self, verified: Any) -> FinalizeReport:
        self.finalized.append(tuple(verified))
        return FinalizeReport()


async def test_memory_recall_without_memory_discloses_the_reason() -> None:
    rig = make_runtime(memory_unavailable="the embedding model is not installed")
    request, analysis = await analysed(MICROSOFT)
    state: GraphState = {"query_profile": analysis.profile, "request": request}
    delta = await node(rig, "memory_recall")(state)
    [note] = delta["degradation_notes"]
    assert note.section is ReportSection.DATA_LIMITATIONS
    assert "the embedding model is not installed" in note.cause
    assert "memory_hits" not in delta


async def test_memory_recall_with_memory_asks_in_the_users_words_and_records_hits() -> None:
    fake = FakeMemory()
    rig = make_runtime(memory=fake)
    request, analysis = await analysed(MICROSOFT)
    state: GraphState = {"query_profile": analysis.profile, "request": request}
    delta = await node(rig, "memory_recall")(state)
    assert fake.asked == [MICROSOFT]
    assert delta["memory_hits"] == ()
    assert "degradation_notes" not in delta


# ---------------------------------------------------------------------------- planning
async def test_planning_again_never_resets_the_status_of_a_step_that_already_ran(
    finished: tuple[Rig, GraphState],
) -> None:
    rig, out = finished
    assert out["step_status"]["s1"] is StepStatus.DONE
    delta = await node(rig, "planner")({**out, "replan_reason": None})
    assert not set(delta["step_status"]) & {"s1", "s2", "s3", "s4"}  # only new ids are set


async def test_a_replan_reason_revises_the_plan_and_clears_the_reason(
    finished: tuple[Rig, GraphState],
) -> None:
    rig, out = finished
    delta = await node(rig, "planner")({**out, "replan_reason": "retry s3", "replans": 0})
    assert delta["replan_reason"] is None
    assert delta["replans"] == 1
    assert delta["plan"].version == out["plan"].version + 1
    assert delta["plan_history"][0].trigger == "gap_check"
    assert delta["plan"].step("s1") == out["plan"].step("s1")  # finished steps are untouched


async def test_a_revised_plan_that_fails_validation_degrades_instead_of_being_replanned(
    finished: tuple[Rig, GraphState],
) -> None:
    rig, out = finished
    plan = out["plan"]
    bad = plan.steps[0].model_copy(update={"tool_candidates": ("no_such_tool",)})
    broken = plan.model_copy(update={"steps": (bad, *plan.steps[1:])})
    delta = await node(rig, "plan_validator")({**out, "plan": broken, "plan_repairs": 0})
    assert delta["plan_valid"] is False
    assert delta["degrade_reason"].startswith("the revised plan failed validation")
    [note] = delta["degradation_notes"]
    assert "no further research" in note.impact


async def test_a_first_invalid_plan_is_allowed_one_more_attempt_then_degrades(
    finished: tuple[Rig, GraphState],
) -> None:
    rig, out = finished
    plan = out["plan"]
    bad = plan.steps[0].model_copy(update={"tool_candidates": ("no_such_tool",)})
    broken = plan.model_copy(update={"steps": (bad, *plan.steps[1:])})
    fresh: GraphState = {**out, "plan": broken, "step_runs": {}}
    first = await node(rig, "plan_validator")({**fresh, "plan_repairs": 0})
    assert first["plan_repairs"] == 1
    assert "degrade_reason" not in first
    second = await node(rig, "plan_validator")({**fresh, "plan_repairs": 1})
    assert second["plan_repairs"] == 2
    assert second["degrade_reason"].startswith("the plan (2 attempts) failed validation")


async def test_a_valid_plan_adds_no_repair_and_no_degradation(
    finished: tuple[Rig, GraphState],
) -> None:
    rig, out = finished
    delta = await node(rig, "plan_validator")({**out, "plan_repairs": 0})
    assert (delta["plan_valid"], delta["plan_repairs"]) == (True, 0)
    assert "degrade_reason" not in delta
    assert "degradation_notes" not in delta


# ---------------------------------------------------------------------------- step selection
async def test_a_step_whose_dependency_failed_is_skipped_with_the_reason_and_the_next_chosen() -> (
    None
):
    rig = make_runtime()
    plan = plan_of(
        step("s1", ("web_search", "news_sentiment")),
        step("s2", ("financial_data_api", "sec_filing_search"), depends_on=("s1",)),
        step("s3", ("company_profile", "web_search")),
        step("report", ("report_generator",)),
    )
    status = {
        "s1": StepStatus.FAILED,
        "s2": StepStatus.PENDING,
        "s3": StepStatus.PENDING,
        "report": StepStatus.PENDING,
    }
    delta = await node(rig, "step_selector")({"plan": plan, "step_status": status})
    assert delta["current_step"] == "s3"
    assert delta["step_status"] == {"s2": StepStatus.SKIPPED}
    assert "dependency s1 did not complete" in delta["step_runs"]["s2"].events[0].detail


async def test_selection_with_nothing_runnable_clears_the_current_step() -> None:
    rig = make_runtime()
    plan = plan_of(
        step("s1", ("web_search", "news_sentiment")), step("report", ("report_generator",))
    )
    status = {"s1": StepStatus.DONE, "report": StepStatus.PENDING}
    delta = await node(rig, "step_selector")({"plan": plan, "step_status": status})
    assert delta["current_step"] == ""


# ---------------------------------------------------------------------------- the memory writer
async def test_the_memory_writer_records_the_episode_and_upgrades_nothing(
    finished: tuple[Rig, GraphState],
) -> None:
    _, out = finished
    fake = FakeMemory()
    episodic = store()
    rig = make_runtime(memory=fake, episodic=episodic, trace_ref="traces/x.jsonl")
    delta = await node(rig, "memory_writer")(out)
    assert delta["trace_ref"] == "traces/x.jsonl"
    assert fake.finalized == [()]  # no claim was verified, so no record is upgraded
    [episode] = episodic.episodes()
    assert episode.session_id == out["session_id"]
    assert rig.rt.context.closed


async def test_the_memory_writer_with_no_memory_still_closes_the_context(
    finished: tuple[Rig, GraphState],
) -> None:
    _, out = finished
    rig = make_runtime()
    delta = await node(rig, "memory_writer")(out)
    assert delta["trace_ref"] is None
    assert rig.rt.context.closed


async def test_recording_the_same_episode_twice_is_idempotent(
    finished: tuple[Rig, GraphState],
) -> None:
    _, out = finished
    episodic = store()
    rig = make_runtime(episodic=episodic)
    await node(rig, "memory_writer")(out)
    rig2 = make_runtime(episodic=episodic)  # a resumed process records the same episode again
    await node(rig2, "memory_writer")(out)
    assert episodic.count() == 1


def test_a_degradation_note_for_a_gap_names_the_section() -> None:
    note = DegradationNote(
        section=ReportSection.RISK_ASSESSMENT,
        cause="c",
        tried=("t",),
        impact="i",
        user_suggestion="s",
    )
    assert note.section.value == "risk_assessment"
    assert NOW.year == 2026
