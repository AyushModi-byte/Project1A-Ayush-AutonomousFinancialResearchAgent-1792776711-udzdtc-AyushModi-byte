"""The verifier and corrector nodes in the graph (P31): the loop, the bound, the disclosures."""

from __future__ import annotations

from typing import Any

from ara.models.enums import ReportSection, SpanKind, Verdict
from ara.models.report import VerifResult
from graph.nodes_back import _accepted
from graph.nodes_verify import corrector, verifier
from graph.routing import after_verification
from tests.unit.graph_support import make_runtime
from tests.unit.verify_doc_support import document, paragraph, section, statement
from tests.unit.verify_support import NOW, claim, store

GOOD = "Microsoft revenue was $61.9 billion in FY2023."
WRONG = "Microsoft revenue was $52.0 billion in FY2023."


def draft_state() -> dict[str, Any]:
    good, wrong, advice = (
        claim("C1", GOOD),
        claim("C2", WRONG),
        claim("C3", "Investors should buy."),
    )
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS,
            paragraph(
                statement(good.text, claim_id="C1", evidence_ids=("E1",)),
                statement(wrong.text, claim_id="C2", evidence_ids=("E1",)),
                statement(advice.text, claim_id="C3", evidence_ids=("E1",)),
            ),
            claim_ids=("C1", "C2", "C3"),
        )
    )
    return {
        "evidence": tuple(store()),
        "calculations": (),
        "claims": (good, wrong, advice),
        "draft_report": doc,
        "entities": (),
        "corrections": 0,
        "claim_fixes": {},
        "confidence": {},
    }


class RunClock:
    """The run's clock, set after the evidence was retrieved."""

    def now(self) -> Any:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def make_rig(**extra: Any) -> Any:
    rig = make_runtime(**extra)
    rig.rt.clock = RunClock()
    return rig


