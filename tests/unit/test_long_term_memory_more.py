"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ara.models.enums import ClaimKind, DocType, QueryType, ReportSection, Verdict
from ara.models.recall import MemoryFilter
from ara.models.report import Claim, VerifChecks, VerifResult
from memory.context_models import ContextSnapshot
from memory.recall_models import VerifiedClaim, verified_claims_from
from memory.service import LongTermMemory
from tests.unit.ltm_support import (
    SESSION_A,
    SESSION_B,
    numeric_evidence,
    open_second_session,
    policy,
    profile,
    seed_risk,
    service,
    text_evidence,
)
from tests.unit.memory_support import NOW, Rig, make_rig
from tests.unit.test_long_term_memory_support import (
    SEC_ARGS,
    rig,  # noqa: F401
)


async def test_plan_recall_on_an_empty_store_is_empty_not_an_error(rig: Rig) -> None:
    assert await service(rig).recall_for_plan(profile("ALFA")) == []


async def test_plan_recall_uses_the_users_words_and_metric_focus(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    p = profile("ALFA", qtype=QueryType.FULL_REPORT).model_copy(
        update={"metric_focus": ("Revenue",)}
    )
    ltm = service(rig)
    topics = ltm._topics(p, "supply chain exposure")
    assert topics[0] == "supply chain exposure"
    assert "Revenue trend and drivers" in topics
    assert len(topics) <= policy().plan.max_topics_per_entity


async def test_plan_recall_does_not_count_as_a_replaced_call(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    assert await ltm.recall_for_plan(profile("ALFA"))
    assert ltm.ledger.snapshot().total_calls_avoided == 0


# ------------------------------------------------------------------ write
async def test_write_incremental_is_unverified_confidence_tagged_and_session_stamped(
    rig: Rig,
) -> None:
    ltm = service(rig)
    report = await ltm.write_incremental(
        [
            text_evidence(
                "E1",
                "alfa",
                "Alfa Robotics reported warehouse robot demand growth",
                tier=4,
                confidence=0.9,
                doc_type=DocType.NEWS_ARTICLE,
                tool="web_search",
                accession=None,
                url="https://news.test/alfa",
            )
        ]
    )
    assert report.written == 1
    assert not report.rejected
    (record,) = await rig.store.list_records(MemoryFilter())
    assert record.ticker == "ALFA"
    assert record.verified is False
    assert record.researcher_session == SESSION_A
    assert record.confidence == pytest.approx(0.7)  # capped by the tier-4 ceiling
    assert record.entity_ids == ("ALFA",)
    assert record.tier == 4


async def test_evidence_without_an_entity_tag_is_refused(rig: Rig) -> None:
    ltm = service(rig)
    report = await ltm.write_incremental(
        [text_evidence("E1", None, "Revenue grew 12 percent in the year")]
    )
    assert [i.status for i in report.items] == ["rejected"]
    assert "any" in report.items[0].reason
    assert await rig.store.count() == 0
    assert ltm.ledger.snapshot().writes_rejected == {"no_entity_tag": 1}


async def test_a_cik_tag_is_resolved_or_refused(rig: Rig) -> None:
    ltm = LongTermMemory(
        rig.memory, policy(), session_id=SESSION_A, clock=rig.clock, cik_to_ticker={"1234": "ALFA"}
    )
    good = text_evidence(
        "E1", "0000001234", "Alfa Robotics filed its annual report on warehouse robots"
    )
    bad = text_evidence("E2", "0000009999", "Some other filer describes its own annual report")
    junk = text_evidence("E3", "not a ticker!", "Some junk entity text for the test")
    report = await ltm.write_incremental([good, bad, junk])
    assert [i.status for i in report.items] == ["created", "rejected", "rejected"]
    assert ltm.ledger.snapshot().writes_rejected == {"entity_not_ticker": 2}
    (record,) = await rig.store.list_records(MemoryFilter())
    assert record.ticker == "ALFA"


async def test_evidence_that_came_from_memory_is_not_written_back(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    sub = await service(rig).recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    ltm = service(rig, SESSION_B)
    report = await ltm.write_incremental(sub.evidence)
    assert {i.status for i in report.items} == {"rejected"}
    assert ltm.ledger.snapshot().writes_rejected == {"from_memory": len(sub.evidence)}
    assert await rig.store.count() == 1


async def test_a_report_or_a_memory_record_is_not_a_source_finding(rig: Rig) -> None:
    ltm = service(rig)
    ev = text_evidence(
        "E1",
        "ALFA",
        "A composed paragraph about Alfa",
        doc_type=DocType.REPORT,
        url=None,
        accession=None,
    )
    report = await ltm.write_incremental([ev])
    assert report.items[0].status == "rejected"


async def test_statement_figures_go_to_the_structured_store_and_prose_numbers_to_the_vector_store(
    rig: Rig,
) -> None:
    ltm = service(rig)
    await ltm.write_incremental(
        [
            numeric_evidence("E1", "ALFA", "1200"),
            numeric_evidence(
                "E2",
                "ALFA",
                "300",
                doc_type=DocType.CALCULATION,
                accession=None,
                url=None,
                metric="OperatingIncome",
            ),
        ]
    )
    assert await rig.structured.count() == 1
    (prose,) = await rig.store.list_records(MemoryFilter())
    assert prose.chunk_type == "numeric_fact"
    assert "OperatingIncome" in prose.content
    assert prose.verified is False


async def test_text_evidence_with_a_statement_source_is_refused(rig: Rig) -> None:
    ev = text_evidence(
        "E1",
        "ALFA",
        "Alfa statement discussion text",
        doc_type=DocType.FINANCIAL_STATEMENT,
        tool="financial_data_api",
    )
    report = await service(rig).write_incremental([ev])
    assert report.items[0].status == "rejected"
    assert "structured" in report.items[0].reason


async def test_a_restated_figure_supersedes_the_old_one_and_recall_excludes_it(rig: Rig) -> None:
    ltm = service(rig)
    first = numeric_evidence(
        "E1", "ALFA", "1200", doc_type=DocType.XBRL_FACTS, accession="0000111111-24-000001"
    )
    again = numeric_evidence(
        "E2", "ALFA", "1180", doc_type=DocType.XBRL_FACTS, accession="0000222222-25-000009"
    )
    r1 = await ltm.write_incremental([first])
    r2 = await ltm.write_incremental([again])
    assert r1.items[0].status == "created"
    assert r2.items[0].status == "created"
    live = await rig.structured.query(MemoryFilter(ticker="ALFA"), limit=10)
    assert [r.id for r in live] == [r2.items[0].record_id]
    assert "1180" in live[0].content
    both = await rig.structured.query(
        MemoryFilter(ticker="ALFA", include_superseded=True), limit=10
    )
    assert len(both) == 2


async def test_a_restated_text_finding_supersedes_by_evidence_id(rig: Rig) -> None:
    ltm = service(rig)
    await ltm.write_incremental(
        [
            text_evidence(
                "E1", "ALFA", "Alfa Robotics guided warehouse robots revenue to 100 million"
            )
        ]
    )
    out = await ltm.write_incremental(
        [
            text_evidence(
                "E2",
                "ALFA",
                "Alfa Robotics revised warehouse robots guidance to 90 million",
                supersedes="E1",
            )
        ]
    )
    assert out.items[0].status == "created"
    live = await rig.store.list_records(MemoryFilter(ticker="ALFA"))
    assert len(live) == 1
    assert "revised" in live[0].content
    old = await rig.store.list_records(MemoryFilter(ticker="ALFA", include_superseded=True))
    assert len(old) == 2


async def test_identical_evidence_is_deduplicated(rig: Rig) -> None:
    ltm = service(rig)
    ev = text_evidence("E1", "ALFA", "Alfa Robotics launched a new warehouse robot line")
    first = await ltm.write_incremental([ev])
    second = await ltm.write_incremental([ev.model_copy(update={"evidence_id": "E9"})])
    assert first.items[0].status == "created"
    assert second.items[0].status == "skipped"
    assert await rig.store.count() == 1


async def test_a_store_outage_queues_the_write_and_is_reported(rig: Rig) -> None:
    rig.embedder.fail = True
    report = await service(rig).write_incremental(
        [text_evidence("E1", "ALFA", "Alfa Robotics announced a plant in the north")]
    )
    assert report.items[0].status == "queued"
    assert report.written == 1


async def test_write_back_hook_records_the_session_evidence(rig: Rig) -> None:
    ltm = service(rig)
    snap = ContextSnapshot(
        session_id="ses_x",
        taken_at=NOW,
        query="q",
        evidence=(text_evidence("E1", "ALFA", "Alfa Robotics expanded its warehouse robot plant"),),
    )
    await ltm.write_back(snap)
    assert await rig.store.count() == 1


# ------------------------------------------------------------------ finalize
async def test_finalize_upgrades_only_what_this_session_wrote_and_verified(rig: Rig) -> None:
    ltm = service(rig)
    await ltm.write_incremental(
        [
            text_evidence("E1", "ALFA", "Alfa Robotics warehouse robots shipped more units"),
            text_evidence("E2", "ALFA", "Alfa Robotics unrelated note that nobody verified"),
        ]
    )
    report = await ltm.finalize_session(
        [VerifiedClaim(claim_id="C1", evidence_ids=("E1", "E-recalled"), confidence=0.8)]
    )
    assert len(report.upgraded) == 1
    assert report.unmatched_evidence_ids == ("E-recalled",)
    by_text = {r.content: r for r in await rig.store.list_records(MemoryFilter())}
    assert by_text["Alfa Robotics warehouse robots shipped more units"].verified is True
    assert by_text["Alfa Robotics warehouse robots shipped more units"].confidence == pytest.approx(
        0.8
    )
    assert by_text["Alfa Robotics unrelated note that nobody verified"].verified is False


async def test_finalize_takes_the_lowest_confidence_and_never_downgrades_a_verified_record(
    rig: Rig,
) -> None:
    ltm = service(rig)
    await ltm.write_incremental(
        [text_evidence("E1", "ALFA", "Alfa Robotics robots backlog rose in the year")]
    )
    claims = [
        VerifiedClaim(claim_id="C1", evidence_ids=("E1",), confidence=0.9),
        VerifiedClaim(claim_id="C2", evidence_ids=("E1",), confidence=0.6),
    ]
    first = await ltm.finalize_session(claims)
    assert len(first.upgraded) == 1
    again = await ltm.finalize_session(
        [VerifiedClaim(claim_id="C3", evidence_ids=("E1",), confidence=0.2)]
    )
    assert again.upgraded == ()
    assert len(again.already_verified) == 1
    (record,) = await rig.store.list_records(MemoryFilter())
    assert record.confidence == pytest.approx(0.6)


async def test_finalize_upgrades_structured_statement_records_too(rig: Rig) -> None:
    ltm = service(rig)
    await ltm.write_incremental([numeric_evidence("E1", "ALFA", "1200")])
    report = await ltm.finalize_session(
        [VerifiedClaim(claim_id="C1", evidence_ids=("E1",), confidence=0.9)]
    )
    assert len(report.upgraded) == 1
    (record,) = await rig.structured.query(MemoryFilter(ticker="ALFA"), limit=5)
    assert record.verified is True


def test_only_verified_verdicts_become_verified_claims() -> None:
    def claim(cid: str) -> Claim:
        return Claim(
            claim_id=cid,
            text="Alfa grew",
            kind=ClaimKind.FACT,
            evidence_ids=("E1",),
            section=ReportSection.EXECUTIVE_SUMMARY,
            confidence=0.9,
        )

    results = [
        VerifResult(claim_id="C1", verdict=Verdict.VERIFIED, checks=VerifChecks(), confidence=0.7),
        VerifResult(claim_id="C2", verdict=Verdict.DOWNGRADED, confidence=0.4, note="weak"),
        VerifResult(claim_id="C4", verdict=Verdict.UNVERIFIABLE, confidence=0.3, note="one source"),
        VerifResult(
            claim_id="C5", verdict=Verdict.CORRECTED, confidence=0.8, corrected_text="Alfa grew 3%"
        ),
        VerifResult(claim_id="C6", verdict=Verdict.REMOVED, confidence=0.1, note="wrong entity"),
    ]
    claims = [claim(c) for c in ("C1", "C2", "C3", "C4", "C5", "C6")]
    got = verified_claims_from(claims, results)
    assert [(c.claim_id, c.confidence) for c in got] == [("C1", 0.7)]


# ------------------------------------------------------------------ two sessions
async def test_session_b_recalls_what_session_a_wrote_and_verified(tmp_path: Path) -> None:
    rig_a = make_rig(tmp_path)
    a = service(rig_a, SESSION_A)
    await a.write_incremental(
        [
            text_evidence(
                "E1",
                "ALFA",
                "ALFA 10-K 2025 risk_factors: Alfa Robotics warehouse robots actuators supply risk",
            ),
            text_evidence(
                "E2",
                "BRVO",
                "BRVO 10-K 2025 risk_factors: Bravo Semiconductor wafer foundry yield risk",
            ),
        ]
    )
    await a.finalize_session([VerifiedClaim(claim_id="C1", evidence_ids=("E1",), confidence=0.85)])
    rig_a.structured.close()

    b = open_second_session(tmp_path, rig_a, SESSION_B)
    report = await b.plan_recall(profile("ALFA", "BRVO"))
    got = {h.ticker: h for h in report.hits}
    assert set(got) == {"ALFA", "BRVO"}
    assert got["ALFA"].researcher_session == SESSION_A
    assert got["ALFA"].verified is True
    assert got["BRVO"].researcher_session == SESSION_A
    assert got["BRVO"].verified is False
    assert b.session_id == SESSION_B
    assert "Alfa" in got["ALFA"].content_preview
    assert "Bravo" not in got["ALFA"].content_preview
    assert b.ledger.snapshot().total_calls_avoided == 0  # B's counters start from zero

    # And the same records are cited from memory as evidence of the original filing.
    sub = await b.recall_before_call(
        "sec_filing_search", {**SEC_ARGS, "ticker": "ALFA", "section": "risk_factors"}
    )
    assert sub is None  # A wrote prose evidence without a chunk_key, so it is not "the section"
    assert datetime(2026, 10, 7, tzinfo=UTC) <= NOW + timedelta(days=1)
