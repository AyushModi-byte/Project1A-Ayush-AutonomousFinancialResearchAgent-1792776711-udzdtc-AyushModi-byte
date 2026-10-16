"""All of the graph nodes, wrapped and named (P25; Blueprint §2).

:func:`build_nodes` is the one place that says which function is which node, what span kind it
emits, and which are placeholders. The order is the Blueprint's, so the diagram in
``docs/graph.md`` can be checked against it.
"""

from __future__ import annotations

from typing import Final, NamedTuple

from ara.models.enums import SpanKind
from graph import (
    nodes_back,
    nodes_front,
    nodes_gap,
    nodes_report,
    nodes_run,
    nodes_synth,
    nodes_verify,
)
from graph.instrument import NodeFn, instrument
from graph.placeholders import PLACEHOLDERS
from graph.runtime import GraphRuntime

__all__ = ["NODE_NAMES", "NodeSpec", "build_nodes"]

#: Every node name, in Blueprint order. The builder and the docs test both check against this.
NODE_NAMES: Final[tuple[str, ...]] = (
    "intake",
    "query_analyzer",
    "disambiguator",
    "clarify",
    "memory_recall",
    "planner",
    "plan_validator",
    "step_selector",
    "executor",
    "evidence_normalizer",
    "gap_checker",
    "temporal_recheck",
    "synthesizer",
    "drafter",
    "verifier",
    "corrector",
    "reporter",
    "evaluator",
    "memory_writer",
)


class NodeSpec(NamedTuple):
    """A node: its name, the span kind it emits, and the (unwrapped) function."""

    name: str
    kind: SpanKind
    fn: NodeFn


def _specs(rt: GraphRuntime) -> tuple[NodeSpec, ...]:
    ph = nodes_back.placeholder
    return (
        NodeSpec("intake", SpanKind.QUERY, nodes_front.intake(rt)),
        NodeSpec("query_analyzer", SpanKind.ANALYSIS, nodes_front.query_analyzer(rt)),
        NodeSpec("disambiguator", SpanKind.DISAMBIGUATION, nodes_front.disambiguator(rt)),
        NodeSpec("clarify", SpanKind.DISAMBIGUATION, nodes_front.clarify(rt)),
        NodeSpec("memory_recall", SpanKind.MEMORY_READ, nodes_front.memory_recall(rt)),
        NodeSpec("planner", SpanKind.PLAN, nodes_front.planner(rt)),
        NodeSpec("plan_validator", SpanKind.PLAN, nodes_front.plan_validator(rt)),
        NodeSpec("step_selector", SpanKind.NODE, nodes_run.step_selector(rt)),
        NodeSpec("executor", SpanKind.NODE, nodes_run.executor(rt)),
        NodeSpec("evidence_normalizer", SpanKind.EVIDENCE, nodes_run.evidence_normalizer(rt)),
        NodeSpec("gap_checker", SpanKind.NODE, nodes_gap.gap_checker(rt)),
        NodeSpec("temporal_recheck", SpanKind.NODE, nodes_gap.temporal_recheck(rt)),
        NodeSpec("synthesizer", SpanKind.CONFLICT, nodes_synth.synthesizer(rt)),
        NodeSpec("drafter", SpanKind.REPORT, nodes_report.drafter(rt)),
        NodeSpec("verifier", SpanKind.VERIFICATION, nodes_verify.verifier(rt)),
        NodeSpec("corrector", SpanKind.VERIFICATION, nodes_verify.corrector()),
        NodeSpec("reporter", SpanKind.REPORT, nodes_report.reporter(rt)),
        NodeSpec("evaluator", SpanKind.METRIC, ph("evaluator")),
        NodeSpec("memory_writer", SpanKind.MEMORY_WRITE, nodes_back.memory_writer(rt)),
    )


def build_nodes(rt: GraphRuntime) -> dict[str, NodeFn]:
    """Return every node, each wrapped with its span, delta log and budget bookkeeping.

    Raises:
        ValueError: The node table disagrees with :data:`NODE_NAMES`, or a placeholder in
            :data:`~graph.placeholders.PLACEHOLDERS` has no node.
    """
    specs = _specs(rt)
    names = [s.name for s in specs]
    if names != list(NODE_NAMES):
        raise ValueError(f"node table out of order: {names}")
    missing = [name for name in PLACEHOLDERS if name not in names]
    if missing:
        raise ValueError(f"placeholders without a node: {missing}")
    return {s.name: instrument(rt, s.name, s.kind, s.fn) for s in specs}