async def run_loop(rig: Any, state: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Drive verifier and corrector exactly as the graph's router does."""
    path: list[str] = []
    while True:
        state.update(await verifier(rig.rt)(state))  # type: ignore[arg-type]
        path.append("verifier")
        target = after_verification(state, rig.rt.graph_config.routing)  # type: ignore[arg-type]
        if target != "corrector":
            return state, path
        state.update(await corrector()(state))  # type: ignore[arg-type]
        path.append("corrector")


async def test_a_fixable_claim_sends_the_run_to_the_corrector_and_back() -> None:
    rig = make_rig()
    state, path = await run_loop(rig, draft_state())
    assert path == ["verifier", "corrector", "verifier"]
    assert state["verification_status"] == "passed"
    assert state["corrections"] == 1
    verdicts = {r.claim_id: r.verdict for r in state["verification_results"]}
    assert verdicts == {"C1": Verdict.VERIFIED, "C2": Verdict.CORRECTED, "C3": Verdict.REMOVED}
    assert {c.claim_id for c in state["verified_claims"]} == {"C1", "C2"}
    assert state["pending_fixes"] == {}
    assert set(state["claim_fixes"]) == {"C2"}


async def test_the_corrected_draft_replaces_the_draft_and_the_appendix_is_published() -> None:
    rig = make_rig()
    state, _ = await run_loop(rig, draft_state())
    doc = state["draft_report"]
    texts = [s.text for n in doc.sections for b in n.blocks for s in b.statements]
    assert texts == [GOOD, GOOD]
    appendix = state["verification_appendix"]
    assert (appendix.verified, appendix.corrected, appendix.removed) == (1, 1, 1)
    assert appendix.attempts == 2


async def test_removed_statements_are_disclosed_as_a_degradation_note() -> None:
    rig = make_rig()
    state, _ = await run_loop(rig, draft_state())
    notes = [n for n in state["degradation_notes"] if "failed verification" in n.cause]
    assert len(notes) == 1
    assert notes[0].section is ReportSection.CONFIDENCE_AND_VERIFICATION


async def test_the_loop_cannot_run_more_than_the_configured_bound() -> None:
    rig = make_rig()
    state = draft_state()
    state["corrections"] = rig.rt.graph_config.routing.max_corrections
    out = await verifier(rig.rt)(state)  # type: ignore[arg-type]
    assert out["verification_status"] == "passed"
    assert {r.claim_id: r.verdict for r in out["verification_results"]}["C2"] is Verdict.REMOVED


async def test_each_verdict_is_traced_with_its_checks() -> None:
    rig = make_rig()
    await run_loop(rig, draft_state())
    spans = [
        s for s in rig.tracer.spans if s.kind is SpanKind.VERIFICATION and s.name == "verification"
    ]
    assert {s.attrs["claim_id"] for s in spans} == {"C1", "C2", "C3"}
    assert {s.attrs["verdict"] for s in spans} == {"verified", "corrected", "removed"}
    assert all("checks" in s.attrs for s in spans)


async def test_with_nothing_drafted_the_node_says_so_and_does_not_pass() -> None:
    rig = make_rig()
    out = await verifier(rig.rt)({"claims": (), "draft_report": None})
    assert out["verification_status"] == "not_run"
    (note,) = out["degradation_notes"]
    assert "no draft report and no claims" in note.cause
    assert after_verification(out, rig.rt.graph_config.routing) == "reporter"  # type: ignore[arg-type]


async def test_without_a_pipeline_nothing_is_verified_and_the_node_says_so() -> None:
    rig = make_rig(verifier=None)
    rig.rt.verifier = None
    out = await verifier(rig.rt)(draft_state())  # type: ignore[arg-type]
    assert out["verification_status"] == "not_run"
    assert "no verification pipeline" in out["degradation_notes"][0].cause


async def test_the_corrector_folds_pending_repairs_and_counts_the_round() -> None:
    rig = make_rig()
    state = draft_state()
    out = await verifier(rig.rt)(state)  # type: ignore[arg-type]
    assert out["verification_status"] == "failed"
    state["pending_fixes"] = out["pending_fixes"]
    folded = await corrector()(state)  # type: ignore[arg-type]
    assert folded["corrections"] == 1
    assert folded["pending_fixes"] == {}
    assert folded["claim_fixes"]["C2"].original_text == WRONG


async def test_the_run_summary_reports_the_verification_counts() -> None:
    from graph.summary import render_summary

    rig = make_rig()
    state, _ = await run_loop(rig, draft_state())
    state.update({"query_raw": "q", "mode": "test"})
    text = render_summary(state)  # type: ignore[arg-type]
    assert "Verification status: passed" in text
    assert (
        "Claims: 1 verified, 1 corrected, 0 downgraded, 0 unverifiable, 1 removed (of 3)." in text
    )


def test_only_accepted_claims_upgrade_their_evidence_in_memory() -> None:
    claims = (
        claim("C1", GOOD),
        claim("C2", WRONG),
        claim("C3", "Net income was $21.9 billion.", evidence_ids=("E7",)),
    )
    results = (
        VerifResult(claim_id="C1", verdict=Verdict.VERIFIED, confidence=0.9),
        VerifResult(claim_id="C2", verdict=Verdict.CORRECTED, confidence=0.7, corrected_text=GOOD),
        VerifResult(
            claim_id="C3", verdict=Verdict.DOWNGRADED, confidence=0.4, note="single source"
        ),
    )
    accepted = _accepted({"verified_claims": claims, "verification_results": results})
    assert [(a.claim_id, a.confidence) for a in accepted] == [("C1", 0.9), ("C2", 0.7)]
    assert _accepted({}) == ()


async def test_the_verifier_removes_claims_for_the_degradation_reports_gap_sections() -> None:
    from agent.degradation import DegradationReport

    rig = make_rig()
    state = draft_state()
    state["claims"] = (claim("C1", GOOD),)  # correct, cited, verifiable on its own
    free, _ = await run_loop(rig, dict(state))
    assert free["verification_results"][0].verdict is not Verdict.REMOVED
    state["degradation"] = DegradationReport(gap_sections=("financial_analysis",))
    gapped, _ = await run_loop(rig, state)
    assert gapped["verification_results"][0].verdict is Verdict.REMOVED
