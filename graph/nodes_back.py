"""Nodes after the research loop (P25; Blueprint §2, second half).

Some are placeholders (:mod:`graph.placeholders`) and one is real here: the memory writer, which
records the episode and flushes the context write-back hooks. A placeholder returns its
``not_yet_implemented`` degradation note and nothing else; it never fabricates a result.
"""

from __future__ import annotations

from ara.models.enums import SpanKind, Verdict
from graph.episode import episode_from_state
from graph.instrument import Delta, NodeFn
from graph.placeholders import not_yet_implemented
from graph.runtime import GraphRuntime
from graph.state import GraphState
from memory.recall_models import VerifiedClaim

__all__ = ["memory_writer", "placeholder"]


def placeholder(node: str) -> NodeFn:
    """Return the pass-through for the unimplemented stage ``node``."""

    async def run(state: GraphState) -> Delta:
        return {"degradation_notes": (not_yet_implemented(node),)}

    return run


def _accepted(state: GraphState) -> tuple[VerifiedClaim, ...]:
    """Return the claims verification accepted, with the evidence each stands on."""
    accepted = {
        r.claim_id: r.confidence
        for r in state.get("verification_results", ())
        if r.verdict in {Verdict.VERIFIED, Verdict.CORRECTED}
    }
    return tuple(
        VerifiedClaim(
            claim_id=c.claim_id, evidence_ids=c.evidence_ids, confidence=accepted[c.claim_id]
        )
        for c in state.get("verified_claims", ())
        if c.claim_id in accepted and c.evidence_ids
    )


def memory_writer(rt: GraphRuntime) -> NodeFn:
    """Record the episode, write the context evidence back, and finalize semantic memory.

    Only claims the verifier accepted (verified, or corrected and then verified) upgrade their
    evidence to ``verified=True``; a downgraded or removed claim upgrades nothing (P31).
    """

    async def run(state: GraphState) -> Delta:
        attrs: dict[str, object] = {}
        if rt.episodic is not None:
            episode = episode_from_state(state, rt.clock.now())
            await rt.episodic.record_episode(episode)
            attrs["episode_id"] = episode.episode_id
        await rt.context.close(write_back=True)
        if rt.memory is not None:
            accepted = _accepted(state)
            outcome = await rt.memory.finalize_session(accepted)
            attrs.update(
                claims_accepted=len(accepted),
                records_verified=len(outcome.upgraded),
                already_verified=len(outcome.already_verified),
                unmatched_evidence=list(outcome.unmatched_evidence_ids),
            )
        with rt.tracer.span(
            SpanKind.MEMORY_WRITE, "memory_finalize", component="memory", attrs=attrs
        ):
            pass
        return {"trace_ref": rt.trace_ref}

    return run
