"""Run a compiled graph to completion, answering the one clarification if it is asked (P25).

The graph pauses in exactly one place - the ``clarify`` node. This driver streams node updates (for
progress display), notices the pause, obtains an answer from the caller, resumes with
:class:`~langgraph.types.Command`, and repeats until the graph ends. It returns the final state read
back from the checkpoint, which is also what a resumed run returns.

In non-interactive mode the disambiguator assumes instead of asking, so the graph never pauses and
``answer`` is never called; if a pause happens anyway with no way to answer it, that is a defect in
the caller's wiring and :class:`~ara.errors.InvalidRequestError` says so rather than hanging.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from ara.errors import InvalidRequestError
from graph.state import GraphState

__all__ = ["Answerer", "UpdateListener", "run_to_completion"]

Answerer = Callable[[str, list[str]], Awaitable[str]]
UpdateListener = Callable[[str, Mapping[str, Any]], None]

_INTERRUPT = "__interrupt__"


async def run_to_completion(
    graph: CompiledStateGraph[GraphState, Any, Any, Any],
    first_input: Mapping[str, Any] | None,
    config: RunnableConfig,
    *,
    answer: Answerer | None = None,
    on_update: UpdateListener | None = None,
) -> GraphState:
    """Run (or resume, when ``first_input`` is ``None``) the graph until it ends.

    Args:
        graph: The compiled graph, with a checkpointer if it can pause.
        first_input: The initial state, or ``None`` to resume from the checkpoint.
        config: The run config carrying the thread id.
        answer: Called with the question and its options when the graph pauses; its reply resumes
            the run. ``None`` means the run cannot be paused.
        on_update: Called with each node's name and state delta as it completes.

    Raises:
        ara.errors.InvalidRequestError: The graph paused but ``answer`` is ``None``.
    """
    payload: Any = None if first_input is None else dict(first_input)
    while True:
        pending: Any = None
        async for chunk in graph.astream(payload, config, stream_mode="updates"):
            if _INTERRUPT in chunk:
                pending = chunk[_INTERRUPT][0].value
                continue
            if on_update is not None:
                for node, delta in chunk.items():
                    on_update(node, delta if isinstance(delta, Mapping) else {})
        if pending is None:
            break
        if answer is None:
            raise InvalidRequestError(
                "The run needs a clarifying answer but none can be given in this mode. "
                "Re-run without --non-interactive, or state the choice in the query.",
                context={"question": str(pending.get("question", ""))[:200]},
            )
        reply = await answer(str(pending.get("question", "")), list(pending.get("options", [])))
        payload = Command(resume=reply)
    snapshot = await graph.aget_state(config)
    final: GraphState = snapshot.values  # type: ignore[assignment]
    return final
