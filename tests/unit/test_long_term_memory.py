"""Long-term memory service (P19): freshness, substitution, supersede, entity filter, counters.

Each test runs over a temp-dir Chroma collection and a deterministic hash embedder, so which
passage comes back is predictable and nothing touches the network.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.models.enums import ClaimKind, DocType, EntityKind, QueryType, ReportSection, Verdict
from ara.models.primitives import EntityRef
from ara.models.recall import MemoryFilter, RecallResult
from ara.models.report import Claim, VerifChecks, VerifResult
from memory.context_models import ContextSnapshot
from memory.recall_models import VerifiedClaim, verified_claims_from
from memory.recall_policy import load_recall_policy
from memory.service import LongTermMemory
from tests.unit.ltm_support import (
    COMPANIES,
    SESSION_A,
    SESSION_B,
    numeric_evidence,
    open_second_session,
    policy,
    profile,
    seed_risk,
    seed_transcript,
    service,
    text_evidence,
)
from tests.unit.memory_support import NOW, SESSION, Rig, make_rig, meta

SEC_ARGS = {"ticker": "ALFA", "filing_type": "10-K", "year": 2025, "section": "risk_factors"}


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


# ------------------------------------------------------------------ policy and freshness
def test_policy_loads_and_resolves_lifetimes_from_ttl_yaml() -> None:
    p = policy()
    assert p.cache_ttl_seconds["10-K"] == 2_592_000  # sec_filing, 30 d
    assert p.cache_ttl_seconds["news_article"] == 21_600  # news_sentiment, 6 h
    assert p.cache_ttl_seconds["earnings_transcript"] == 7_776_000
    assert p.cache_ttl_seconds["calculation"] is None


def test_an_unknown_cache_class_fails_loudly(tmp_path: Path) -> None:
    import shutil

    from ara.config import project_root

    for name in ("recall.yaml", "ttl.yaml"):
        shutil.copy(project_root() / "config" / name, tmp_path / name)
    text = (tmp_path / "recall.yaml").read_text(encoding="utf-8")
    (tmp_path / "recall.yaml").write_text(
        text.replace("sec_filing\n", "sec_filng\n", 1), encoding="utf-8"
    )
    with pytest.raises(ConfigError, match="sec_filng"):
        load_recall_policy(tmp_path)


async def test_freshness_is_the_tool_cache_lifetime_not_the_retention_lifetime(rig: Rig) -> None:
    await rig.memory.store(
        "Alfa Robotics wins a warehouse contract",
        meta(ticker="ALFA", source_type=DocType.NEWS_ARTICLE, source_url="https://news.test/a"),
    )
    (record,) = await rig.store.list_records(MemoryFilter())
    p = policy()
    assert p.freshness(record, NOW + timedelta(hours=5)).ok
    late = p.freshness(record, NOW + timedelta(hours=7))  # inside the 7 d retention, past 6 h
    assert not late.ok
    assert "reused for at most 6.0 h" in (late.reason or "")
    gone = p.freshness(record, NOW + timedelta(days=8))
    assert not gone.ok
    assert "retention" in (gone.reason or "")


async def test_filing_freshness_boundary(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    (record,) = await rig.store.list_records(MemoryFilter())
    p = policy()
    assert p.freshness(record, NOW + timedelta(days=30)).ok
    assert not p.freshness(record, NOW + timedelta(days=30, seconds=1)).ok


async def test_a_calculation_or_unmapped_type_is_never_substitutable(rig: Rig) -> None:
    await rig.memory.store(
        "Alfa gross margin recomputed",
        meta(ticker="ALFA", source_type=DocType.CALCULATION, source_url=None, accession=None),
    )
    await rig.memory.store(
        "Alfa note",
        meta(ticker="ALFA", source_type=DocType.MEMORY_RECORD, source_url=None, accession=None),
    )
    p = policy()
    for r in await rig.store.list_records(MemoryFilter()):
        verdict = p.freshness(r, NOW)
        assert not verdict.ok
        assert "never reused" in (verdict.reason or "") or "no freshness rule" in (
            verdict.reason or ""
        )


# ------------------------------------------------------------------ substitution
async def test_a_fresh_matching_record_replaces_the_call_and_keeps_its_source(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    sub = await ltm.recall_before_call("sec_filing_search", SEC_ARGS, step_id="S2")
    assert sub is not None
    assert sub.ticker == "ALFA"
    assert sub.tool == "sec_filing_search"
    ev = sub.evidence[0]
    assert ev.entity_id == "ALFA"
    assert ev.source.doc_type is DocType.FILING_10K
    assert ev.source.accession
    assert ev.source.url
    assert "sec.gov" in ev.source.url
    assert ev.period is not None
    assert ev.period.fiscal_label == "FY2025"
    assert sub.hits[0].satisfied_step == "S2"
    assert sub.hits[0].ticker == "ALFA"
    assert sub.hits[0].verified
    assert ltm.ledger.snapshot().calls_avoided == {"sec_filing_search": 1}


async def test_a_stale_record_does_not_replace_the_call_and_says_why(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    rig.clock.advance(days=31)
    ltm = service(rig)
    found = await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "reused for at most 30.0 d" in (found.reason or "")
    snap = ltm.ledger.snapshot()
    assert snap.misses == {"stale": 1}
    assert snap.total_calls_avoided == 0


async def test_only_another_period_is_not_a_substitute(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", "FY2024")
    ltm = service(rig)
    found = await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "other periods" in (found.reason or "")


async def test_a_low_confidence_record_is_not_a_substitute(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", confidence=0.5)
    found = await service(rig).lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "below 0.70" in (found.reason or "")


async def test_confidence_decays_with_age_until_it_stops_qualifying(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", confidence=0.71)
    ltm = service(rig)
    assert (await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)).substitution is not None
    rig.clock.advance(days=29)  # still fresh for a filing, but confidence has decayed
    found = await ltm.lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "after age decay" in (found.reason or "")


async def test_an_unverified_record_substitutes_but_is_disclosed(rig: Rig) -> None:
    await seed_risk(rig, "ALFA", verified=False)
    sub = await service(rig).recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    assert any("unverified" in d for d in sub.disclosures)
    assert any("not a live sec_filing_search call" in d for d in sub.disclosures)
    assert sub.hits[0].verified is False


@pytest.mark.parametrize(
    ("tool", "args", "code"),
    [
        ("web_search", {"query": "alfa robotics"}, "tool_not_substitutable"),
        ("financial_data_api", {"ticker": "ALFA"}, "tool_not_substitutable"),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-K", "section": "risk_factors"},
            "arguments_not_specific",
        ),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-K", "year": 2025},
            "arguments_not_specific",
        ),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-Q", "year": 2025, "section": "mdna"},
            "doc_type_not_held",
        ),
        (
            "sec_filing_search",
            {"ticker": "ALFA", "filing_type": "10-K", "year": 2025, "section": "exhibits"},
            "section_not_held",
        ),
        ("company_profile", {}, "no_entity"),
    ],
)
async def test_what_memory_cannot_answer_is_refused_with_a_counted_reason(
    rig: Rig, tool: str, args: dict[str, object], code: str
) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    found = await ltm.lookup_before_call(tool, args)
    assert found.substitution is None
    assert found.reason
    assert ltm.ledger.snapshot().misses == {code: 1}


async def test_a_section_other_than_the_one_asked_is_not_returned(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")  # item_1a
    found = await service(rig).lookup_before_call(
        "sec_filing_search", {**SEC_ARGS, "section": "mdna"}
    )
    assert found.substitution is None


async def test_a_transcript_needs_enough_passages_to_be_the_call(rig: Rig) -> None:
    await seed_transcript(rig, "BRVO", 2)
    ltm = service(rig)
    args = {"ticker": "BRVO", "quarter": "Q4", "year": 2026}
    short = await ltm.lookup_before_call("earnings_transcript", args)
    assert short.substitution is None
    assert "needs 3 passage(s)" in (short.reason or "")
    await seed_transcript(rig, "BRVO", 3)
    full = await ltm.recall_before_call("earnings_transcript", args)
    assert full is not None
    assert len(full.evidence) == 3
    assert {e.period.fiscal_label for e in full.evidence if e.period} == {"FY2026Q4"}


async def test_company_profile_is_substituted_from_a_stored_profile(rig: Rig) -> None:
    await rig.memory.store(
        "Dana Roe, Chief Executive Officer of Charlie Cloud, the datacenter business",
        meta(
            chunk_type="evidence_text:executive_officer",
            ticker="CHLY",
            source_type=DocType.COMPANY_PROFILE,
            accession=None,
            source_url="https://sec.gov/cgi-bin/browse?CIK=chly",
        ),
    )
    look = await service(rig).lookup_before_call("company_profile", {"ticker": "chly"})
    sub = look.substitution
    assert sub is not None
    assert sub.ticker == "CHLY"


async def test_a_stored_profile_without_officers_does_not_stand_in(rig: Rig) -> None:
    await rig.memory.store(
        "company profile Charlie Cloud sector technology business datacenter",
        meta(
            ticker="CHLY",
            source_type=DocType.COMPANY_PROFILE,
            accession=None,
            source_url="https://sec.gov/cgi-bin/browse?CIK=chly",
        ),
    )
    look = await service(rig).lookup_before_call("company_profile", {"ticker": "chly"})
    assert look.substitution is None
    assert "executive_officer record" in (look.reason or "")


async def test_arguments_may_be_a_pydantic_model(rig: Rig) -> None:
    from tools.sec_models import SecFilingArgs

    await seed_risk(rig, "ALFA")
    args = SecFilingArgs(ticker="ALFA", filing_type="10-K", year=2025, section="risk_factors")
    assert await service(rig).recall_before_call("sec_filing_search", args) is not None


async def test_only_the_asked_company_is_ever_returned(rig: Rig) -> None:
    for t in COMPANIES:
        await seed_risk(rig, t)
    sub = await service(rig).recall_before_call("sec_filing_search", {**SEC_ARGS, "ticker": "BRVO"})
    assert sub is not None
    assert {e.entity_id for e in sub.evidence} == {"BRVO"}
    assert all("Alfa" not in (e.text or "") for e in sub.evidence)


async def test_a_leaky_store_cannot_contaminate_the_substitute(rig: Rig) -> None:
    """Defence in depth: even if a search ignored the ticker filter, the service rechecks."""
    await seed_risk(rig, "ALFA")
    await seed_risk(rig, "BRVO")
    real = rig.memory.search

    async def leaky(
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        assert memory_filter is not None
        loose = memory_filter.model_copy(update={"ticker": None})
        return await real(query, top_k=top_k, memory_filter=loose)

    rig.memory.search = leaky  # type: ignore[method-assign]
    ltm = service(rig)
    sub = await ltm.recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    assert {e.entity_id for e in sub.evidence} == {"ALFA"}
    assert ltm.ledger.snapshot().contamination_blocked >= 1


async def test_the_call_is_not_counted_until_memory_replaces_it_and_can_be_declined(
    rig: Rig,
) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    miss = await ltm.lookup_before_call("web_search", {"query": "x y"})
    assert miss.substitution is None
    assert ltm.ledger.snapshot().total_calls_avoided == 0
    sub = await ltm.recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    assert ltm.ledger.snapshot().total_calls_avoided == 1
    assert ltm.decline(sub) is True
    assert ltm.ledger.snapshot().total_calls_avoided == 0
    assert ltm.ledger.snapshot().records_used == ()
    assert ltm.decline(sub) is False


# ------------------------------------------------------------------ counters
async def test_ab4_is_calls_avoided_over_external_calls_made(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    ltm = service(rig)
    assert ltm.ledger.snapshot().ab4 is None  # nothing measured is not a score
    await ltm.recall_before_call("sec_filing_search", SEC_ARGS)
    await ltm.recall_before_call("sec_filing_search", SEC_ARGS)  # a second, separate call avoided
    ltm.note_external_call("financial_data_api")
    ltm.note_external_call("web_search", 3)
    snap = ltm.ledger.snapshot()
    assert snap.total_calls_avoided == 2
    assert snap.total_external_calls == 4
    assert snap.ab4 == pytest.approx(0.5)
    assert len(snap.records_used) == 1  # one record answered both


def test_a_negative_call_count_is_rejected() -> None:
    from memory.recall_counters import SubstitutionLedger

    with pytest.raises(ValueError, match="negative"):
        SubstitutionLedger().record_external_call("web_search", -1)


# ------------------------------------------------------------------ recall for the plan
async def test_plan_recall_is_entity_correct_with_provenance_for_three_entities(rig: Rig) -> None:
    for t in COMPANIES:
        await seed_risk(rig, t)
        await seed_transcript(rig, t, 2)
    ltm = service(rig)
    report = await ltm.plan_recall(profile("ALFA", "BRVO", "CHLY"))
    by_ticker: dict[str, list[str]] = {t: [] for t in COMPANIES}
    for h in report.hits:
        assert h.ticker in COMPANIES
        assert h.accession or h.source_url, "every hit names its original source"
        assert h.effective_confidence is not None
        assert h.researcher_session == SESSION
        by_ticker[h.ticker or ""].append(h.content_preview)
    for ticker, previews in by_ticker.items():
        assert previews, f"no hit for {ticker}"
        others = [w for t, (_, v) in COMPANIES.items() if t != ticker for w in v.split()]
        for text in previews:
            assert ticker in text
            assert not any(w in text for w in others)
    assert report.contamination_blocked == 0


async def test_plan_recall_skips_what_has_no_ticker_and_says_so(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    p = profile("ALFA").model_copy(
        update={
            "entities": (
                *profile("ALFA").entities,
                EntityRef(name="Cloud segment", kind=EntityKind.SEGMENT),
            )
        }
    )
    report = await service(rig).plan_recall(p)
    assert report.skipped_entities == ("Cloud segment",)
    assert any("Cloud segment" in n for n in report.notes)
    assert report.hits
    assert {h.ticker for h in report.hits} == {"ALFA"}


async def test_plan_recall_reports_when_the_asked_period_is_not_held(rig: Rig) -> None:
    from tests.unit.memory_support import period

    await seed_risk(rig, "ALFA", "FY2024")
    report = await service(rig).plan_recall(profile("ALFA", periods=(period("FY2025"),)))
    assert report.hits
    assert {h.fiscal_label for h in report.hits} == {"FY2024"}
    assert any("nothing held for FY2025" in n for n in report.notes)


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
