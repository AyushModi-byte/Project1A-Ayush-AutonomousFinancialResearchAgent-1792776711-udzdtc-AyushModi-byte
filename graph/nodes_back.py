"""Nodes after the research loop (P25; Blueprint §2, second half).

Seven are placeholders (:mod:`graph.placeholders`) and one is real: the memory writer, which
records the episode and flushes the context write-back hooks. A placeholder returns its
``not_yet_implemented`` degradation note and nothing else; it never fabricates a result.
"""

from __future__ import annotations

from graph.episode import episode_from_state
from graph.instrument import Delta, NodeFn
from graph.placeholders import not_yet_implemented
from graph.runtime import GraphRuntime
from graph.state import GraphState

__all__ = ["corrector", "memory_writer", "placeholder"]


def placeholder(node: str) -> NodeFn:
    """Return the pass-through for the unimplemented stage ``node``."""

    async def run(state: GraphState) -> Delta:
        return {"degradation_notes": (not_yet_implemented(node),)}

    return run


def corrector() -> NodeFn:
    """The unimplemented corrector: counts the attempt (the loop bound is real), repairs nothing."""

    async def run(state: GraphState) -> Delta:
        return {
            "corrections": state.get("corrections", 0) + 1,
            "degradation_notes": (not_yet_implemented("corrector"),),
        }

    return run


def memory_writer(rt: GraphRuntime) -> NodeFn:
    """Record the episode, write the context evidence back, and finalize semantic memory.

    No claim was verified (the verifier is a placeholder), so nothing is upgraded to ``verified``.
    """

    async def run(state: GraphState) -> Delta:
        if rt.episodic is not None:
            await rt.episodic.record_episode(episode_from_state(state, rt.clock.now()))
        await rt.context.close(write_back=True)
        if rt.memory is not None:
            await rt.memory.finalize_session(())
        return {"trace_ref": rt.trace_ref}

    return run
