"""The drafter writes only what the run's records support (P37).

Synthetic data about a fictional company; the synthesis bundle comes from the production classes
with the real calculation engine. The verification test runs the **real** verifier over the draft:
a drafter whose sentences the verifier would remove has no use.
"""

from __future__ import annotations

import re

import pytest

from agent.degradation import DegradationReport
from agent.draft_config import load_drafter_config
from ara.models.enums import ClaimKind, CoverageState, DocType, ReportSection, Verdict
from ara.models.evidence import Evidence
from ara.models.report import ReportDoc
from ara.models.report_blocks import ParagraphBlock, TableBlock
from ara.origins import load_origin_map
from tests.unit.draft_support import (
    NOW,
    bundle_for,
    draft,
    figures,
    news_item,
    profile_facts,
    risk_item,
    with_tool,
)
from tests.unit.synth_support import passage, statement
from verification.config import load_verification_config
from verification.pipeline import VerificationPipeline

RECOMMENDATION = re.compile(r"\b(buy|sell|hold|outperform|price target|will (rise|fall))\b", re.I)


def everything() -> list[Evidence]:
    return [*profile_facts(), *figures(), news_item(), risk_item()]


def statements(doc: ReportDoc) -> list:  # type: ignore[type-arg]
    return [
        s
        for node in doc.sections
        for block in node.blocks
        if isinstance(block, ParagraphBlock)
        for s in block.statements
    ]


# ------------------------------------------------------------------ grounding
async def test_every_statement_is_a_registered_claim_citing_only_records_the_run_holds() -> None:
    result, inputs = await draft(everything())
    assert result.doc is not None
    held = {e.evidence_id for e in inputs.evidence}
    calcs = {c.calc_id for c in inputs.calculations}
    by_id = {c.claim_id: c for c in result.claims}
    for stmt in statements(result.doc):
        assert stmt.claim_id in by_id, stmt.text
        claim = by_id[stmt.claim_id]
        assert claim.text == stmt.text
        assert claim.kind is stmt.kind
        assert set(stmt.evidence_ids) <= held
        assert set(stmt.calc_ids) <= calcs
        assert stmt.evidence_ids == claim.evidence_ids
        assert stmt.calc_ids == claim.calc_ids
    # Claim.is_grounded is the Blueprint §10 rule; an UNCERTAINTY may state a gap with no source.
    assert all(c.is_grounded for c in result.claims if c.kind is not ClaimKind.UNCERTAINTY)
    assert len({c.claim_id for c in result.claims}) == len(result.claims)


async def test_the_bibliography_holds_exactly_the_evidence_the_blocks_cite() -> None:
    result, _ = await draft(everything())
    assert result.doc is not None
    cited = {i for n in result.doc.sections for b in n.blocks for i in _ids(b)}
    assert {c.evidence_id for c in result.doc.citations} == cited
    assert set(result.cited_evidence) == cited


def _ids(block: object) -> set[str]:
    if isinstance(block, TableBlock):
        return set(block.evidence_ids)
    if isinstance(block, ParagraphBlock):
        return {i for s in block.statements for i in s.evidence_ids}
    return set(getattr(block, "evidence_ids", ()))


async def test_the_real_verifier_removes_nothing_the_drafter_wrote() -> None:
    result, inputs = await draft(everything())
    assert result.doc is not None
    pipeline = VerificationPipeline(load_verification_config(), load_origin_map())
    ctx = pipeline.context(list(inputs.evidence), list(inputs.calculations), inputs.confidence, NOW)
    outcome = await pipeline.verify(
        result.claims, result.doc, ctx, applied={}, corrections_done=0, max_corrections=2
    )
    assert outcome.final
    removed = [r for r in outcome.results if r.verdict is Verdict.REMOVED]
    assert removed == [], [(r.claim_id, r.note) for r in removed]
    assert len(outcome.results) >= len(result.claims)


