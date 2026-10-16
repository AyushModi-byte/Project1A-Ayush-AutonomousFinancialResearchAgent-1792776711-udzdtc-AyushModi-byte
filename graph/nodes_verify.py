"""The verifier and corrector nodes: fact verification with a bounded correction loop (P31).

Blueprint §2 draws ``verifier -> corrector -> verifier`` with at most two corrections. The verifier
runs the whole pipeline (:mod:`verification.pipeline`) over the draft's claims. A pass either finds
repairs it can make from the evidence - then the state says ``failed``, the repairs wait in
``pending_fixes`` and the router sends the run to the corrector - or it is final: verdicts, the
surviving claims, the corrected document and the appendix are published and the run goes on to the
reporter. The corrector only folds the pending repairs into ``claim_fixes`` and counts the round;
the next verifier pass re-checks the repaired claims from scratch.

With no draft there is nothing to verify, and the node says so (``not_run``) instead of passing: the
drafter is a placeholder until P37, and an unverified report must never read as a verified one.
"""

from __future__ import annotations

from ara.models.enums import ReportSection, SpanKind, Verdict
from ara.models.report import DegradationNote
from graph.instrument import Delta, NodeFn
from graph.runtime import GraphRuntime
from graph.state import GraphState
from verification.correct import fold_fixes

__all__ = ["corrector", "verifier"]


def _note(cause: str, tried: str, impact: str, delta: float = 0.0) -> DegradationNote:
    return DegradationNote(
        section=ReportSection.CONFIDENCE_AND_VERIFICATION,
        cause=cause,
        tried=(tried,),
        impact=impact,
        user_suggestion="Treat every statement in this run as unverified.",
        confidence_delta=delta,
    )


def _names(state: GraphState) -> dict[str, tuple[str, ...]]:
    return {
        e.ticker: (e.name, *e.aliases) for e in state.get("entities", ()) if e.ticker is not None
    }


def _gap_sections(state: GraphState) -> frozenset[str]:
    """Sections the degradation protocol disclosed as gaps; no claim may be written for them."""
    report = state.get("degradation")
    return frozenset(report.gap_sections) if report is not None else frozenset()


def verifier(rt: GraphRuntime) -> NodeFn:
    """Verify the draft's claims against the run's evidence and calculations."""

    async def run(state: GraphState) -> Delta:
        pipeline = rt.verifier
        claims, doc = tuple(state.get("claims", ())), state.get("draft_report")
        if pipeline is None:
            return {
                "verification_status": "not_run",
                "degradation_notes": (
                    _note(
                        "no verification pipeline was configured for this run",
                        "the verifier node ran without a pipeline",
                        "no claim was verified",
                    ),
                ),
            }
        if not claims and doc is None:
            return {
                "verification_status": "not_run",
                "degradation_notes": (
                    _note(
                        "there is no draft report and no claims to verify (the drafter produced "
                        "none)",
                        "the verifier found nothing to check",
                        "no statement was verified; verification status is 'not_run', not 'passed'",
                    ),
                ),
            }
        ctx = pipeline.context(
            list(state.get("evidence", ())),
            list(state.get("calculations", ())),
            state.get("confidence", {}),
            rt.clock.now(),
            _names(state),
            gap_sections=_gap_sections(state),
        )
        outcome = await pipeline.verify(
            claims,
            doc,
            ctx,
            applied=state.get("claim_fixes", {}),
            corrections_done=state.get("corrections", 0),
            max_corrections=rt.graph_config.routing.max_corrections,
        )
        if not outcome.final:
            return {"verification_status": "failed", "pending_fixes": outcome.pending}
        for result in outcome.results:
            with rt.tracer.span(
                SpanKind.VERIFICATION,
                "verification",
                component="verification",
                attrs={
                    "claim_id": result.claim_id,
                    "verdict": result.verdict.value,
                    "checks": result.checks.model_dump(),
                    "confidence": result.confidence,
                    "note": result.note,
                    "attempt": result.attempt,
                },
            ):
                pass
        delta: Delta = {
            "verification_status": "passed",
            "pending_fixes": {},
            "verification_results": outcome.results,
            "verified_claims": outcome.claims,
            "verification_appendix": outcome.appendix,
        }
        if outcome.document is not None:
            delta["draft_report"] = outcome.document
        removed = sum(1 for r in outcome.results if r.verdict is Verdict.REMOVED)
        if removed:
            delta["degradation_notes"] = (
                _note(
                    f"{removed} statement(s) failed verification and were removed",
                    "every claim was checked against the evidence, calculations and citations",
                    "the report omits what could not be supported; the appendix says which",
                ),
            )
        return delta

    return run


def corrector() -> NodeFn:
    """Fold the verifier's pending repairs into the claims' accumulated repairs; count the round."""

    async def run(state: GraphState) -> Delta:
        attempt = state.get("corrections", 0) + 1
        folded = fold_fixes(state.get("claim_fixes", {}), state.get("pending_fixes", {}), attempt)
        return {"claim_fixes": folded, "pending_fixes": {}, "corrections": attempt}

    return run
