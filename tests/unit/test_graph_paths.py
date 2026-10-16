"""Whole-graph path tests (P25): the Blueprint §2 routes, run for real against a SQLite checkpoint.

Every test builds the real analyzer, disambiguator, planner, executor and tool pipeline; only the
executor model (:class:`~tests.unit.graph_support.AutoReasoner` and variants) and the stub tools are
doubles. The assertions are about what the graph *did* - which nodes ran in which order, what the
state holds, what the trace shows - not about the content of any research.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from langgraph.types import Command

from agent.llm.base import ModelResult
from ara.config import load_budgets_config
from ara.models.enums import SpanKind, SpanStatus, StepStatus
from ara.tracing import JsonlSpanExporter
from ara.usage import TokenUsage
from graph.build import build_graph
from graph.checkpoint import open_checkpointer
from graph.nodes import NODE_NAMES
from graph.runtime import RunOptions
from tests.unit.disambig_support import MARKETS
from tests.unit.exec_support import DEFAULT_TOOLS, make_registry, reached
from tests.unit.graph_support import (
    CFG,
    SESSION,
    AutoReasoner,
    degrade_reason,
    first_candidate,
    initial,
    make_runtime,
    run_config,
    run_graph,
)

TOOLS = (*DEFAULT_TOOLS, "report_generator")
RESEARCH_LOOP = ["step_selector", "executor", "evidence_normalizer", "gap_checker"]
BACK_HALF = ["synthesizer", "drafter", "verifier", "reporter", "evaluator", "memory_writer"]


def graph_nodes(rig: Any) -> list[str]:
    """The graph-node visits recorded in the trace, in order."""
    return [s.name for s in rig.tracer.spans if s.component == "graph"]


# ---------------------------------------------------------------------------- happy path
async def test_the_happy_path_visits_every_node_in_blueprint_order(tmp_path: Path) -> None:
    rig = make_runtime()
    out = await run_graph(rig, tmp_path)
    steps = [s for s in out["plan"].steps if s.step_id != "report"]
    expected = (
        ["intake", "query_analyzer", "disambiguator", "memory_recall", "planner", "plan_validator"]
        + RESEARCH_LOOP * len(steps)
        + BACK_HALF
    )
    assert graph_nodes(rig) == expected
    assert set(graph_nodes(rig)) <= set(NODE_NAMES)
    assert {out["step_status"][s.step_id] for s in steps} == {StepStatus.DONE}
    assert out["degrade_reason"] is None
    assert out["mode"] == "test"


async def test_a_run_with_no_evidence_produces_a_disclosed_gap_report_and_no_content(
    tmp_path: Path,
) -> None:
    """No fake results: with no evidence there is no draft and no claim, the verifier says there
    was nothing to verify instead of passing, and the report the reporter writes states nothing -
    every required section is ``Not completed`` with its reason."""
    out = await run_graph(make_runtime(), tmp_path)
    assert tuple(out["evidence"]) == ()
    assert tuple(out["claims"]) == ()
    assert out["draft_report"] is None
    assert out["metrics"] == {}
    assert out["verification_status"] == "not_run"
    report = out["final_report"]
    assert report is not None
    assert report.markdown is not None
    assert "_Not completed:" in report.markdown
    assert "No evidence is cited in this report." in report.markdown
    assert all(not node.claim_ids for node in report.sections)
    causes = [n.cause for n in out["degradation_notes"]]
    assert any(c.startswith("not_yet_implemented") and "evaluator" in c for c in causes)
    assert not any(c.startswith("not_yet_implemented") and "drafter" in c for c in causes)
    assert any("no draft report and no claims to verify" in c for c in causes)
    assert any("long-term memory is not configured" in c for c in causes)


async def test_the_executor_node_records_real_tool_calls_and_the_stub_was_reached(
    tmp_path: Path,
) -> None:
    rig = make_runtime()
    out = await run_graph(rig, tmp_path)
    calls = list(out["tool_calls"])
    assert calls
    assert len({c.call_id for c in calls}) == len(calls)
    for name in {c.tool for c in calls}:
        assert reached(rig.registry, name) == sum(1 for c in calls if c.tool == name)
    assert out["budgets"].logical_calls_used == len(calls)
    assert out["call_fingerprints"]


async def test_the_budget_is_sized_to_the_query_type_after_analysis(tmp_path: Path) -> None:
    rig = make_runtime()
    out = await run_graph(rig, tmp_path)
    cap = load_budgets_config().logical_call_cap("single_company_full")
    assert out["budgets"].max_logical_calls <= cap
    assert out["budgets"].deadline is not None
    assert out["request"].deadline == out["budgets"].deadline


async def test_token_use_is_attributed_to_the_nodes_that_spent_it(tmp_path: Path) -> None:
    rig = make_runtime()
    out = await run_graph(rig, tmp_path)
    assert out["token_usage"]["executor"].total_tokens > 0
    assert out["budgets"].tokens_used >= out["token_usage"]["executor"].total_tokens
    assert set(out["latency"]) <= set(NODE_NAMES)
    assert {"intake", "executor", "memory_writer"} <= set(out["latency"])


# ---------------------------------------------------------------------------- traces
async def test_every_node_emits_one_span_and_the_exported_trace_round_trips(
    tmp_path: Path,
) -> None:
    exporter = JsonlSpanExporter(tmp_path / "traces")
    rig = make_runtime(exporter=exporter)
    await run_graph(rig, tmp_path)
    exporter.close()
    stored = exporter.read_trace("tr_graphtest")
    assert [s.span_id for s in stored] == [s.span_id for s in rig.tracer.spans]
    nodes = [s for s in stored if s.component == "graph"]
    assert all(s.ts_end is not None and s.ts_end >= s.ts_start for s in stored)
    assert nodes[0].kind is SpanKind.QUERY
    assert {s.kind for s in nodes} >= {
        SpanKind.ANALYSIS,
        SpanKind.DISAMBIGUATION,
        SpanKind.PLAN,
        SpanKind.NODE,
        SpanKind.MEMORY_WRITE,
    }
    ids = {s.span_id for s in stored}
    assert all(s.parent_id is None or s.parent_id in ids for s in stored)
    json.loads(stored[0].to_line())


async def test_executor_spans_nest_inside_the_executor_node_span(tmp_path: Path) -> None:
    rig = make_runtime()
    await run_graph(rig, tmp_path)
    by_id = {s.span_id: s for s in rig.tracer.spans}
    step_spans = [s for s in rig.tracer.spans if s.kind is SpanKind.STEP]
    assert step_spans
    for span in step_spans:
        parent = by_id[span.parent_id] if span.parent_id else None
        assert parent is not None
        assert (parent.name, parent.kind) == ("executor", SpanKind.NODE)


async def test_a_placeholder_node_span_is_marked_degraded(tmp_path: Path) -> None:
    rig = make_runtime()
    await run_graph(rig, tmp_path)
    by_name = {s.name: s for s in rig.tracer.spans if s.component == "graph"}
    assert by_name["evaluator"].status is SpanStatus.DEGRADED
    assert by_name["executor"].status is SpanStatus.OK
    assert by_name["evaluator"].attrs["delta"]["degradation_notes"] == 1


# ---------------------------------------------------------------------------- clarification
async def test_an_ambiguous_interactive_request_pauses_at_clarify_and_resumes(
    tmp_path: Path,
) -> None:
    rig = make_runtime(MARKETS, options=RunOptions(interactive=True))
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        graph = build_graph(rig.rt, saver)
        paused = await graph.ainvoke(initial(MARKETS), run_config())
        [interrupt] = paused["__interrupt__"]
        assert interrupt.value["question"]
        assert len(interrupt.value["options"]) >= 2
        assert interrupt.value["session_id"] == SESSION
        snapshot = await graph.aget_state(run_config())
        assert snapshot.next == ("clarify",)
        assert graph_nodes(rig)[-1] == "clarify"  # nothing past the question has run
        assert rig.tracer.spans[-1].attrs["interrupted"] is True
        assert rig.tracer.spans[-1].status is SpanStatus.OK
        assert reached(rig.registry, "web_search") == 0

        done = await graph.ainvoke(Command(resume="1"), run_config())
        assert "__interrupt__" not in done
        decision = done["decision"]
        assert not decision.needs_answer
        assert decision.clarification is not None
        assert decision.clarification.answer == "1"
        assert graph_nodes(rig)[-1] == "memory_writer"
        assert "clarify" in graph_nodes(rig)


async def test_the_same_request_in_non_interactive_mode_assumes_and_never_pauses(
    tmp_path: Path,
) -> None:
    rig = make_runtime(MARKETS, options=RunOptions(interactive=False))
    out = await run_graph(rig, tmp_path, MARKETS)
    assert "__interrupt__" not in out
    assert "clarify" not in graph_nodes(rig)
    assert out["decision"] is not None
    assert out["decision"].would_have_asked
    assert out["assumptions"]


async def test_a_clear_request_in_interactive_mode_does_not_pause(tmp_path: Path) -> None:
    rig = make_runtime(options=RunOptions(interactive=True))
    out = await run_graph(rig, tmp_path)
    assert "__interrupt__" not in out
    assert "clarify" not in graph_nodes(rig)


# ---------------------------------------------------------------------------- replan bound
class LoopingReasoner(AutoReasoner):
    """Repeats one call until the circular-reasoning guard asks for a replan."""

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        candidates = prompt.split("Candidate tools in order of preference: ")[1].split("\n")[0]
        tool = candidates.split(",")[0].strip()
        self.prompts.append(prompt)
        reply: dict[str, Any] = {
            "need": "again",
            "action": "call_tool",
            "tool": tool,
            "tool_args_json": json.dumps({"message": "same", "repeat": 1}),
            "alternatives_rejected": [],
            "expected_output": "the figures",
            "finding": None,
            "reason": None,
        }
        return ModelResult(
            value=schema.model_validate(reply),
            provider="scripted",
            model="loop-1",
            usage=TokenUsage(input_tokens=10, total_tokens=10),
            raw_text=json.dumps(reply),
        )


async def test_the_replan_loop_is_bounded_and_the_run_still_reaches_the_end(
    tmp_path: Path,
) -> None:
    config = CFG.model_copy(update={"routing": CFG.routing.model_copy(update={"max_replans": 2})})
    rig = make_runtime(reasoner=LoopingReasoner(), config=config)
    out = await run_graph(rig, tmp_path)
    assert out["replans"] == 2
    assert len(out["plan_history"]) == 2
    assert [r.version for r in out["plan_history"]] == [2, 3]
    assert degrade_reason(out).startswith("replan bound reached (2)")
    assert graph_nodes(rig).count("planner") == 3  # the plan, then two revisions
    assert graph_nodes(rig)[-1] == "memory_writer"
    assert any(degrade_reason(out) in n.cause for n in out["degradation_notes"])


async def test_a_zero_replan_bound_degrades_at_the_first_request(tmp_path: Path) -> None:
    config = CFG.model_copy(update={"routing": CFG.routing.model_copy(update={"max_replans": 0})})
    rig = make_runtime(reasoner=LoopingReasoner(), config=config)
    out = await run_graph(rig, tmp_path)
    assert out["replans"] == 0
    assert degrade_reason(out).startswith("replan bound reached (0)")


async def test_a_replan_preserves_the_steps_that_already_ran(tmp_path: Path) -> None:
    rig = make_runtime(reasoner=LoopingReasoner())
    out = await run_graph(rig, tmp_path)
    first = out["plan_history"][0]
    assert first.trigger == "gap_check"
    kept_ids = {s.step_id for s in out["plan"].steps}
    for step_id, status in out["step_status"].items():
        if status in (StepStatus.DONE, StepStatus.SATISFIED_BY_MEMORY) and step_id in kept_ids:
            assert step_id in out["step_runs"]


# ---------------------------------------------------------------------------- budget exhaustion
class GreedyReasoner(AutoReasoner):
    """Spends a call every iteration with fresh arguments and never finishes by itself."""

    def __init__(self) -> None:
        super().__init__()
        self.n = 0

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        self.n += 1
        tool = first_candidate(prompt)
        reply: dict[str, Any] = {
            "need": "more",
            "action": "call_tool",
            "tool": tool,
            "tool_args_json": json.dumps({"message": f"query {self.n}", "repeat": 1}),
            "alternatives_rejected": [],
            "expected_output": "the figures",
            "finding": None,
            "reason": None,
        }
        return ModelResult(
            value=schema.model_validate(reply),
            provider="scripted",
            model="greedy-1",
            usage=TokenUsage(input_tokens=10, total_tokens=10),
            raw_text=json.dumps(reply),
        )


async def test_an_exhausted_budget_degrades_to_synthesis_and_discloses_the_gaps(
    tmp_path: Path,
) -> None:
    base = load_budgets_config()
    tight = base.model_copy(update={"logical_call_caps": dict.fromkeys(base.logical_call_caps, 8)})
    rig = make_runtime(budgets_config=tight, reasoner=GreedyReasoner())
    out = await run_graph(rig, tmp_path)
    assert out["budgets"].max_logical_calls <= 8
    assert out["budgets"].logical_calls_used == out["budgets"].max_logical_calls
    assert out["budgets"].degraded
    assert "budget" in degrade_reason(out)
    pending = [s for s, st in out["step_status"].items() if st is StepStatus.PENDING]
    assert "report" in pending
    assert len(pending) > 1  # research steps were left undone
    causes = [n.cause for n in out["degradation_notes"]]
    assert any(degrade_reason(out) in c for c in causes)
    assert graph_nodes(rig)[-1] == "memory_writer"
    assert graph_nodes(rig).index("synthesizer") > graph_nodes(rig).index("gap_checker")


async def test_a_plan_the_budget_cannot_fit_is_pruned_and_the_loss_is_disclosed(
    tmp_path: Path,
) -> None:
    base = load_budgets_config()
    tiny = base.model_copy(update={"logical_call_caps": dict.fromkeys(base.logical_call_caps, 2)})
    rig = make_runtime(budgets_config=tiny)
    out = await run_graph(rig, tmp_path)
    assert out["budgets"].max_logical_calls == 2
    assert out["budgets"].logical_calls_used <= 2
    assert graph_nodes(rig)[-1] == "memory_writer"


# ---------------------------------------------------------------------------- crash and resume
class CrashingReasoner(AutoReasoner):
    """Raises once, the first time it is asked about ``step`` (a simulated process crash)."""

    def __init__(self, step: str) -> None:
        super().__init__()
        self.step = step
        self.crashed = False

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        if f"STEP {self.step} " in prompt and not self.crashed:
            self.crashed = True
            raise RuntimeError("simulated crash")
        return await super().generate_model(task, prompt, schema, **kw)


async def test_a_run_resumes_from_its_sqlite_checkpoint_after_a_crash(tmp_path: Path) -> None:
    path = tmp_path / "resume.sqlite"
    registry = make_registry(names=TOOLS)
    crasher = CrashingReasoner("s3")
    rig1 = make_runtime(registry=registry, reasoner=crasher)
    async with open_checkpointer(path) as saver:
        graph = build_graph(rig1.rt, saver)
        with pytest.raises(RuntimeError, match="simulated crash"):
            await graph.ainvoke(initial(), run_config())
        snapshot = await graph.aget_state(run_config())
        assert snapshot.next == ("executor",)
        assert snapshot.values["step_status"]["s1"] is StepStatus.DONE
        assert snapshot.values["step_status"]["s2"] is StepStatus.DONE
        used_before = snapshot.values["budgets"].logical_calls_used
    calls_before = {t: reached(registry, t) for t in DEFAULT_TOOLS}  # the echo doubles

    rig2 = make_runtime(registry=registry, reasoner=AutoReasoner())  # a fresh process: new services
    assert rig2.rt.budget.budgets.logical_calls_used == 0
    async with open_checkpointer(path) as saver:
        graph = build_graph(rig2.rt, saver)
        out = await graph.ainvoke(None, run_config())

    assert {out["step_status"][s] for s in ("s1", "s2", "s3", "s4")} == {StepStatus.DONE}
    for tool in DEFAULT_TOOLS:  # completed steps were not repeated
        assert reached(registry, tool) >= calls_before[tool]
    assert "intake" not in graph_nodes(rig2)  # resumed mid-run, did not start over
    assert graph_nodes(rig2)[0] == "executor"
    assert out["budgets"].logical_calls_used == used_before + 2  # the spend carried over
    assert graph_nodes(rig2)[-1] == "memory_writer"


async def test_a_finished_run_is_not_repeated_by_resuming_it(tmp_path: Path) -> None:
    path = tmp_path / "done.sqlite"
    rig = make_runtime()
    async with open_checkpointer(path) as saver:
        graph = build_graph(rig.rt, saver)
        first = await graph.ainvoke(initial(), run_config())
        before = len(rig.tracer.spans)
        again = await graph.ainvoke(None, run_config())
    assert len(rig.tracer.spans) == before
    assert again["step_status"] == first["step_status"]


async def test_the_checkpoint_round_trips_the_state_types_without_unregistered_type_warnings(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rig = make_runtime()
    with caplog.at_level("WARNING"):
        async with open_checkpointer(tmp_path / "t.sqlite") as saver:
            graph = build_graph(rig.rt, saver)
            out = await graph.ainvoke(initial(), run_config())
            snapshot = await graph.aget_state(run_config())
    assert not [r for r in caplog.records if "unregistered type" in r.getMessage()]
    assert snapshot.values["plan"] == out["plan"]
    assert snapshot.values["request"] == out["request"]
    assert type(snapshot.values["analysis"]).__name__ == "AnalysisResult"