async def test_figures_are_written_as_the_records_state_them() -> None:
    result, _ = await draft(everything())
    assert result.doc is not None
    text = " ".join(s.text for s in statements(result.doc))
    assert "$125.44 billion" in text  # FY2025 revenue
    assert "+12.0%" in text or "12.0%" in text  # growth from the calculation engine
    tables = [b for n in result.doc.sections for b in n.blocks if isinstance(b, TableBlock)]
    head = next(t for t in tables if "headline" in t.title)
    assert head.columns == ("Metric", "FY2025", "FY2024", "FY2023")
    revenue = next(r for r in head.rows if r[0] == "Revenue")
    assert revenue[1:] == ("$125.44 billion", "$112.00 billion", "$100.00 billion")
    assert head.calc_ids  # growth rows cite the calculation records


# ------------------------------------------------------------------ what it will not write
async def test_a_gap_section_gets_no_content_and_a_partial_one_is_flagged() -> None:
    report = DegradationReport(
        gap_sections=("key_developments",), partial_sections=("financial_analysis",)
    )
    result, _ = await draft(everything(), degradation=report)
    assert result.doc is not None
    written = {n.section.value: n for n in result.doc.sections}
    assert "key_developments" not in written
    assert result.sections_left_to_the_gap_rule == ("key_developments",)
    assert written["financial_analysis"].coverage is CoverageState.PARTIAL
    assert all(c.section is not ReportSection.KEY_DEVELOPMENTS for c in result.claims)


async def test_no_evidence_means_no_document_and_every_section_is_named_empty() -> None:
    result, _ = await draft([])
    assert result.doc is None
    assert result.claims == ()
    assert "company_overview" in result.sections_with_nothing_to_say
    assert result.cited_evidence == ()


async def test_a_record_nobody_could_look_up_is_never_cited() -> None:
    local = with_tool(
        profile_facts()[0].model_copy(
            update={
                "source": profile_facts()[0].source.model_copy(
                    update={"doc_type": DocType.MEMORY_RECORD, "url": None, "accession": None}
                )
            }
        ),
        "memory",
    )
    result, _ = await draft([local, *figures()])
    assert result.doc is not None
    assert "E1" not in result.cited_evidence
    assert not any("E1" in c.evidence_ids for c in result.claims)


async def test_evidence_a_resolution_rejected_is_not_the_figure_shown() -> None:
    """Two origins disagree about FY2025 revenue; the shown figure is the resolution's choice."""
    data = figures()
    clash = statement("E500", "ACME", "Revenue", "FY2025", "131000000000", "fmp")
    held = [*profile_facts(), *data, clash]
    bundle = await bundle_for(held)
    rejected = {i for r in bundle.resolutions for i in r.rejected_evidence}
    chosen = {i for r in bundle.resolutions for i in r.chosen_evidence}
    assert rejected
    assert chosen
    result, _ = await draft(held, bundle=bundle)
    assert result.doc is not None
    table = next(
        b
        for n in result.doc.sections
        for b in n.blocks
        if isinstance(b, TableBlock) and "headline" in b.title
    )
    assert not (set(table.evidence_ids) & rejected)
    assert set(table.evidence_ids) & chosen


# ------------------------------------------------------------------ the content
async def test_the_company_overview_lists_each_source_s_executives_and_says_they_differ() -> None:
    result, _ = await draft(everything())
    assert result.doc is not None
    overview = next(n for n in result.doc.sections if n.section is ReportSection.COMPANY_OVERVIEW)
    table = next(b for b in overview.blocks if isinstance(b, TableBlock))
    assert {row[0] for row in table.rows} == {"Ada Lovelace", "Grace Hopper"}
    assert {row[2] for row in table.rows} == {"10-K (tier 1)", "company_profile (tier 2)"}
    kinds = [s.kind for s in statements(result.doc) if s.text.startswith("Executive officers")]
    assert kinds == [ClaimKind.UNCERTAINTY]
    text = " ".join(s.text for s in statements(result.doc))
    assert "Acme is a maker of widgets for businesses." in text
    assert "ACME headquarters: 1 Acme Way" in text
    assert "Employees of ACME, as of 2026-10-05: 5,400." in text


