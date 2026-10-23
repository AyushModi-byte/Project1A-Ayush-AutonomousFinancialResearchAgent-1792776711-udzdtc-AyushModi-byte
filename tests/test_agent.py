"""Entry point for the agent (the blueprint names ``tests/test_agent.py``; P57).

Checks the agent as a whole: the graph has its nineteen nodes, and a complete offline run on the
recorded cassettes produces a tagged report, a trace and a state file with no network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from graph.nodes import NODE_NAMES
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import run_research
from tests.unit.graph_support import MICROSOFT


def test_the_graph_has_the_nineteen_nodes_in_blueprint_order() -> None:
    assert len(NODE_NAMES) == 19
    assert NODE_NAMES[0] == "intake"
    assert NODE_NAMES[-1] == "memory_writer"


@pytest.mark.slow
async def test_an_offline_end_to_end_run_writes_a_tagged_report_a_trace_and_a_state(
    tmp_path: Path,
) -> None:
    options = RunOptions(interactive=False, mode=OFFLINE_REPLAY)
    result = await run_research(MICROSOFT, options=options, output_dir=tmp_path, use_memory=False)
    report = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "Data Limitations" in report
    assert "FACT" in report or "CALCULATION" in report
    assert (tmp_path / "trace.jsonl").stat().st_size > 0
    assert (tmp_path / "state.json").stat().st_size > 0
    assert result.state["mode"] == OFFLINE_REPLAY


def test_failure_injection_has_the_blueprints_entry_point() -> None:
    from typer.testing import CliRunner

    from scripts.inject_failures import app

    help_text = CliRunner().invoke(app, ["--help"]).output
    assert "--inject-faults" in help_text
    assert "--seed" in help_text
