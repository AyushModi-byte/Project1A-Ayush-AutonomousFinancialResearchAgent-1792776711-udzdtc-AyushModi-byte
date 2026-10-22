"""The topology tables in ``graph.build`` are the compiled graph (P54): the diagram reads them."""

from __future__ import annotations

from pathlib import Path

from graph.build import CONDITIONAL_EDGES, EDGES, build_graph
from graph.checkpoint import open_checkpointer
from graph.nodes import NODE_NAMES
from graph.routing import (
    after_disambiguation,
    after_gap_check,
    after_plan_validation,
    after_step_selection,
    after_verification,
)
from graph.runtime import RunOptions
from tests.unit.disambig_support import MARKETS
from tests.unit.graph_support import make_runtime


async def test_the_edge_tables_are_exactly_the_compiled_graphs_edges(tmp_path: Path) -> None:
    rig = make_runtime(MARKETS, options=RunOptions(interactive=False))
    async with open_checkpointer(tmp_path / "c.sqlite") as saver:
        compiled = build_graph(rig.rt, saver).get_graph()
    actual = {(e.source, e.target) for e in compiled.edges}
    expected = {("__start__", "intake"), ("memory_writer", "__end__"), *EDGES}
    expected |= {(src, t) for src, _, targets in CONDITIONAL_EDGES for t in targets}
    assert actual == expected
    assert set(compiled.nodes) - {"__start__", "__end__"} == set(NODE_NAMES)


def test_every_conditional_edge_names_a_router_that_exists() -> None:
    routers = {
        f.__name__
        for f in (
            after_disambiguation,
            after_plan_validation,
            after_step_selection,
            after_gap_check,
            after_verification,
        )
    }
    assert {name for _, name, _ in CONDITIONAL_EDGES} == routers
