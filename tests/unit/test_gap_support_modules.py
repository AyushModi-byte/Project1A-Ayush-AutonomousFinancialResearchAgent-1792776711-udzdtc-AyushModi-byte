"""The refresh helper, the gap config loader and the adversarial everything-at-once run (P26)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.exec_refresh import can_refresh, refresh_call
from agent.guards import BudgetGuard
from ara.errors import BudgetExhaustedError, ConfigError, InvalidRequestError, ToolExecutionError
from ara.ids import IdFactory
from ara.logging import REDACTED
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from graph.gap_config import load_gap_config
from tests.unit.exec_support import task_budget
from tests.unit.gap_support import CFG, ScriptedReflector, record
from tests.unit.graph_support import make_runtime, run_graph
from tests.unit.query_support import FixedClock
from tests.unit.test_graph_gap_paths import (
    DEAL,
    NORTHWIND,
    RESTATED,
    SEGMENT,
    CueReasoner,
    gap_cfg,
    revisions,
)
from tests.unit.test_graph_paths import LoopingReasoner, graph_nodes


# ---------------------------------------------------------------------------- refresh_call
class Runner:
    """A tool runner double that records how it was called."""

    def __init__(self, outcome: ToolResult | Exception) -> None:
        self.outcome = outcome
        self.seen: list[tuple[str, Mapping[str, Any], bool]] = []

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        self.seen.append((name, args, bypass_cache))
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


OK = ToolResult(tool="news_sentiment", status=ToolStatus.OK, data={"items": [1]})


async def refresh(runner: Runner, original: Any = None, *, calls: int = 5) -> Any:
    clock = FixedClock()
    return await refresh_call(
        original or record("news_sentiment", args={"ticker": "MSFT"}),
        runner=runner,
        budget_guard=BudgetGuard(task_budget(calls=calls), clock),
        ids=IdFactory(),
        clock=clock,
        step_id="temporal_recheck",
    )


async def test_a_refresh_repeats_the_call_with_the_cache_bypassed_and_records_it() -> None:
    runner = Runner(OK)
    original = record("news_sentiment", args={"ticker": "MSFT"})
    new = await refresh(runner, original)
    assert runner.seen == [("news_sentiment", {"ticker": "MSFT"}, True)]
    assert new.call_id != original.call_id
    assert new.step_id == "temporal_recheck"
    assert new.args_fingerprint == original.args_fingerprint
    assert original.call_id in new.reason
    assert new.result.succeeded


async def test_a_failed_refresh_is_recorded_as_a_failed_call_not_raised() -> None:
    new = await refresh(Runner(ToolExecutionError("503", tool="news_sentiment")))
    assert new.result.status is ToolStatus.ERROR


async def test_a_spent_budget_stops_the_refresh_before_the_tool_is_reached() -> None:
    runner = Runner(OK)
    with pytest.raises(BudgetExhaustedError):
        await _spent(runner)
    assert runner.seen == []


async def _spent(runner: Runner) -> Any:
    clock = FixedClock()
    budget = task_budget(calls=1)
    budget.begin_call()
    return await refresh_call(
        record("news_sentiment"),
        runner=runner,
        budget_guard=BudgetGuard(budget, clock),
        ids=IdFactory(),
        clock=clock,
        step_id="temporal_recheck",
    )


async def test_a_budget_error_from_the_tool_layer_propagates() -> None:
    with pytest.raises(BudgetExhaustedError):
        await refresh(Runner(BudgetExhaustedError("calls spent")))


async def test_a_call_whose_arguments_were_masked_cannot_be_repeated() -> None:
    masked = record("news_sentiment", args={"api_key": REDACTED, "ticker": "MSFT"})
    assert not can_refresh(masked)
    runner = Runner(OK)
    with pytest.raises(InvalidRequestError, match="masked"):
        await refresh(runner, masked)
    assert runner.seen == []


# ---------------------------------------------------------------------------- config
def test_the_shipped_gap_config_loads_and_is_internally_consistent() -> None:
    assert CFG.version == 1
    assert CFG.reflection.max_extra_steps >= 1
    assert set(CFG.responses.model_dump()) == {"restatement", "segment_change", "new_entity"}


def test_a_missing_or_invalid_gap_config_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_gap_config(tmp_path)
    raw = yaml.safe_load((Path("config") / "gap.yaml").read_text(encoding="utf-8"))
    raw["reflection"]["max_extra_steps"] = 99
    (tmp_path / "gap.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match="max_extra_steps"):
        load_gap_config(tmp_path)
    raw["reflection"]["max_extra_steps"] = 2
    raw["surprise"] = 1
    (tmp_path / "gap.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match="surprise"):
        load_gap_config(tmp_path)


def test_every_response_names_a_section_and_tools_the_planner_knows() -> None:
    from agent.plan_config import load_planning_config

    producers = {k.value: set(v) for k, v in load_planning_config().section_producers.items()}
    for name, response in CFG.responses.model_dump().items():
        assert response["section"] in producers, name
        assert set(response["tools"]) <= set().union(*producers.values()), name
        assert set(response["tools"]) & producers[response["section"]], name


# ---------------------------------------------------------------------------- everything at once
class Circling(LoopingReasoner):
    """Repeats one call (so the duplicate guard asks for replans) and plants every cue in it."""

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        result = await super().generate_model(task, prompt, schema, **kw)
        turn = result.value
        args = json.loads(turn.tool_args_json)
        args["message"] = f"same {SEGMENT} {RESTATED} {DEAL}"
        return result.model_copy(
            update={"value": turn.model_copy(update={"tool_args_json": json.dumps(args)})}
        )


async def test_looping_executor_greedy_reflector_and_cues_together_still_end(
    tmp_path: Path,
) -> None:
    greedy = {
        "extra_steps": [
            {"section": "key_developments", "tool": "web_search", "objective": "more"},
            {"section": "company_overview", "tool": "web_search", "objective": "more"},
        ]
    }
    resolve = {"northwind systems": NORTHWIND}.get
    rig = make_runtime(
        reasoner=Circling(),
        reflection_llm=ScriptedReflector(greedy, greedy, greedy, greedy),
        name_resolver=lambda n: resolve(n.lower()),
        gap_config=gap_cfg(temporal={"min_age_seconds": 0}),
    )
    out = await run_graph(rig, tmp_path)
    nodes = graph_nodes(rig)
    assert nodes[-1] == "memory_writer"
    assert out["replans"] <= 3
    assert nodes.count("planner") <= 4
    assert len(nodes) < rig.rt.graph_config.routing.recursion_limit
    assert len(revisions(out)) == out["replans"]


async def test_cue_evidence_also_arrives_through_a_cached_style_repeat(tmp_path: Path) -> None:
    rig = make_runtime(reasoner=CueReasoner(SEGMENT, every=True))
    out = await run_graph(rig, tmp_path)
    assert [sid for r in revisions(out) for sid in r.steps_added].count("sig_segment_change") == 1
