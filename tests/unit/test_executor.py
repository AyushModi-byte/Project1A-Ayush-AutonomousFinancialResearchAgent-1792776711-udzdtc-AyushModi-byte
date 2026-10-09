"""The ReAct step executor (P24): success, retry-needed, duplicates, repair, budget, memory."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from agent.exec_models import ExecEventKind, StepRun, ThoughtRecord
from ara.errors import LLMUnavailableError
from ara.models.enums import ErrorClass, SpanKind, StepStatus, ToolStatus
from ara.tracing import Tracer
from memory.service import LongTermMemory
from tests.unit.exec_support import (
    abandon,
    build,
    call,
    finish,
    llm,
    make_registry,
    reached,
    task_budget,
    transcript_tool,
    turn,
)
from tests.unit.memory_support import Rig
from tests.unit.plan_support import step

STEP = step(
    "s1",
    ("financial_data_api", "sec_filing_search", "web_search"),
    objective="Retrieve the company's revenue",
    subject_tickers=("MSFT",),
)
NOW = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)


def kinds(run: StepRun) -> list[ExecEventKind]:
    return [e.kind for e in run.events]


# ---------------------------------------------------------------------------- success
async def test_a_step_calls_a_tool_observes_and_finishes() -> None:
    reg = make_registry()
    model = llm(call("financial_data_api"), finish("Revenue was reported [E1]."))
    run = await build(model, reg).run_step(STEP)
    assert run.status is StepStatus.DONE
    assert run.iterations == 2
    assert run.observations == 1
    assert reached(reg, "financial_data_api") == 1
    [record] = run.calls
    assert record.tool == "financial_data_api"
    assert record.step_id == "s1"
    assert record.result.status is ToolStatus.OK
    assert record.reason == "get the figures"
    assert record.expected_output == "the figures"
    assert run.summary == "Revenue was reported [E1]."
    assert run.error is None
    assert not run.replan_requested


async def test_the_second_prompt_shows_the_first_observation() -> None:
    reg = make_registry()
    model = llm(call("financial_data_api", "revenue figures"), finish())
    await build(model, reg).run_step(STEP)
    second = model.prompts[1]
    assert "iteration 2 of 3" in second
    assert "[financial_data_api] status=ok" in second
    assert "revenue figures" in second
    assert "<observations>" in second


# ---------------------------------------------------------------------------- decision records
async def test_every_iteration_leaves_a_valid_thought_record() -> None:
    reg = make_registry()
    model = llm(
        call("financial_data_api", alternatives_rejected=["web_search: not structured"]),
        finish("Done [E1]."),
    )
    run = await build(model, reg).run_step(STEP)
    first, last = run.thoughts
    assert (first.iteration, first.action, first.chosen_tool) == (
        1,
        "call_tool",
        "financial_data_api",
    )
    assert first.alternatives_rejected == ("web_search: not structured",)
    assert first.expected_output == "the figures"
    assert first.need == "get the figures"
    assert first.fingerprint
    assert len(first.fingerprint) >= 8
    assert (last.iteration, last.action, last.chosen_tool) == (2, "finish", None)
    for thought in run.thoughts:
        assert ThoughtRecord.model_validate_json(thought.model_dump_json()) == thought


async def test_memory_checked_is_false_when_no_memory_is_attached() -> None:
    reg = make_registry()
    run = await build(llm(call("web_search"), finish()), reg).run_step(STEP)
    assert run.thoughts[0].memory_checked is False
    assert run.thoughts[0].memory_result is None


async def test_the_model_cannot_claim_a_memory_check_it_did_not_make() -> None:
    """memory_checked is not a field the model writes: an extra field is a schema violation."""
    reg = make_registry()
    claim = call("web_search") | {"memory_checked": True}
    model = llm(claim, call("web_search"), finish())
    run = await build(model, reg).run_step(STEP)
    assert kinds(run).count(ExecEventKind.MALFORMED_INTENT) == 1
    assert run.thoughts[0].memory_checked is False


# ---------------------------------------------------------------------------- retry needed
async def test_a_failed_tool_leads_to_the_fallback_tool() -> None:
    reg = make_registry(failing=("financial_data_api",))
    model = llm(
        call("financial_data_api"),
        call("sec_filing_search", "10-K revenue"),
        finish("From the filing [E2]."),
    )
    run = await build(model, reg).run_step(STEP)
    assert run.status is StepStatus.DONE
    assert run.observations == 1
    assert [c.result.status for c in run.calls] == [ToolStatus.ERROR, ToolStatus.OK]
    assert ExecEventKind.TOOL_FAILED in kinds(run)
    assert "error" in model.prompts[1]
    assert "503" in model.prompts[1]
    assert reached(reg, "sec_filing_search") == 1


async def test_an_identical_retry_of_a_failed_call_is_not_run_again() -> None:
    """A repeat of a call that already failed would fail the same way: steer to another tool."""
    reg = make_registry(failing=("financial_data_api",))
    model = llm(
        call("financial_data_api"), call("financial_data_api"), abandon("the source is down")
    )
    run = await build(model, reg).run_step(STEP)
    assert reached(reg, "financial_data_api") == 1
    assert ExecEventKind.DUPLICATE_CALL in kinds(run)
    assert run.status is StepStatus.FAILED
    assert run.error is not None


async def test_when_every_candidate_fails_the_step_fails_with_a_disclosed_error() -> None:
    reg = make_registry(failing=("financial_data_api", "sec_filing_search", "web_search"))
    model = llm(call("financial_data_api"), call("sec_filing_search"), call("web_search"))
    run = await build(model, reg).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert run.observations == 0
    assert run.error is not None
    assert run.error.disclosed
    assert run.error.error_class is ErrorClass.QUALITY
    assert kinds(run).count(ExecEventKind.TOOL_FAILED) == 3


# ---------------------------------------------------------------------------- duplicates
async def test_a_duplicate_call_never_reaches_the_tool_and_returns_the_earlier_result() -> None:
    reg = make_registry()
    model = llm(
        call("financial_data_api", "revenue"), call("financial_data_api", "revenue"), finish()
    )
    run = await build(model, reg).run_step(STEP)
    assert reached(reg, "financial_data_api") == 1  # the tool's own counter
    assert len(run.calls) == 1
    assert kinds(run).count(ExecEventKind.DUPLICATE_CALL) == 1
    assert "DUPLICATE CALL BLOCKED" in model.prompts[2]
    assert "revenue" in model.prompts[2]  # the earlier result is shown again
    assert run.status is StepStatus.DONE


async def test_argument_order_cannot_disguise_a_duplicate() -> None:
    reg = make_registry()
    first = turn(
        action="call_tool",
        tool="web_search",
        tool_args_json='{"message":"a","repeat":2}',
        need="n",
        expected_output="e",
    )
    second = turn(
        action="call_tool",
        tool="web_search",
        tool_args_json='{"repeat":2,"message":"a"}',
        need="n",
        expected_output="e",
    )
    run = await build(llm(first, second, finish()), reg).run_step(STEP)
    assert reached(reg, "web_search") == 1
    assert ExecEventKind.DUPLICATE_CALL in kinds(run)


async def test_a_different_argument_is_not_a_duplicate() -> None:
    reg = make_registry()
    run = await build(
        llm(call("web_search", "a"), call("web_search", "b"), finish()), reg
    ).run_step(STEP)
    assert reached(reg, "web_search") == 2
    assert ExecEventKind.DUPLICATE_CALL not in kinds(run)


async def test_two_blocked_repeats_request_a_replan() -> None:
    reg = make_registry()
    model = llm(call("web_search"), call("web_search"), call("web_search"))
    executor = build(model, reg)
    run = await executor.run_step(STEP)
    assert reached(reg, "web_search") == 1
    assert run.replan_requested
    assert "going in circles" in (run.replan_reason or "")
    assert run.status is StepStatus.FAILED
    assert run.error is not None
    assert run.error.exception_type == "CircularReasoningError"
    assert kinds(run).count(ExecEventKind.DUPLICATE_CALL) == 2
    assert ExecEventKind.REPLAN_REQUESTED in kinds(run)


async def test_one_blocked_repeat_does_not_yet_request_a_replan() -> None:
    reg = make_registry()
    run = await build(llm(call("web_search"), call("web_search"), finish()), reg).run_step(STEP)
    assert not run.replan_requested


# ---------------------------------------------------------------------------- malformed intents
async def test_a_tool_that_is_not_a_candidate_is_repaired_once() -> None:
    reg = make_registry()
    model = llm(call("news_sentiment"), call("web_search"), finish())
    run = await build(model, reg).run_step(STEP)
    assert ExecEventKind.INTENT_REPAIRED in kinds(run)
    assert "not a candidate of this step" in model.prompts[1]
    assert "news_sentiment" in model.prompts[1]
    assert reached(reg, "news_sentiment") == 0
    assert reached(reg, "web_search") == 1
    assert run.thoughts[0].iteration == 1  # a repair does not cost an iteration


@pytest.mark.parametrize(
    ("args_json", "problem"),
    [
        ("{not json", "not valid JSON"),
        ("[1, 2]", "must be a JSON object"),
        ('{"message": ""}', "arguments for web_search are invalid"),
        ('{"repeat": 2}', "arguments for web_search are invalid"),
    ],
)
async def test_bad_arguments_are_named_and_repaired(args_json: str, problem: str) -> None:
    reg = make_registry()
    bad = turn(
        action="call_tool",
        tool="web_search",
        tool_args_json=args_json,
        need="n",
        expected_output="e",
    )
    model = llm(bad, call("web_search"), finish())
    run = await build(model, reg).run_step(STEP)
    assert problem in model.prompts[1]
    assert reached(reg, "web_search") == 1
    assert run.status is StepStatus.DONE


async def test_a_reply_that_is_not_valid_json_at_all_is_repaired() -> None:
    reg = make_registry()
    model = llm("this is not json", call("web_search"), finish())
    run = await build(model, reg).run_step(STEP)
    assert ExecEventKind.INTENT_REPAIRED in kinds(run)
    assert run.status is StepStatus.DONE


async def test_a_second_malformed_turn_fails_the_step_with_an_error() -> None:
    reg = make_registry()
    bad = call("news_sentiment")
    run = await build(llm(bad, bad), reg).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert run.error is not None
    assert run.error.exception_type == "MalformedIntent"
    assert run.error.error_class is ErrorClass.REASONING
    assert run.error.disclosed
    assert reached(reg, "news_sentiment") == 0
    assert kinds(run).count(ExecEventKind.MALFORMED_INTENT) == 2


async def test_an_unavailable_tool_is_rejected_before_it_can_be_called() -> None:
    reg = make_registry(disabled=("web_search",))
    model = llm(call("web_search"), call("financial_data_api"), finish())
    run = await build(model, reg).run_step(STEP)
    assert "cannot be called right now" in model.prompts[1]
    assert reached(reg, "web_search") == 0
    assert run.status is StepStatus.DONE


# ---------------------------------------------------------------------------- premature termination
async def test_finishing_before_observing_is_turned_back_once() -> None:
    reg = make_registry()
    model = llm(finish("I already know it."), call("web_search"), finish("Now observed [E1]."))
    run = await build(model, reg).run_step(STEP)
    assert ExecEventKind.PREMATURE_FINISH_REJECTED in kinds(run)
    assert "finished without any observation" in model.prompts[1]
    assert run.status is StepStatus.DONE
    assert run.observations == 1


async def test_finishing_without_observing_twice_fails_the_step() -> None:
    reg = make_registry()
    run = await build(llm(finish("a"), finish("b")), reg).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert run.error is not None
    assert run.error.exception_type == "PrematureTermination"
    assert not run.calls


async def test_abandoning_with_nothing_observed_fails_and_discloses() -> None:
    run = await build(llm(abandon("no data exists")), make_registry()).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert run.error is not None
    assert "no data exists" in run.error.message
    assert run.error.disclosed
    assert ExecEventKind.STEP_ABANDONED in kinds(run)


async def test_abandoning_after_an_observation_keeps_it_as_a_partial_result() -> None:
    reg = make_registry()
    run = await build(
        llm(call("web_search"), abandon("the second source had nothing")), reg
    ).run_step(STEP)
    assert run.status is StepStatus.DONE
    assert (run.summary or "").startswith("partial:")
    assert run.observations == 1


async def test_the_iteration_cap_bounds_the_loop() -> None:
    reg = make_registry()
    model = llm(call("web_search", "a"), call("web_search", "b"), call("web_search", "c"), finish())
    run = await build(model, reg).run_step(STEP)
    assert run.iterations == 3
    assert len(model.prompts) == 3
    assert ExecEventKind.ITERATION_CAP in kinds(run)
    assert run.status is StepStatus.DONE
    assert "iteration cap" in (run.summary or "")


async def test_the_iteration_cap_with_nothing_observed_fails() -> None:
    reg = make_registry(failing=("web_search",))
    model = llm(call("web_search", "a"), call("web_search", "b"), call("web_search", "c"))
    run = await build(model, reg).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert run.error is not None
    assert run.error.exception_type == "IterationCap"


# ---------------------------------------------------------- model failures and tokens
async def test_a_model_outage_fails_the_step_without_calling_a_tool() -> None:
    reg = make_registry()
    model = llm(LLMUnavailableError("503", provider="p", model="m"))
    run = await build(model, reg).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert not run.calls
    assert run.error is not None
    assert run.error.error_class is ErrorClass.TRANSIENT
    assert ExecEventKind.LLM_FAILED in kinds(run)


async def test_model_tokens_are_charged_to_the_task_budget() -> None:
    reg = make_registry()
    budget = task_budget()
    model = llm(call("web_search"), finish(), tokens=250)
    run = await build(model, reg, budget=budget).run_step(STEP)
    assert run.tokens_used == 500
    assert budget.budgets.tokens_used == 500


# ---------------------------------------------------------------------------- budget
async def test_an_exhausted_call_budget_stops_the_step_and_keeps_what_was_observed() -> None:
    reg = make_registry()
    budget = task_budget(calls=1)
    model = llm(call("web_search", "a"), call("financial_data_api", "b"), finish())
    run = await build(model, reg, budget=budget).run_step(STEP)
    assert reached(reg, "financial_data_api") == 0  # the second call was never attempted
    assert run.budget_exhausted
    assert run.status is StepStatus.DONE
    assert (run.summary or "").startswith("partial:")
    assert "budget" in (run.summary or "")
    assert ExecEventKind.BUDGET_EXHAUSTED in kinds(run)


async def test_a_spent_budget_before_any_call_fails_the_step() -> None:
    reg = make_registry()
    budget = task_budget(calls=1)
    budget.begin_call()  # the single call is already used
    run = await build(llm(call("web_search")), reg, budget=budget).run_step(STEP)
    assert run.status is StepStatus.FAILED
    assert run.budget_exhausted
    assert run.error is not None
    assert run.error.error_class is ErrorClass.QUOTA
    assert reached(reg, "web_search") == 0


async def test_a_spent_deadline_stops_the_step() -> None:
    reg = make_registry()
    budget = task_budget()
    budget.budgets.deadline = datetime(2026, 1, 1, tzinfo=UTC)  # long past the fixed clock
    run = await build(llm(call("web_search")), reg, budget=budget).run_step(STEP)
    assert run.budget_exhausted
    assert "deadline" in (run.error.message if run.error else "")


# ---------------------------------------------------------------------------- memory
async def seeded_memory(tmp_path: Path, passages: int) -> tuple[Rig, LongTermMemory]:
    from tests.unit.ltm_support import seed_transcript, service
    from tests.unit.memory_support import make_rig

    rig = make_rig(tmp_path)
    await seed_transcript(rig, "BRVO", passages)
    return rig, service(rig)


def transcript_call(ticker: str = "BRVO") -> dict[str, Any]:
    return turn(
        action="call_tool",
        tool="earnings_transcript",
        tool_args_json=json.dumps({"ticker": ticker, "quarter": "Q4", "year": 2026}),
        need="the call",
        expected_output="transcript",
    )


TRANSCRIPT_STEP = step("s1", ("earnings_transcript", "web_search"), subject_tickers=("BRVO",))


async def test_memory_that_can_answer_replaces_the_call(tmp_path: Path) -> None:
    rig, memory = await seeded_memory(tmp_path, 3)
    reg = make_registry(extra=(transcript_tool(),))
    run = await build(
        llm(transcript_call(), finish("From memory [E1].")), reg, memory=memory
    ).run_step(TRANSCRIPT_STEP)
    assert reached(reg, "earnings_transcript") == 0  # no external call
    assert run.status is StepStatus.SATISFIED_BY_MEMORY
    [sub] = run.substitutions
    assert sub.tool == "earnings_transcript"
    assert len(sub.evidence_ids) == 3
    assert run.thoughts[0].memory_checked
    assert (run.thoughts[0].memory_result or "").startswith("hit")
    assert ExecEventKind.MEMORY_SUBSTITUTION in kinds(run)
    assert run.calls == ()
    assert run.observations == 1
    snap = memory.ledger.snapshot()
    assert snap.external_calls == {}
    assert snap.calls_avoided == {"earnings_transcript": 1}
    rig.structured.close()


async def test_a_memory_miss_makes_the_call_and_counts_it(tmp_path: Path) -> None:
    rig, memory = await seeded_memory(tmp_path, 2)  # two passages: not enough to be "the call"
    reg = make_registry(extra=(transcript_tool(),))
    run = await build(llm(transcript_call(), finish()), reg, memory=memory).run_step(
        TRANSCRIPT_STEP
    )
    assert reached(reg, "earnings_transcript") == 1
    assert run.status is StepStatus.DONE
    assert run.substitutions == ()
    thought = run.thoughts[0]
    assert thought.memory_checked
    assert (thought.memory_result or "").startswith("miss")
    assert memory.ledger.snapshot().external_calls == {"earnings_transcript": 1}
    rig.structured.close()


async def test_a_repeat_of_a_memory_answered_call_is_a_duplicate_too(tmp_path: Path) -> None:
    rig, memory = await seeded_memory(tmp_path, 3)
    reg = make_registry(extra=(transcript_tool(),))
    model = llm(transcript_call(), transcript_call(), finish())
    run = await build(model, reg, memory=memory).run_step(TRANSCRIPT_STEP)
    assert reached(reg, "earnings_transcript") == 0
    assert len(run.substitutions) == 1
    assert ExecEventKind.DUPLICATE_CALL in kinds(run)
    rig.structured.close()


async def test_a_tool_memory_cannot_replace_is_still_checked_and_then_called(
    tmp_path: Path,
) -> None:
    rig, memory = await seeded_memory(tmp_path, 3)
    reg = make_registry()
    run = await build(llm(call("web_search"), finish()), reg, memory=memory).run_step(STEP)
    assert reached(reg, "web_search") == 1
    assert run.thoughts[0].memory_checked  # the lookup was made and said no
    rig.structured.close()


# ---------------------------------------------------------------------------- tracing
async def test_a_step_leaves_step_thought_and_tool_call_spans_nested_in_order() -> None:
    reg = make_registry()
    tracer = Tracer(trace_id="tr_test")
    run = await build(llm(call("web_search"), finish()), reg, tracer=tracer).run_step(STEP)
    spans = tracer.spans
    by_kind = {k: [s for s in spans if s.kind is k] for k in SpanKind}
    [step_span] = by_kind[SpanKind.STEP]
    thoughts = by_kind[SpanKind.THOUGHT]
    [tool_span] = by_kind[SpanKind.TOOL_CALL]
    assert step_span.name == "s1"
    assert step_span.attrs["status"] == str(StepStatus.DONE)
    assert [t.name for t in thoughts] == ["s1#1", "s1#2"]
    assert all(t.parent_id == step_span.span_id for t in thoughts)
    assert tool_span.parent_id == thoughts[0].span_id
    assert tool_span.name == "web_search"
    assert thoughts[0].attrs["chosen_tool"] == "web_search"
    assert thoughts[0].attrs["fingerprint"]
    assert run.status is StepStatus.DONE


async def test_a_blocked_duplicate_is_a_guard_span_and_not_a_tool_call_span() -> None:
    reg = make_registry()
    tracer = Tracer(trace_id="tr_test")
    model = llm(call("web_search"), call("web_search"), finish())
    await build(model, reg, tracer=tracer).run_step(STEP)
    spans = tracer.spans
    assert sum(s.kind is SpanKind.TOOL_CALL for s in spans) == 1
    [guard] = [s for s in spans if s.kind is SpanKind.GUARD]
    assert guard.name == "duplicate_call"
    assert guard.attrs["tool"] == "web_search"
    assert guard.attrs["blocked_total"] == 1


async def test_memory_reads_are_spans(tmp_path: Path) -> None:
    rig, memory = await seeded_memory(tmp_path, 3)
    reg = make_registry(extra=(transcript_tool(),))
    tracer = Tracer(trace_id="tr_test")
    await build(llm(transcript_call(), finish()), reg, memory=memory, tracer=tracer).run_step(
        TRANSCRIPT_STEP
    )
    [read] = [s for s in tracer.spans if s.kind is SpanKind.MEMORY_READ]
    assert read.name == "earnings_transcript"
    assert read.attrs["hit"] is True
    rig.structured.close()
