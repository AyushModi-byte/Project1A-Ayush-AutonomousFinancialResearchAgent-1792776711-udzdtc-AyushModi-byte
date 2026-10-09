"""Assemble the Blueprint §2 StateGraph (P25).

The topology lives here and only here. Each conditional edge names a router from
:mod:`graph.routing` and lists every node it may return, so LangGraph validates the targets at
compile time and the diagram in ``docs/graph.md`` can be generated from the same table.

**Interrupts.** The graph pauses in exactly one place - the ``clarify`` node, via
:func:`langgraph.types.interrupt` - and never with ``interrupt_before``/``interrupt_after``, so no
other node can stop a run waiting for a person. In non-interactive mode the disambiguator assumes
instead of asking, so ``clarify`` is simply never reached.

**Cycles.** ``planner <-> plan_validator``, ``gap_checker -> planner`` and ``verifier <->
corrector`` are the only loops, each bounded by ``config/graph.yaml`` (:mod:`graph.routing`).
"""

from __future__ import annotations

from functools import partial
from typing import Any, Final, cast

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph

from graph.nodes import build_nodes
from graph.routing import (
    after_disambiguation,
    after_gap_check,
    after_plan_validation,
    after_step_selection,
    after_verification,
)
from graph.runtime import GraphRuntime
from graph.state import GraphState

__all__ = ["EDGES", "build_graph"]

#: Unconditional edges in flow order. ``START -> intake`` is added by the builder.
EDGES: Final[tuple[tuple[str, str], ...]] = (
    ("intake", "query_analyzer"),
    ("query_analyzer", "disambiguator"),
    ("clarify", "memory_recall"),
    ("memory_recall", "planner"),
    ("planner", "plan_validator"),
    ("executor", "evidence_normalizer"),
    ("evidence_normalizer", "gap_checker"),
    ("temporal_recheck", "synthesizer"),
    ("synthesizer", "drafter"),
    ("drafter", "verifier"),
    ("corrector", "verifier"),
    ("reporter", "evaluator"),
    ("evaluator", "memory_writer"),
)


def build_graph(
    rt: GraphRuntime, checkpointer: BaseCheckpointSaver[Any] | None = None
) -> CompiledStateGraph[GraphState, Any, Any, Any]:
    """Build and compile the research graph over ``rt``.

    Args:
        rt: The injected services. The graph holds no other dependency.
        checkpointer: Where state is saved after every superstep; ``None`` disables resume (and
            therefore the clarification interrupt, which needs somewhere to wait).
    """
    routing = rt.graph_config.routing
    graph: StateGraph[GraphState, Any, Any, Any] = StateGraph(GraphState)
    for name, node in build_nodes(rt).items():
        graph.add_node(name, cast("Any", node))  # LangGraph infers its input type from the hint

    graph.add_edge(START, "intake")
    for source, target in EDGES:
        graph.add_edge(source, target)

    graph.add_conditional_edges(
        "disambiguator",
        after_disambiguation,
        {"clarify": "clarify", "memory_recall": "memory_recall"},
    )
    graph.add_conditional_edges(
        "plan_validator",
        partial(after_plan_validation, routing=routing),
        {"step_selector": "step_selector", "planner": "planner", "synthesizer": "synthesizer"},
    )
    graph.add_conditional_edges(
        "step_selector",
        after_step_selection,
        {"executor": "executor", "gap_checker": "gap_checker"},
    )
    graph.add_conditional_edges(
        "gap_checker",
        partial(after_gap_check, report_tool=rt.executor.config.report_tool),
        {
            "step_selector": "step_selector",
            "planner": "planner",
            "temporal_recheck": "temporal_recheck",
            "synthesizer": "synthesizer",
        },
    )
    graph.add_conditional_edges(
        "verifier",
        partial(after_verification, routing=routing),
        {"corrector": "corrector", "reporter": "reporter"},
    )
    graph.add_edge("memory_writer", END)
    return graph.compile(checkpointer=checkpointer)
