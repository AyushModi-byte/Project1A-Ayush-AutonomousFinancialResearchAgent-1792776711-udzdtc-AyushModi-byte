"""The evaluator node computes the run's automated metrics inside the run (P57; closes TD-137)."""

from __future__ import annotations

from pathlib import Path

import pytest

from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run
from graph.nodes import NODE_NAMES
from graph.placeholders import PLACEHOLDERS
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult, run_research
from tests.unit.graph_support import MICROSOFT

JUDGED = {"AD-1", "CS-1", "CS-3"}


def in_run(result: RunResult) -> dict[str, float | None]:
    return {str(getattr(k, "value", k)): v.value for k, v in result.state["metrics"].items()}


def test_no_graph_node_is_a_placeholder_any_more() -> None:
    assert PLACEHOLDERS == {}
    assert "evaluator" in NODE_NAMES


async def test_a_finished_run_carries_the_same_automated_metrics_the_script_computes_afterwards(
    tmp_path: Path,
) -> None:
    options = RunOptions(interactive=False, mode=OFFLINE_REPLAY)
    result = await run_research(MICROSOFT, options=options, output_dir=tmp_path, use_memory=False)
    metrics = in_run(result)
    assert {"FA-1", "FA-5", "CO-1", "CS-2"} <= set(metrics)
    assert all(value is not None for value in metrics.values())
    assert not JUDGED & set(metrics)  # judged metrics are left out, never estimated
    after = evaluate_run(tmp_path, engines=automated_engines())
    expected = {
        o.result.metric_id.value: o.result.value
        for o in after.outcomes
        if o.result.value is not None
    }
    assert metrics == pytest.approx(expected)


async def test_the_episode_stores_the_metrics_the_evaluator_published(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from ara.models.enums import MetricID
    from ara.models.runtime import MetricResult
    from graph.episode import episode_from_state
    from tests.unit.graph_support import make_runtime, run_graph

    out = await run_graph(make_runtime(), tmp_path)
    result = MetricResult(metric_id=MetricID("FA-1"), value=0.99, unit="ratio", method="auto")
    state = {**out, "metrics": {MetricID("FA-1"): result}}
    episode = episode_from_state(state, datetime(2026, 10, 23, tzinfo=UTC))  # type: ignore[arg-type]
    assert episode.metrics == {MetricID("FA-1"): 0.99}
