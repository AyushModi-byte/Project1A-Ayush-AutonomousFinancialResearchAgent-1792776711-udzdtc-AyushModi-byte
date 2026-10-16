"""Graph building blocks, each on its own: config, state, placeholders, checkpoint, summary,
episode, driver and the node instrumentation (P25)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
import structlog.testing
import yaml

from ara.config import project_root
from ara.errors import ConfigError, GraphStateError, InvalidRequestError
from ara.models.enums import ReportSection, SpanKind, SpanStatus
from ara.models.planning import Budgets
from ara.models.state import ResearchState
from graph.build import EDGES, build_graph
from graph.checkpoint import checkpoint_config, msgpack_allowlist, open_checkpointer
from graph.config import load_graph_config
from graph.driver import run_to_completion
from graph.episode import episode_from_state
from graph.instrument import adopt_budget, instrument
from graph.nodes import NODE_NAMES, build_nodes
from graph.placeholders import PLACEHOLDERS, not_yet_implemented
from graph.runtime import OFFLINE_REPLAY
from graph.state import GraphState, control_fields, need
from graph.summary import render_summary, state_to_json
from tests.unit.graph_support import MICROSOFT, initial, make_runtime, run_config, run_graph

ROOT = project_root()


# ---------------------------------------------------------------------------- config
def test_the_shipped_graph_config_bounds_every_cycle() -> None:
    cfg = load_graph_config()
    assert cfg.routing.max_replans >= 1
    assert cfg.routing.max_plan_repairs >= 1
    assert cfg.routing.max_corrections == 2  # Blueprint §2: "attempts < 2"
    assert cfg.routing.recursion_limit >= 100
    assert cfg.checkpoint.filename.endswith(".sqlite")


RAW = yaml.safe_load((ROOT / "config" / "graph.yaml").read_text("utf-8"))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r["routing"].update(max_replans=-1), "max_replans"),
        (lambda r: r["routing"].update(max_replans=11), "max_replans"),
        (lambda r: r["routing"].update(recursion_limit=10), "recursion_limit"),
        (lambda r: r["routing"].pop("max_corrections"), "max_corrections"),
        (lambda r: r.update(surprise=1), "surprise"),
        (lambda r: r["checkpoint"].update(filename=""), "filename"),
    ],
)
def test_an_invalid_graph_config_is_a_configuration_error(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    mutate(raw)
    (tmp_path / "graph.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_graph_config(tmp_path)


def test_a_missing_graph_config_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_graph_config(tmp_path)


# ---------------------------------------------------------------------------- state
def test_the_graph_state_extends_the_blueprint_state_without_changing_it() -> None:
    assert set(ResearchState.__annotations__) <= set(GraphState.__annotations__)
    assert control_fields() == {
        "analysis",
        "decision",
        "plan_context",
        "ranked_hints",
        "plan_method",
        "plan_valid",
        "plan_repairs",
        "replans",
        "replan_reason",
        "route",
        "route_reason",
        "replan_steps",
        "signals_handled",
        "reflected",
        "reflection",
        "section_confidence",
        "temporal_checked",
        "temporal_stamps",
        "degrade_reason",
        "corrections",
        "comparability",
        "confidence",
        "bundle",
        "degradation",
        "claim_fixes",
        "pending_fixes",
        "verified_claims",
        "verification_appendix",
        "step_runs",
        "coverage_report",
        "verification_status",
        "cited_evidence",
        "mode",
    }


def test_need_returns_a_present_field_and_names_a_missing_one() -> None:
    assert need({"plan_method": "default"}, "plan_method") == "default"
    with pytest.raises(GraphStateError, match="'analysis'"):
        need({}, "analysis")
    with pytest.raises(GraphStateError):
        need({"analysis": None}, "analysis")


# ---------------------------------------------------------------------------- placeholders
def test_every_placeholder_is_a_node_and_is_listed_in_the_debt_register() -> None:
    debt = (ROOT / "docs" / "TECHNICAL_DEBT.md").read_text("utf-8")
    assert set(PLACEHOLDERS) <= set(NODE_NAMES)
    for spec in PLACEHOLDERS.values():
        assert spec.debt in debt, spec.node


def test_a_placeholder_returns_only_an_explicit_not_yet_implemented_note() -> None:
    for node in PLACEHOLDERS:
        note = not_yet_implemented(node)
        assert note.cause.startswith("not_yet_implemented:")
        assert node in note.cause
        assert PLACEHOLDERS[node].replaced_by in note.cause
        assert note.confidence_delta == 0.0


def test_an_unknown_placeholder_is_an_error() -> None:
    with pytest.raises(KeyError):
        not_yet_implemented("planner")


async def test_the_corrector_folds_pending_repairs_and_counts_the_round() -> None:
    from graph.nodes_verify import corrector

    delta = await corrector()({"corrections": 1})
    assert delta == {"claim_fixes": {}, "pending_fixes": {}, "corrections": 2}


# ---------------------------------------------------------------------------- topology
def test_the_compiled_graph_has_exactly_the_blueprint_nodes_and_edges() -> None:
    rig = make_runtime()
    graph = build_graph(rig.rt)
    drawn = graph.get_graph()
    nodes = set(drawn.nodes) - {"__start__", "__end__"}
    assert nodes == set(NODE_NAMES)
    edges = {(e.source, e.target) for e in drawn.edges}
    assert ("__start__", "intake") in edges
    assert ("memory_writer", "__end__") in edges
    for pair in EDGES:
        assert pair in edges
    conditional = {
        "disambiguator": {"clarify", "memory_recall"},
        "plan_validator": {"step_selector", "planner", "synthesizer"},
        "step_selector": {"executor", "gap_checker"},
        "gap_checker": {"step_selector", "planner", "temporal_recheck", "synthesizer"},
        "verifier": {"corrector", "reporter"},
    }
    for source, targets in conditional.items():
        assert {t for s, t in edges if s == source} == targets


def test_the_node_table_rejects_a_reordered_or_incomplete_node_list() -> None:
    rig = make_runtime()
    assert list(build_nodes(rig.rt)) == list(NODE_NAMES)


def test_the_only_interrupt_in_the_package_is_the_clarify_node() -> None:
    sources = {p.name: p.read_text("utf-8") for p in (ROOT / "graph").glob("*.py")}
    users = [name for name, text in sources.items() if "interrupt(" in text and name != "build.py"]
    assert users == ["nodes_front.py"]
    assert "interrupt_before" not in sources["build.py"].replace("``interrupt_before``", "")
    assert "interrupt_after" not in sources["build.py"].replace("``interrupt_after``", "")


# ---------------------------------------------------------------------------- checkpoint
def test_the_allow_list_names_the_state_types_and_nothing_foreign() -> None:
    allowed = msgpack_allowlist()
    assert ("ara.models.planning", "Request") in allowed
    assert ("ara.models.enums", "StepStatus") in allowed
    assert ("agent.exec_models", "StepRun") in allowed
    assert len(allowed) == len(set(allowed))
    assert all(
        module.split(".")[0]
        in {"ara", "agent", "memory", "tools", "synthesis", "verification", "graph"}
        for module, _ in allowed
    )


def test_the_checkpoint_thread_is_the_session_and_an_empty_session_is_refused() -> None:
    cfg = checkpoint_config("ses_abc", 123)
    assert cfg["configurable"]["thread_id"] == "ses_abc"
    assert cfg["recursion_limit"] == 123
    with pytest.raises(ConfigError):
        checkpoint_config("")


async def test_opening_the_checkpoint_creates_its_directory_and_file(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "c.sqlite"
    async with open_checkpointer(target):
        pass
    assert target.exists()


# ---------------------------------------------------------------------------- instrument
async def test_a_node_that_raises_is_recorded_on_its_span_and_propagates() -> None:
    rig = make_runtime()

    async def boom(state: GraphState) -> dict[str, Any]:
        raise RuntimeError("boom")

    wrapped = instrument(rig.rt, "boom", SpanKind.NODE, boom)
    with pytest.raises(RuntimeError, match="boom"):
        await wrapped({})
    [span] = rig.tracer.spans
    assert span.status is SpanStatus.ERROR
    assert span.component == "graph"


async def test_instrumentation_adds_latency_budget_and_token_attribution() -> None:
    rig = make_runtime()

    async def spend(state: GraphState) -> dict[str, Any]:
        rig.budget.add_tokens(40)
        return {"plan_method": "x"}

    out = await instrument(rig.rt, "spend", SpanKind.NODE, spend)({})
    assert out["plan_method"] == "x"
    assert out["latency"] == {"spend": 0}
    assert out["token_usage"]["spend"].total_tokens == 40
    assert out["budgets"].tokens_used == 40
    assert out["budgets"] is not rig.budget.budgets  # a snapshot, not the live object
    assert rig.tracer.spans[0].attrs["model_usage"] == 40


async def test_the_state_delta_is_logged_by_key_and_size_never_by_value() -> None:
    rig = make_runtime()

    async def node(state: GraphState) -> dict[str, Any]:
        return {"query_raw": "a secret-looking client name", "tool_calls": ()}

    with structlog.testing.capture_logs() as logs:
        await instrument(rig.rt, "n", SpanKind.NODE, node)({})
    [line] = [e for e in logs if e["event"] == "state_delta"]
    assert line["node"] == "n"
    assert "query_raw" in line["changed"]
    assert line["sizes"]["query_raw"] == len("a secret-looking client name")
    assert "secret-looking" not in json.dumps(line, default=str)


def test_adopting_a_checkpointed_budget_carries_the_spend_into_a_fresh_process() -> None:
    rig = make_runtime()
    saved = Budgets(
        max_logical_calls=9,
        max_attempts=18,
        max_tokens=500,
        logical_calls_used=4,
        attempts_used=6,
        tokens_used=123,
        degraded=True,
    )
    adopt_budget(rig.rt, saved)
    live = rig.rt.budget.budgets
    assert (live.max_logical_calls, live.logical_calls_used, live.tokens_used) == (9, 4, 123)
    assert live.degraded
    adopt_budget(rig.rt, None)  # no snapshot: nothing changes
    assert rig.rt.budget.budgets.logical_calls_used == 4


def test_a_process_that_is_already_ahead_of_the_checkpoint_keeps_its_own_spend() -> None:
    rig = make_runtime()
    rig.rt.budget.add_tokens(300)
    behind = rig.rt.budget.budgets.model_copy(update={"tokens_used": 100})
    adopt_budget(rig.rt, behind)
    assert rig.rt.budget.budgets.tokens_used == 300


# ---------------------------------------------------------------------------- driver
async def test_the_driver_reports_each_node_and_returns_the_checkpointed_state(
    tmp_path: Path,
) -> None:
    rig = make_runtime()
    seen: list[str] = []
    async with open_checkpointer(tmp_path / "d.sqlite") as saver:
        graph = build_graph(rig.rt, saver)
        state = await run_to_completion(
            graph, initial(), run_config(), on_update=lambda node, _: seen.append(node)
        )
    assert seen[0] == "intake"
    assert seen[-1] == "memory_writer"
    assert state["query_raw"] == MICROSOFT
    assert state["step_status"]


async def test_a_pause_with_no_one_to_answer_is_an_error_not_a_hang(tmp_path: Path) -> None:
    from graph.runtime import RunOptions
    from tests.unit.disambig_support import MARKETS

    rig = make_runtime(MARKETS, options=RunOptions(interactive=True))
    async with open_checkpointer(tmp_path / "p.sqlite") as saver:
        graph = build_graph(rig.rt, saver)
        with pytest.raises(InvalidRequestError, match="clarifying answer"):
            await run_to_completion(graph, initial(MARKETS), run_config())


async def test_the_driver_resumes_with_the_answer_it_is_given(tmp_path: Path) -> None:
    from graph.runtime import RunOptions
    from tests.unit.disambig_support import MARKETS

    asked: list[tuple[str, list[str]]] = []

    async def answer(question: str, options: list[str]) -> str:
        asked.append((question, options))
        return "2"

    rig = make_runtime(MARKETS, options=RunOptions(interactive=True))
    async with open_checkpointer(tmp_path / "a.sqlite") as saver:
        graph = build_graph(rig.rt, saver)
        state = await run_to_completion(graph, initial(MARKETS), run_config(), answer=answer)
    assert len(asked) == 1
    assert "Which did you mean?" in asked[0][0]
    decision = state["decision"]
    assert decision is not None
    assert decision.chosen == asked[0][1][1]  # the second option, as answered


# ---------------------------------------------------------------------------- episode and summary
async def test_the_episode_is_read_off_the_run(tmp_path: Path) -> None:
    out = await run_graph(make_runtime(), tmp_path)
    from tests.unit.query_support import NOW

    episode = episode_from_state(out, NOW)
    assert episode.session_id == out["session_id"]
    assert episode.query_signature.query_type == "company_profile"
    assert set(episode.tool_sequence) == {c.tool for c in out["tool_calls"]}
    assert sum(o.calls for o in episode.outcomes) == len(out["tool_calls"])
    assert episode.metrics == {}
    assert episode.quality_score is None


async def test_the_summary_states_the_mode_and_that_it_is_the_run_record(tmp_path: Path) -> None:
    out = await run_graph(make_runtime(), tmp_path)
    text = render_summary(out)
    assert "Test run" in text
    assert "the run record, not the report" in text
    assert MICROSOFT in text
    for spec in PLACEHOLDERS.values():
        assert spec.node in text or spec.replaced_by in text
    replay = render_summary({**out, "mode": OFFLINE_REPLAY}, absent_tools=("fact_checker",))
    assert "OFFLINE REPLAY" in replay
    assert "fact_checker" in replay


async def test_the_state_dump_is_valid_json_with_models_and_enums_expanded(
    tmp_path: Path,
) -> None:
    out = await run_graph(make_runtime(), tmp_path)
    data = json.loads(state_to_json(out))
    assert data["query_raw"] == MICROSOFT
    assert data["step_status"]["s1"] == "done"
    assert data["request"]["urgency"] == "standard"
    assert isinstance(data["call_fingerprints"], list)


def test_a_state_with_no_plan_summarises_without_error() -> None:
    text = render_summary({"query_raw": "q", "mode": "live"})
    assert "No plan was produced." in text
    assert "Live run" in text
    assert ReportSection.DATA_LIMITATIONS.value not in text


async def test_an_episode_of_a_state_with_no_recorded_plan_method_says_unknown(
    tmp_path: Path,
) -> None:
    from tests.unit.query_support import NOW

    out = await run_graph(make_runtime(), tmp_path)
    stripped = {k: v for k, v in out.items() if k != "plan_method"}
    episode = episode_from_state(stripped, NOW)  # type: ignore[arg-type]
    assert episode.plan_summary.startswith("unknown plan with")
