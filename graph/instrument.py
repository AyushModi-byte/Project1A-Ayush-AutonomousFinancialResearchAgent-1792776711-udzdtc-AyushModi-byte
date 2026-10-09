"""Per-node instrumentation: a span, a state-delta log line, latency and budget sync (P25).

Blueprint §2 / req. 4: "each node emits spans; state deltas logged". Every node is wrapped once,
here, so no node repeats the bookkeeping and none can forget it. The wrapper:

1. adopts the checkpointed budget when it differs from the live one (a resumed process starts with a
   fresh :class:`~ara.budget.TaskBudget`; the spent counters belong to the run, not to the process);
2. opens a span of the node's kind, with ``component="graph"``;
3. calls the node and logs which state keys it changed and how large each is (never the values,
   which can hold a user's query or a tool payload);
4. adds the node's latency and the current budget snapshot to the delta.

A node that raises is recorded on its span (``status=error``) and the exception propagates: the
graph does not swallow a programming error. Expected failures (a model outage, a failed tool) are
handled inside the services and arrive here as flags and notes.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from langgraph.errors import GraphInterrupt

from ara.logging import get_logger
from ara.models.enums import SpanKind, SpanStatus
from ara.models.planning import Budgets
from ara.usage import TokenUsage
from graph.runtime import GraphRuntime
from graph.state import GraphState

__all__ = ["Delta", "NodeFn", "adopt_budget", "instrument"]

Delta = dict[str, Any]
NodeFn = Callable[[GraphState], Awaitable[Delta]]

_log = get_logger("graph")

#: Budget fields that are the run's own spend, copied from a checkpoint into a fresh process.
_SPENT = ("logical_calls_used", "attempts_used", "tokens_used", "degraded")
#: Budget fields that are limits, set by intake/analysis and likewise carried across a resume.
_LIMITS = ("max_logical_calls", "max_attempts", "max_tokens", "max_steps", "deadline")


def adopt_budget(rt: GraphRuntime, snapshot: Budgets | None) -> None:
    """Copy a checkpointed budget onto the live one; a resumed run must not get a fresh allowance.

    Limits are applied before counters so the attempts-at-least-calls invariant holds at each
    assignment.
    """
    if snapshot is None or snapshot == rt.budget.budgets:
        return
    live = rt.budget.budgets
    live.max_attempts = max(snapshot.max_attempts, live.max_attempts)
    for name in _LIMITS:
        setattr(live, name, getattr(snapshot, name))
    for name in _SPENT:
        # Spend only ever grows, so a process that is already ahead of the checkpoint keeps its own.
        setattr(live, name, max(getattr(live, name), getattr(snapshot, name)))


def _sizes(delta: Mapping[str, Any]) -> dict[str, int]:
    """Return how many items each changed key holds (1 for a scalar or a model)."""
    out: dict[str, int] = {}
    for key, value in delta.items():
        try:
            out[key] = len(value)
        except TypeError:
            out[key] = 1
    return out


def instrument(rt: GraphRuntime, name: str, kind: SpanKind, node: NodeFn) -> NodeFn:
    """Wrap ``node`` with the span, delta log, latency and budget bookkeeping."""

    async def run(state: GraphState) -> Delta:
        adopt_budget(rt, state.get("budgets"))
        started = rt.clock.monotonic()
        tokens_before = rt.budget.budgets.tokens_used
        interrupt: GraphInterrupt | None = None
        with rt.tracer.span(kind, name, component="graph", attrs={"node": name}) as span:
            try:
                delta = await node(state)
            except GraphInterrupt as exc:
                # Pausing for the user is the graph working, not an error (Blueprint §2): close the
                # span normally and re-raise once it is closed.
                span.attrs["interrupted"] = True
                interrupt, delta = exc, {}
            spent = rt.budget.budgets.tokens_used - tokens_before
            sizes = _sizes(delta)
            span.attrs["delta"] = sizes
            if delta.get("degradation_notes"):
                span.status = SpanStatus.DEGRADED
            if spent:
                span.attrs["model_usage"] = spent
        if interrupt is not None:
            raise interrupt
        elapsed_ms = max(int((rt.clock.monotonic() - started) * 1000), 0)
        _log.info(
            "state_delta", node=name, changed=sorted(delta), sizes=sizes, latency_ms=elapsed_ms
        )
        extra: Delta = {
            "latency": {name: elapsed_ms},
            "budgets": rt.budget.budgets.model_copy(deep=True),
        }
        if spent:
            extra["token_usage"] = {name: TokenUsage(total_tokens=spent)}
        return {**delta, **extra}

    run.__name__ = f"node_{name}"
    return run