async def test_developments_and_risks_are_quotations_with_their_dates_and_sources() -> None:
    result, _ = await draft(everything())
    assert result.doc is not None
    by_section = {n.section: n for n in result.doc.sections}
    dev = statements_of(by_section[ReportSection.KEY_DEVELOPMENTS])
    assert dev
    assert dev[0].evidence_ids == ("E90",)
    assert dev[0].text.startswith("2026-10-01 (8-K, tier 1): Acme announced a new partner")
    risk = statements_of(by_section[ReportSection.RISK_ASSESSMENT])
    assert [s.evidence_ids for s in risk] == [("E91",)]


def statements_of(node: object) -> list:  # type: ignore[type-arg]
    return [
        s
        for b in node.blocks  # type: ignore[attr-defined]
        if isinstance(b, ParagraphBlock)
        for s in b.statements
    ]


async def test_the_outlook_compares_reported_rates_states_assumptions_and_predicts_nothing() -> (
    None
):
    result, _ = await draft(everything())
    assert result.doc is not None
    outlook = next(n for n in result.doc.sections if n.section is ReportSection.OUTLOOK_SCENARIOS)
    stmts = statements_of(outlook)
    scenarios = [s for s in stmts if s.kind is ClaimKind.INTERPRETATION]
    assert scenarios
    for s in scenarios:
        assert s.assumptions == load_drafter_config().outlook.assumptions
        assert s.calc_ids
        assert s.evidence_ids
        assert "not a forecast" in s.text
    assert any(s.kind is ClaimKind.UNCERTAINTY and "No forward estimate" in s.text for s in stmts)
    own_voice = [s for s in statements(result.doc) if s.kind is not ClaimKind.FACT]
    assert not any(RECOMMENDATION.search(s.text) for s in own_voice)


async def test_single_source_threads_are_tagged_as_doubt_not_fact() -> None:
    result, _ = await draft(everything())
    assert result.doc is not None
    doubts = [s for s in statements(result.doc) if "not corroborated" in s.text]
    assert all(s.kind is ClaimKind.UNCERTAINTY for s in doubts)


# ------------------------------------------------------------------ depth and formats
@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("executive_brief", {"executive_summary", "key_developments", "risk_assessment"}),
        ("risk_alert", {"executive_summary", "key_developments", "risk_assessment"}),
        ("data_table", {"quantitative_analysis"}),
    ],
)
async def test_a_short_format_drafts_only_its_own_sections(
    template: str, expected: set[str]
) -> None:
    result, _ = await draft(everything(), template=template)
    assert result.doc is not None
    assert {n.section.value for n in result.doc.sections} == expected


async def test_the_data_table_format_carries_the_figures_table_without_prose_sections() -> None:
    result, _ = await draft(everything(), template="data_table")
    assert result.doc is not None
    [node] = result.doc.sections
    assert any(isinstance(b, TableBlock) and "headline" in b.title for b in node.blocks)


async def test_a_longer_report_may_hold_more_than_a_shorter_one() -> None:
    cfg = load_drafter_config()
    assert cfg.budget(2, 3) <= cfg.budget(20, 12) <= cfg.depth.ceiling
    assert cfg.budget(1, 50) == cfg.depth.floor
    full, _ = await draft(everything(), template="full_report")
    brief, _ = await draft(everything(), template="executive_brief")
    assert len(full.claims) > len(brief.claims)


async def test_a_profile_record_answered_from_memory_still_fills_the_company_overview() -> None:
    facts = [
        with_tool(
            passage("E1", "ACME", "ACME headquarters: 1 Acme Way", doc_type="company_profile"),
            "vector_db_search",
        ),
    ]
    result, _ = await draft(facts)
    assert result.doc is not None
    text = " ".join(s.text for s in statements(result.doc))
    assert "ACME headquarters: 1 Acme Way" in text
