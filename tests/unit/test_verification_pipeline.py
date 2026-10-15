"""Pipeline behaviour beyond the seeded errors (P31): determinism first, the loop bound, the
document, confidence and the appendix."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest

from ara.models.enums import ClaimKind, CoverageState, ReportSection, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import Quantity
from ara.models.report import Claim
from ara.models.report_blocks import TableBlock
from ara.origins import load_origin_map
from tests.unit.conflict_support import make_evidence
from tests.unit.verify_doc_support import bib, document, paragraph, section, statement
from tests.unit.verify_seeded_cases import P23, _growth_claim
from tests.unit.verify_support import (
    CONFIG,
    NOW,
    FakeRecomputer,
    ScriptedEntailer,
    claim,
    growth_record,
    make_pipeline,
    store,
    verify,
)
from verification.models import Fix, PendingFix, TextEdit
from verification.pipeline import VerificationPipeline
from verification.ports import Stance

REVENUE = "Microsoft revenue was $61.9 billion in FY2023."
WRONG = "Microsoft revenue was $52.0 billion in FY2023."


def text_claim() -> Claim:
    return claim(
        "C1",
        "Microsoft says competition in cloud services is intense.",
        evidence_ids=("E8",),
        metric=None,
    )


def with_snippet(item: Evidence, snippet: str) -> Evidence:
    return item.model_copy(update={"source": item.source.model_copy(update={"snippet": snippet})})


def sec_record(evidence_id: str, value: str = "61858000000") -> Evidence:
    return make_evidence(
        evidence_id,
        value,
        entity="MSFT",
        metric="Revenue",
        period="FY2023",
        tier=1,
        doc_type="10-K",
        url=f"https://www.sec.gov/Archives/{evidence_id}",
    )


# ---------------------------------------------------------------------------- deterministic first
async def test_a_model_that_supports_a_wrong_number_changes_nothing_and_is_never_asked() -> None:
    entailer = ScriptedEntailer(Stance(stance="supports", quote="intense"))
    wrong = claim("C1", "Microsoft revenue was $40.0 billion in FY2023.", evidence_ids=("E1", "E7"))
    done = await verify([wrong], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "removed"
    assert entailer.calls == 0


async def test_a_model_is_not_asked_about_a_numeric_claim_at_all() -> None:
    entailer = ScriptedEntailer(Stance(stance="contradicts", quote="x"))
    done = await verify([claim("C1", REVENUE)], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "verified"
    assert entailer.calls == 0


async def test_a_supported_qualitative_claim_is_verified_and_marks_the_model_as_used() -> None:
    entailer = ScriptedEntailer(Stance(stance="supports", quote="Competition in cloud services"))
    done = await verify([text_claim()], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "verified"
    assert entailer.calls == 1
    assert done.outcome.appendix is not None
    assert done.outcome.appendix.entailment == "used"


async def test_a_supporting_quote_that_is_not_in_the_passage_is_discarded() -> None:
    entailer = ScriptedEntailer(Stance(stance="supports", quote="demand is soft"))
    done = await verify([text_claim()], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "downgraded"
    assert "entail_unsupported" in done.codes("C1")


async def test_a_contradiction_with_a_verified_quote_removes_the_claim() -> None:
    entailer = ScriptedEntailer(Stance(stance="contradicts", quote="is intense"))
    done = await verify([text_claim()], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "removed"
    assert "entail_contradicts" in done.codes("C1")


async def test_a_contradiction_with_an_invented_quote_removes_nothing() -> None:
    entailer = ScriptedEntailer(Stance(stance="contradicts", quote="competition is mild"))
    done = await verify([text_claim()], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "downgraded"


async def test_an_unavailable_model_leaves_the_claim_unverifiable_with_a_low_cap() -> None:
    pipe = make_pipeline(entailer=ScriptedEntailer(unavailable=True))
    done = await verify([text_claim()], pipeline=pipe)
    assert done.verdict("C1") == "unverifiable"
    assert done.result("C1").confidence <= 0.5


async def test_without_a_model_a_qualitative_claim_is_unverifiable_not_trusted() -> None:
    done = await verify([text_claim()])
    assert done.verdict("C1") == "unverifiable"
    assert done.outcome.appendix is not None
    assert any("no entailment model" in n for n in done.outcome.appendix.notes)


async def test_a_policy_finding_stops_the_claim_before_any_other_check() -> None:
    done = await verify([claim("C1", "Investors should buy.", evidence_ids=("E99",))])
    assert done.codes("C1") == {"policy_recommendation"}


# ---------------------------------------------------------------------------- the loop bound
async def test_with_no_corrections_allowed_a_correctable_claim_is_removed() -> None:
    done = await verify([claim("C1", WRONG)], max_corrections=0)
    assert done.verdict("C1") == "removed"
    assert done.passes == 1
    assert "not correctable" in (done.result("C1").note or "")


class NeverSettles(VerificationPipeline):
    """A pipeline whose every failure proposes a repair that changes nothing."""

    def _decide(self, assessment: Any, can_correct: bool) -> Any:
        verdict, fix = super()._decide(assessment, can_correct)
        if verdict == "remove" and can_correct:
            return "fix", Fix(edits=(TextEdit(old="Microsoft", new="Microsoft"),))
        return verdict, fix


async def test_a_repair_that_never_settles_stops_at_two_rounds_and_the_claim_is_removed() -> None:
    pipe = NeverSettles(CONFIG, load_origin_map())
    done = await verify([claim("C1", WRONG)], pipeline=pipe, evidence=store()[1:])
    assert done.verdict("C1") == "removed"
    assert done.passes == 3  # a fix proposed in rounds 1 and 2; the third pass removes it
    assert done.outcome.appendix is not None
    assert done.outcome.appendix.attempts == 3


async def test_the_appendix_counts_every_verdict_and_names_where_findings_arose() -> None:
    claims = [
        claim("C1", REVENUE),
        claim("C2", WRONG),
        claim("C3", "Investors should buy."),
        claim("C4", "Microsoft net income was $21.9 billion in FY2023.", evidence_ids=("E7",)),
        text_claim().model_copy(update={"claim_id": "C5"}),
    ]
    done = await verify(claims)
    appendix = done.outcome.appendix
    assert appendix is not None
    assert (appendix.verified, appendix.corrected, appendix.removed) == (1, 1, 1)
    assert (appendix.downgraded, appendix.unverifiable) == (1, 1)
    assert appendix.total == 5 == len(done.outcome.results)
    assert appendix.failures_by_check["policy"] == 1


async def test_the_same_inputs_give_the_same_verdicts_every_time() -> None:
    claims = [claim("C1", WRONG), claim("C2", "Investors should buy.")]
    assert (await verify(claims)).outcome.results == (await verify(claims)).outcome.results


async def test_opposite_directions_on_one_metric_remove_both_when_the_sources_are_equal() -> None:
    # net income has no prior year in the store, so only the report itself can contradict
    up = claim(
        "C1",
        "Microsoft net income grew in FY2023.",
        evidence_ids=("E7",),
        metric="NetIncome",
        period=P23,
    )
    down = claim(
        "C2",
        "Microsoft net income declined in FY2023.",
        evidence_ids=("E7",),
        metric="NetIncome",
        period=P23,
    )
    done = await verify([up, down])
    assert done.verdict("C1") == done.verdict("C2") == "removed"
    assert "contradiction_report" in done.codes("C1")


async def test_a_model_is_not_asked_about_a_qualitative_claim_that_already_failed() -> None:
    entailer = ScriptedEntailer(Stance(stance="supports", quote="Competition in cloud services"))
    wrong_company = text_claim().model_copy(update={"entity_id": "AAPL"})
    done = await verify([wrong_company], pipeline=make_pipeline(entailer=entailer))
    assert done.verdict("C1") == "removed"
    assert entailer.calls == 0


# ---------------------------------------------------------------------------- calculations
async def test_a_calculation_the_engine_cannot_reproduce_is_downgraded_not_trusted() -> None:
    pipe = make_pipeline(recomputer=FakeRecomputer({"C1": None}))
    done = await verify(
        [_growth_claim("Microsoft revenue grew 10.1% in FY2023.")],
        calcs=[growth_record()],
        pipeline=pipe,
    )
    assert done.verdict("C1") == "downgraded"
    assert "recompute_unavailable" in done.codes("C1")


async def test_without_an_engine_calculations_are_disclosed_as_not_rerun() -> None:
    done = await verify(
        [_growth_claim("Microsoft revenue grew 10.1% in FY2023.")], calcs=[growth_record()]
    )
    assert done.verdict("C1") == "downgraded"
    assert done.outcome.appendix is not None
    assert any("calculation engine" in n for n in done.outcome.appendix.notes)


async def test_an_engine_that_refuses_the_inputs_removes_the_claim() -> None:
    pipe = make_pipeline(recomputer=FakeRecomputer(refuse={"C1"}))
    done = await verify(
        [_growth_claim("Microsoft revenue grew 10.1% in FY2023.")],
        calcs=[growth_record()],
        pipeline=pipe,
    )
    assert done.verdict("C1") == "removed"
    assert "recompute_mismatch" in done.codes("C1")


async def test_a_calculation_resting_on_evidence_not_in_the_run_is_dropped() -> None:
    done = await verify(
        [_growth_claim("Microsoft revenue grew 10.1% in FY2023.")],
        calcs=[growth_record()],
        evidence=[e for e in store() if e.evidence_id != "E3"],
    )
    assert done.verdict("C1") == "removed"


# ---------------------------------------------------------------------------- findings by stage
async def test_a_snippet_that_states_other_figures_downgrades_the_claim() -> None:
    odd = with_snippet(sec_record("E20"), "Revenue was 30,000 in the quarter.")
    done = await verify([claim("C1", REVENUE, evidence_ids=("E20",))], evidence=[*store(), odd])
    assert "snippet_mismatch" in done.codes("C1")


async def test_a_snippet_that_states_the_figure_in_another_scale_supports_it() -> None:
    good = with_snippet(sec_record("E20"), "Total revenue 61,858 (in millions).")
    done = await verify([claim("C1", REVENUE, evidence_ids=("E20",))], evidence=[*store(), good])
    assert "snippet_mismatch" not in done.codes("C1")


class Links:
    def __init__(self, answer: bool | None) -> None:
        self.answer = answer

    async def reachable(self, url: str) -> bool | None:
        return self.answer


async def test_a_link_that_does_not_answer_downgrades_but_an_unchecked_one_does_not() -> None:
    good = claim("C1", REVENUE)
    down = await verify([good], pipeline=make_pipeline(links=Links(False)))
    assert "link_unreachable" in down.codes("C1")
    unknown = await verify([good], pipeline=make_pipeline(links=Links(None)))
    assert unknown.verdict("C1") == "verified"


async def test_a_figure_without_its_period_is_disclosed() -> None:
    done = await verify([claim("C1", "Microsoft revenue was $61.9 billion.")])
    assert "period_unstated" in done.codes("C1")
    assert done.verdict("C1") == "downgraded"


async def test_strong_growth_is_allowed_when_an_industry_median_is_cited() -> None:
    median = make_evidence(
        "E30",
        "8.0",
        entity="MSFT",
        metric="IndustryMedianGrowth",
        period="FY2023",
        unit="percent",
        currency=None,
        tier=2,
        url="https://example.test/E30",
    )
    text = "Microsoft delivered strong growth in FY2023."
    cited = claim("C1", text, evidence_ids=("E1", "E30"), period=P23)
    assert "principle" not in (await verify([cited], evidence=[*store(), median])).codes("C1")
    assert (await verify([claim("C1", text, period=P23)])).verdict("C1") == "removed"


async def test_the_principle_rules_can_be_switched_off() -> None:
    principles = CONFIG.principles.model_copy(update={"enabled": False})
    pipe = VerificationPipeline(
        CONFIG.model_copy(update={"principles": principles}), load_origin_map()
    )
    done = await verify(
        [claim("C1", "Microsoft delivered strong growth in FY2023.", period=P23)], pipeline=pipe
    )
    assert "principle" not in done.codes("C1")


async def test_evidence_retrieved_after_the_run_clock_is_not_a_citation() -> None:
    later = [
        e.model_copy(
            update={"source": e.source.model_copy(update={"retrieved_at": NOW + timedelta(days=1)})}
        )
        if e.evidence_id == "E1"
        else e
        for e in store()
    ]
    done = await verify([claim("C1", REVENUE)], evidence=later)
    assert done.verdict("C1") == "removed"
    assert "citation_provenance" in done.codes("C1")


async def test_a_figure_written_in_cited_text_evidence_can_ground_a_number() -> None:
    quote = make_evidence(
        "E40",
        None,
        entity="MSFT",
        metric=None,
        period="FY2023",
        kind="textual",
        text="Revenue was $61.9 billion for the year.",
        doc_type="10-K",
        tier=1,
        url="https://www.sec.gov/Archives/E40",
    )
    evidence = [*store(), quote]
    ok = await verify([claim("C1", REVENUE, evidence_ids=("E40",))], evidence=evidence)
    assert ok.verdict("C1") in {"verified", "downgraded"}
    bad = await verify(
        [claim("C1", "Microsoft revenue was $99.9 billion in FY2023.", evidence_ids=("E40",))],
        evidence=evidence,
    )
    assert bad.verdict("C1") == "corrected"
    assert bad.text("C1") == REVENUE


# ---------------------------------------------------------------------------- confidence
async def test_confidence_is_never_above_the_weakest_source() -> None:
    done = await verify([claim("C1", REVENUE, period=P23)], confidence={"E1": 0.42})
    assert done.result("C1").confidence <= 0.42


async def test_evidence_the_synthesis_stage_never_scored_is_capped() -> None:
    assert (await verify([claim("C1", REVENUE)])).result("C1").confidence <= 0.6


async def test_each_downgrade_lowers_confidence_but_never_below_the_floor() -> None:
    done = await verify(
        [claim("C1", "Microsoft net income was $21.9 billion.", evidence_ids=("E7",))],
        confidence={"E7": 0.9},
    )
    assert 0.05 <= done.result("C1").confidence < 0.9


# ---------------------------------------------------------------------------- the document
async def test_a_clean_document_comes_back_exactly_as_it_went_in() -> None:
    c = claim("C1", REVENUE)
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS,
            paragraph(statement(c.text, claim_id="C1", evidence_ids=("E1",))),
            claim_ids=("C1",),
        ),
        citations=[bib("[E1]", "E1", "https://www.sec.gov/Archives/E1")],
    )
    done = await verify([c], doc=doc)
    assert done.outcome.document == doc
    assert done.outcome.document is not None
    assert done.outcome.document.version == 1


async def test_removed_and_corrected_statements_change_in_the_document() -> None:
    good, wrong, advice = (
        claim("C1", REVENUE),
        claim("C2", WRONG),
        claim("C3", "Investors should buy."),
    )
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS,
            paragraph(
                statement(good.text, claim_id="C1", evidence_ids=("E1",)),
                statement(wrong.text, claim_id="C2", evidence_ids=("E1",)),
            ),
            claim_ids=("C1", "C2"),
        ),
        section(
            ReportSection.OUTLOOK_SCENARIOS,
            paragraph(statement(advice.text, claim_id="C3", evidence_ids=("E1",))),
            claim_ids=("C3",),
        ),
    )
    done = await verify([good, wrong, advice], doc=doc)
    out = done.outcome.document
    assert out is not None
    assert out.version == 2
    texts = [s.text for n in out.sections for b in n.blocks for s in b.statements]  # type: ignore[union-attr]
    assert texts == [good.text, REVENUE]
    outlook = out.sections[1]
    assert outlook.claim_ids == ()
    assert outlook.blocks == ()
    assert outlook.coverage is CoverageState.DISCLOSED_GAP
    assert out.markdown is None


async def test_a_sentence_the_drafter_never_registered_is_swept_and_checked() -> None:
    registered = claim("C1", REVENUE)
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS,
            paragraph(
                statement(registered.text, claim_id="C1", evidence_ids=("E1",)),
                statement(WRONG, evidence_ids=("E1",)),
                statement("Net margin reached 99.0% in FY2023.", evidence_ids=()),
            ),
            claim_ids=("C1",),
        )
    )
    done = await verify([registered], doc=doc)
    out = done.outcome.document
    assert out is not None
    texts = [s.text for b in out.sections[0].blocks for s in b.statements]  # type: ignore[union-attr]
    assert texts == [registered.text, REVENUE]
    removed = [r for r in done.outcome.results if r.verdict.value == "removed"]
    assert len(removed) == 1
    assert "FACT" in (removed[0].note or "")


async def test_a_table_with_a_figure_no_cited_source_states_is_removed() -> None:
    bad = TableBlock(
        title="Revenue",
        columns=("Year", "Revenue"),
        rows=(("FY2023", "$61.9 billion"), ("FY2022", "$99.0 billion")),
        evidence_ids=("E1", "E3"),
    )
    fine = TableBlock(
        title="Revenue ok",
        columns=("Year", "Revenue"),
        rows=(("FY2023", "61,858"), ("FY2022", "56,189")),
        evidence_ids=("E1", "E3"),
    )
    done = await verify([], doc=document(section(ReportSection.QUANTITATIVE_ANALYSIS, bad, fine)))
    out = done.outcome.document
    assert out is not None
    assert done.outcome.appendix is not None
    assert [b.title for b in out.sections[0].blocks] == ["Revenue ok"]  # type: ignore[union-attr]
    assert any("Revenue" in n and "99.0" in n for n in done.outcome.appendix.report_issues)


async def test_bibliography_entries_that_match_no_retrieved_record_are_dropped() -> None:
    c = claim("C1", REVENUE)
    doc = document(
        section(
            ReportSection.FINANCIAL_ANALYSIS,
            paragraph(statement(c.text, claim_id="C1", evidence_ids=("E1",))),
            claim_ids=("C1",),
        ),
        citations=[
            bib("[E1]", "E1", "https://www.sec.gov/Archives/E1"),
            bib("[E2]", "E2", "https://www.sec.gov/somewhere-else"),
            bib("[E99]", "E99", "https://www.sec.gov/Archives/E99"),
        ],
    )
    done = await verify([c], doc=doc)
    out = done.outcome.document
    assert out is not None
    assert done.outcome.appendix is not None
    assert [x.marker for x in out.citations] == ["[E1]"]
    assert len(done.outcome.appendix.report_issues) == 2


async def test_a_claim_with_no_document_is_still_verified() -> None:
    done = await verify([claim("C1", REVENUE)])
    assert done.outcome.document is None
    assert done.verdict("C1") == "verified"


# ---------------------------------------------------------------------------- guarantee
@pytest.mark.parametrize(
    "text", ["Revenue was $61.9 billion.", "Revenue rose 10.1%.", "Revenue was 61,858."]
)
async def test_no_figure_survives_without_a_source_that_states_it(text: str) -> None:
    unsourced = claim("C1", text, kind=ClaimKind.INTERPRETATION, evidence_ids=())
    assert (await verify([unsourced])).verdict("C1") == "removed"


async def test_pending_fixes_carry_the_text_they_were_proposed_for() -> None:
    pipe = make_pipeline()
    ctx = pipe.context(store(), [], {}, NOW)
    out = await pipe.verify(
        [claim("C1", WRONG)], None, ctx, applied={}, corrections_done=0, max_corrections=2
    )
    assert not out.final
    pending = out.pending["C1"]
    assert isinstance(pending, PendingFix)
    assert pending.text == WRONG
    assert pending.fix.edits[0].new == "$61.9 billion"


async def test_a_structured_number_is_corrected_with_the_text() -> None:
    q = Quantity(value=Decimal(52), unit=Unit.CURRENCY, currency="USD", scale="billions")  # type: ignore[arg-type]
    done = await verify([claim("C1", WRONG, numeric=q)])
    fixed = next(c for c in done.outcome.claims if c.claim_id == "C1")
    assert fixed.numeric is not None
    assert fixed.numeric.base_value == Decimal("61858000000")


async def test_a_downgraded_claim_is_reported_with_its_reason() -> None:
    done = await verify(
        [claim("C1", "Microsoft net income was $21.9 billion in FY2023.", evidence_ids=("E7",))]
    )
    assert "independent origin" in (done.result("C1").note or "")
