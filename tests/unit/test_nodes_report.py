"""The drafter and reporter nodes (P37): what they put in the state and on disk."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from agent.degradation import DegradationReport
from ara.models.enums import ClaimKind, ReportSection
from ara.models.report import ReportDoc
from ara.models.report_blocks import ParagraphBlock, Statement
from graph.nodes import build_nodes
from graph.runtime import RunOptions
from graph.state import GraphState
from tests.unit.draft_support import ACME, bundle_for, draft, figures, profile_facts
from tests.unit.graph_support import Rig, make_runtime


def node(rig: Rig, name: str) -> Any:
    return build_nodes(rig.rt)[name]


async def state_after_verification(**over: Any) -> GraphState:
    """A state as the verifier leaves it: a draft, its claims, all of them accepted."""
    evidence = [*profile_facts(), *figures()]
    bundle = await bundle_for(evidence)
    result, inputs = await draft(evidence, bundle=bundle)
    assert result.doc is not None
    state: GraphState = {
        "query_raw": "Describe Acme.",
        "mode": "test",
        "entities": (ACME,),
        "evidence": inputs.evidence,
        "calculations": inputs.calculations,
        "bundle": bundle,
        "confidence": dict(bundle.confidence),
        "draft_report": result.doc,
        "claims": result.claims,
        "verified_claims": result.claims,
        "verification_status": "passed",
        "verification_results": (),
        "degradation_notes": (),
    }
    state.update(over)  # type: ignore[typeddict-item]
    return state


# ------------------------------------------------------------------ drafter
async def test_the_drafter_writes_the_document_and_registers_its_claims() -> None:
    rig = make_runtime()
    evidence = [*profile_facts(), *figures()]
    bundle = await bundle_for(evidence)
    state: GraphState = {
        "entities": (ACME,),
        "evidence": tuple(evidence),
        "calculations": bundle.calculations,
        "bundle": bundle,
        "confidence": dict(bundle.confidence),
    }
    delta = await node(rig, "drafter")(state)
    doc = delta["draft_report"]
    assert isinstance(doc, ReportDoc)
    assert doc.sections
    assert delta["claims"]
    claimed = {c.claim_id for c in delta["claims"]}
    assert {
        s.claim_id
        for n in doc.sections
        for b in n.blocks
        if isinstance(b, ParagraphBlock)
        for s in b.statements
    } <= claimed
    span = next(s for s in rig.tracer.spans if s.name == "draft")
    assert span.attrs["claims"] == len(delta["claims"])
    assert "key_developments" in span.attrs["nothing_to_say"]


async def test_a_required_section_the_drafter_had_nothing_for_gets_a_note() -> None:
    rig = make_runtime()
    evidence = list(figures())
    bundle = await bundle_for(evidence)
    state: GraphState = {
        "entities": (ACME,),
        "evidence": tuple(evidence),
        "calculations": bundle.calculations,
        "bundle": bundle,
        "confidence": dict(bundle.confidence),
    }
    delta = await node(rig, "drafter")(state)
    noted = {n.section for n in delta["degradation_notes"]}
    assert ReportSection.COMPANY_OVERVIEW in noted
    assert all("could cite" in n.cause for n in delta["degradation_notes"])


async def test_a_section_the_protocol_already_explained_is_not_explained_twice() -> None:
    rig = make_runtime()
    report = DegradationReport(gap_sections=("key_developments",))
    delta = await node(rig, "drafter")({"entities": (ACME,), "degradation": report})
    assert delta["draft_report"] is None
    assert delta["claims"] == ()
    assert ReportSection.KEY_DEVELOPMENTS not in {
        n.section for n in delta.get("degradation_notes", ())
    }


async def test_with_no_drafter_the_node_says_so_and_writes_nothing() -> None:
    rig = make_runtime()
    rig.rt.drafter = None
    delta = await node(rig, "drafter")({})
    assert "draft_report" not in delta
    [note] = delta["degradation_notes"]
    assert "no drafter was configured" in note.cause


# ------------------------------------------------------------------ reporter
async def test_the_reporter_renders_the_verified_document_and_writes_report_md(
    tmp_path: Path,
) -> None:
    rig = make_runtime(options=RunOptions(interactive=False, output_dir=tmp_path))
    state = await state_after_verification()
    delta = await node(rig, "reporter")(state)
    final = delta["final_report"]
    assert final.markdown is not None
    assert (tmp_path / "report.md").read_text("utf-8") == final.markdown
    assert delta["cited_evidence"]
    assert delta["cited_evidence"] <= {e.evidence_id for e in state["evidence"]}
    for heading in ("Executive Summary", "Company Overview", "Financial Analysis"):
        assert f"## {heading}" in final.markdown
    # the scope and method sections are written from the run's records, not drafted
    assert "**Question asked:** Describe Acme." in final.markdown
    assert "**Tools used.**" in final.markdown
    span = next(s for s in rig.tracer.spans if s.name == "report_render")
    assert span.attrs["content_withheld"] is False


async def test_without_an_output_directory_nothing_is_written(tmp_path: Path) -> None:
    rig = make_runtime()
    delta = await node(rig, "reporter")(await state_after_verification())
    assert delta["final_report"].markdown
    assert not list(tmp_path.iterdir())


async def test_an_unverified_draft_is_withheld_not_shipped() -> None:
    rig = make_runtime()
    state = await state_after_verification(verification_status="not_run", verified_claims=())
    delta = await node(rig, "reporter")(state)
    md = delta["final_report"].markdown or ""
    assert "Acme is a maker" not in md
    assert "$125.44 billion" not in md
    assert "_Not completed:" in md
    [note] = delta["degradation_notes"]
    assert note.section is ReportSection.CONFIDENCE_AND_VERIFICATION
    assert "withheld rather than shipped unverified" in note.impact
    span = next(s for s in rig.tracer.spans if s.name == "report_render")
    assert span.attrs["content_withheld"] is True


async def test_a_draft_the_generator_refuses_becomes_a_disclosed_gap_report() -> None:
    """A statement citing a record the report does not list fails the last gate; nothing ships."""
    rig = make_runtime()
    state = await state_after_verification()
    doc = state["draft_report"]
    assert doc is not None
    node0 = doc.sections[0]
    bad = Statement(text="Acme exists.", kind=ClaimKind.FACT, evidence_ids=("E_NOT_IN_RUN",))
    broken = node0.model_copy(update={"blocks": (ParagraphBlock(statements=(bad,)),)})
    state["draft_report"] = doc.model_copy(update={"sections": (broken, *doc.sections[1:])})
    delta = await node(rig, "reporter")(state)
    md = delta["final_report"].markdown or ""
    assert "Acme exists." not in md
    assert any("could not be rendered" in n.cause for n in delta["degradation_notes"])
    assert "could not be rendered" in md


async def test_the_verifiers_confidence_is_what_the_report_shows() -> None:
    rig = make_runtime()
    state = await state_after_verification()
    lowered = tuple(c.model_copy(update={"confidence": 0.31}) for c in state["claims"])
    state["verified_claims"] = lowered
    delta = await node(rig, "reporter")(state)
    assert "confidence 0.31" in (delta["final_report"].markdown or "")


async def test_the_reporter_carries_the_degradation_banners_and_notes() -> None:
    rig = make_runtime()
    report = DegradationReport(
        banners={"executive_summary": "This report is incomplete. See Data Limitations."},
    )
    state = await state_after_verification(degradation=report)
    delta = await node(rig, "reporter")(state)
    assert "> **This report is incomplete. See Data Limitations.**" in (
        delta["final_report"].markdown or ""
    )
