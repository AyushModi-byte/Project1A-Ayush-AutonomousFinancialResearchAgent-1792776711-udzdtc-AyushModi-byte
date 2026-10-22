"""Edge cases of the long-term memory service: config validation, degraded stores, rechecks."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ara.config import project_root
from ara.errors import ConfigError, MemoryStoreError
from ara.models.enums import DocType
from ara.models.recall import MemoryFilter, RecallResult
from memory.recall_counters import SubstitutionLedger
from memory.recall_models import VerifiedClaim
from memory.recall_policy import load_recall_policy
from memory.service import LongTermMemory
from tests.unit.ltm_support import (
    COMPANIES,
    SESSION_A,
    numeric_evidence,
    open_second_session,
    policy,
    profile,
    seed_risk,
    seed_transcript,
    service,
    text_evidence,
)
from tests.unit.memory_support import Rig, make_rig, meta, period

SEC_ARGS = {"ticker": "ALFA", "filing_type": "10-K", "year": 2025, "section": "risk_factors"}


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


def _config_with(tmp_path: Path, old: str, new: str) -> Path:
    for name in ("recall.yaml", "ttl.yaml"):
        shutil.copy(project_root() / "config" / name, tmp_path / name)
    text = (tmp_path / "recall.yaml").read_text(encoding="utf-8")
    assert old in text
    (tmp_path / "recall.yaml").write_text(text.replace(old, new, 1), encoding="utf-8")
    return tmp_path


# ------------------------------------------------------------------ configuration
def test_a_missing_or_malformed_config_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_recall_policy(tmp_path)
    (tmp_path / "recall.yaml").write_text("- not a mapping", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_recall_policy(tmp_path)


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("doc_type: company_profile", "doc_type: company_profil", "company_profil"),
        ('allowed_doc_types: ["10-K"]', "allowed_doc_types: []", "allowed_doc_types"),
        ("      doc_type: company_profile\n", "", "exactly one"),
        ("tier_confidence_ceiling: { 1: 1.0,", "tier_confidence_ceiling: { 6: 1.0, 1: 1.0,", "1-5"),
        ("2: 0.95,", "2: 1.95,", "within 0-1"),
        ("min_hits: 3", "min_hits: 0", "min_hits"),
    ],
)
def test_a_bad_policy_fails_at_load(tmp_path: Path, old: str, new: str, match: str) -> None:
    config = _config_with(tmp_path, old, new)
    with pytest.raises(ConfigError, match=match):
        load_recall_policy(config)


async def test_an_unmapped_source_type_is_not_substitutable(rig: Rig) -> None:
    await rig.memory.store(
        "Alfa deck",
        meta(ticker="ALFA", source_type=DocType.FILING_S1, accession="0000111111-25-000001"),
    )
    (record,) = await rig.store.list_records(MemoryFilter())
    stripped = policy().model_copy(update={"cache_ttl_seconds": {}})
    verdict = stripped.freshness(record, rig.clock.now())
    assert not verdict.ok
    assert "no freshness rule" in (verdict.reason or "")


def test_a_session_id_must_be_a_valid_record_identity(rig: Rig) -> None:
    with pytest.raises(ValueError, match="at least 4"):
        LongTermMemory(rig.memory, policy(), session_id="x")


# ------------------------------------------------------------------ degraded store
async def test_an_unreadable_store_degrades_plan_recall_to_no_hits(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")

    async def broken(*args: object, **kwargs: object) -> RecallResult:
        raise MemoryStoreError("disk offline")

    rig.memory.search = broken  # type: ignore[method-assign]
    report = await service(rig).plan_recall(profile("ALFA"))
    assert report.hits == ()
    assert any("memory unavailable for ALFA (disk offline)" in n for n in report.notes)


# ------------------------------------------------------------------ the recheck is independent
async def test_hits_are_rechecked_when_a_search_ignores_every_filter(rig: Rig) -> None:
    """A store that returned the wrong period, section or kind of record would still be refused."""
    await seed_risk(rig, "ALFA", "FY2024")  # right section, wrong period
    await rig.memory.store(
        "ALFA 10-K 2025 risk_factors mdna: Alfa Robotics warehouse robots results",
        meta(
            ticker="ALFA",
            period=period("FY2025"),
            chunk_key="ALFA|10-K|item_7|part-0",
            chunk_type="sec_section",
        ),
    )  # right period, wrong section
    await seed_transcript(rig, "ALFA", 1)  # right company, wrong kind of source
    real = rig.memory.search

    async def loose(
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        return await real(query, top_k=top_k, memory_filter=MemoryFilter(ticker="ALFA"))

    rig.memory.search = loose  # type: ignore[method-assign]
    found = await service(rig).lookup_before_call("sec_filing_search", SEC_ARGS)
    assert found.substitution is None
    assert "not for period FY2025" in (found.reason or "")
    assert "not from the requested section" in (found.reason or "")
    assert "a different kind of source" in (found.reason or "")


# ------------------------------------------------------------------ write edges
async def test_evidence_dates_come_from_the_most_specific_stated_source(rig: Rig) -> None:
    ltm = service(rig)
    dated = numeric_evidence(
        "E1", "ALFA", "10", doc_type=DocType.CALCULATION, accession=None, url=None
    )
    undated_source = dated.model_copy(
        update={
            "evidence_id": "E2",
            "metric": "OperatingIncome",
            "source": dated.source.model_copy(update={"as_of": None}),
        }
    )
    await ltm.write_incremental([dated, undated_source])
    records = await rig.store.list_records(MemoryFilter())
    assert len(records) == 2
    # E1 is dated by the source's as_of, E2 (no as_of anywhere) by the period's last day.
    assert {r.date for r in records} == {datetime(2025, 6, 30, tzinfo=UTC)}
    assert {r.source_type for r in records} == {DocType.CALCULATION}


async def test_blank_and_oversized_content_is_refused(rig: Rig) -> None:
    ltm = service(rig)
    report = await ltm.write_incremental([text_evidence("E1", "ALFA", "   ")])
    assert report.items[0].status == "rejected"
    assert "no content" in report.items[0].reason
    tight = policy().model_copy(
        update={"write": policy().write.model_copy(update={"content_max_chars": 200})}
    )
    small = LongTermMemory(rig.memory, tight, session_id=SESSION_A, clock=rig.clock)
    out = await small.write_incremental([text_evidence("E2", "ALFA", "robots " * 60)])
    assert out.items[0].status == "rejected"
    assert "exceed the 200" in out.items[0].reason
    assert small.ledger.snapshot().writes_rejected == {"too_long": 1}


async def test_a_supersede_target_in_the_other_store_is_rejected_not_raised(rig: Rig) -> None:
    ltm = service(rig)
    await ltm.write_incremental([numeric_evidence("E1", "ALFA", "1200")])  # structured store
    report = await ltm.write_incremental(
        [text_evidence("E2", "ALFA", "Alfa Robotics restated its warehouse view", supersedes="E1")]
    )
    assert report.items[0].status == "rejected"
    assert "supersedes_id" in report.items[0].reason
    assert ltm.ledger.snapshot().writes_rejected == {"schema": 1}


async def test_different_providers_for_the_same_figure_stay_separate_records(rig: Rig) -> None:
    ltm = service(rig)
    a = numeric_evidence("E1", "ALFA", "1200", accession=None, url="https://fmp.test/a")
    b = numeric_evidence("E2", "ALFA", "1195", accession=None, url="https://www.yahoo.test/b")
    await ltm.write_incremental([a, b])
    live = await rig.structured.query(MemoryFilter(ticker="ALFA"), limit=10)
    assert len(live) == 2


# ------------------------------------------------------------------ ledger edges
def test_a_substitution_is_counted_once_per_id_and_void_is_exact() -> None:
    ledger = SubstitutionLedger()
    ledger.record_avoided("sub_1", "web", ())
    ledger.record_avoided("sub_1", "web", ())
    ledger.record_avoided("sub_2", "web", ())
    assert ledger.snapshot().calls_avoided == {"web": 2}
    assert ledger.void("sub_1")
    assert ledger.snapshot().calls_avoided == {"web": 1}
    assert not ledger.void("sub_unknown")


async def test_a_filings_own_filing_date_is_the_record_date(rig: Rig) -> None:
    ev = text_evidence("E1", "ALFA", "Alfa Robotics annual report on warehouse robots").model_copy(
        update={"filing_date": datetime(2025, 8, 1, tzinfo=UTC)}
    )
    await service(rig).write_incremental([ev])
    (record,) = await rig.store.list_records(MemoryFilter())
    assert record.date == datetime(2025, 8, 1, tzinfo=UTC)


async def test_a_passage_found_by_several_topics_is_returned_once_best_first(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    await seed_transcript(rig, "ALFA", 1)
    hits = await service(rig).recall_for_plan(profile("ALFA"), query="ALFA risk_factors Alfa")
    ids = [h.record_id for h in hits]
    assert len(ids) == len(set(ids)) == 2
    scores = [h.rerank_score for h in hits]
    assert scores == sorted(scores, reverse=True)


async def test_plan_recall_drops_and_counts_a_passage_tagged_with_another_company(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    await seed_risk(rig, "BRVO")
    real = rig.memory.search

    async def loose(
        query: str,
        *,
        top_k: int,
        memory_filter: MemoryFilter | None = None,
        include_embedding: bool = False,
    ) -> RecallResult:
        return await real(query, top_k=top_k, memory_filter=MemoryFilter())

    rig.memory.search = loose  # type: ignore[method-assign]
    ltm = service(rig)
    report = await ltm.plan_recall(
        profile("ALFA"), query="Bravo Semiconductor faces risk factors in wafer foundry"
    )
    assert report.hits
    assert {h.ticker for h in report.hits} == {"ALFA"}
    assert report.contamination_blocked >= 1
    assert ltm.ledger.snapshot().contamination_blocked == report.contamination_blocked


async def test_challenge_7_style_theme_recall_over_three_entities(tmp_path: Path) -> None:
    """Session A researched three companies; session B asks for a theme across all of them."""
    rig_a = make_rig(tmp_path)
    a = service(rig_a, SESSION_A)
    theme = "supply disruption risk"
    evidence = [
        text_evidence(
            f"E{n}",
            ticker,
            f"{ticker} 10-K risk_factors: {name} flags {theme} in {vocab}",
            url=f"https://www.sec.gov/Archives/edgar/data/{n}/{ticker.lower()}-10k.htm",
            accession=f"0000{n:06d}-25-000001",
        )
        for n, (ticker, (name, vocab)) in enumerate(COMPANIES.items(), start=1)
    ]
    await a.write_incremental(evidence)
    await a.finalize_session(
        [
            VerifiedClaim(claim_id=f"C{n}", evidence_ids=(f"E{n}",), confidence=0.9)
            for n in (1, 2, 3)
        ]
    )
    rig_a.structured.close()

    b = open_second_session(tmp_path, rig_a)
    hits = await b.recall_for_plan(profile("ALFA", "BRVO", "CHLY"), query=theme)
    assert {h.ticker for h in hits} == set(COMPANIES)
    for ticker, (name, _) in COMPANIES.items():
        own = [h for h in hits if h.ticker == ticker]
        assert own
        for h in own:
            assert name in h.content_preview
            assert not any(
                other in h.content_preview for t, (other, _) in COMPANIES.items() if t != ticker
            )
            assert h.accession is not None
            assert h.source_url is not None
            assert "sec.gov" in h.source_url
            assert h.researcher_session == SESSION_A
            assert h.verified


async def test_one_filing_seen_through_two_urls_is_one_record(rig: Rig) -> None:
    """The accession identifies the filing, whatever address the figure was fetched from."""
    ltm = service(rig)
    accession = "0000111111-25-000001"
    first = numeric_evidence("E1", "ALFA", "1200", accession=accession, url="https://x.test/a")
    again = numeric_evidence("E2", "ALFA", "1201", accession=accession, url="https://y.test/b")
    await ltm.write_incremental([first])
    await ltm.write_incremental([again])
    live = await rig.structured.query(
        MemoryFilter(ticker="ALFA", include_superseded=True), limit=10
    )
    assert len(live) == 1
    assert "1201" in live[0].content


async def test_substituted_evidence_cites_the_original_reading(rig: Rig) -> None:
    await seed_risk(rig, "ALFA")
    (record,) = await rig.store.list_records(MemoryFilter())
    rig.clock.advance(hours=5)
    sub = await service(rig).recall_before_call("sec_filing_search", SEC_ARGS)
    assert sub is not None
    (ev,) = sub.evidence
    assert ev.source.tool == "vector_db_search"
    assert ev.source.retrieved_at == record.created_at
    assert ev.source.raw_hash == record.content_hash
    assert ev.source.as_of == record.date.date()
    assert ev.filing_date == record.date
    assert ev.text == record.content
    assert ev.extraction_confidence < record.confidence
    assert sub.oldest_age_seconds == pytest.approx(5 * 3600)
    assert sub.ttl_seconds == 2_592_000


def test_a_text_record_keeps_its_scope_in_the_chunk_type() -> None:
    from ara.models.memory import MemoryRecord
    from ara.models.recall import scope_of
    from memory.evidence_records import text_chunk_type

    record = MemoryRecord.model_construct(chunk_type=text_chunk_type("executive_officer"))
    assert scope_of(record) == "executive_officer"
    assert scope_of(MemoryRecord.model_construct(chunk_type=text_chunk_type(None))) is None
    assert scope_of(MemoryRecord.model_construct(chunk_type="numeric_fact")) is None
