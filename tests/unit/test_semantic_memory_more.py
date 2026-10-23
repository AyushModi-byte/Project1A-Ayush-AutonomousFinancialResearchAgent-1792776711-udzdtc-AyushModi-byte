"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ara.models.enums import DocType
from ara.models.recall import MemoryFilter
from memory.chunking import ChunkSpec
from tests.unit.memory_support import (
    CLOUD,
    CURRENCY,
    CYBER,
    NOW,
    Rig,
    make_rig,
    meta,
    period,
)
from tests.unit.test_semantic_memory_support import (
    KEY,
    Broken,
    Reversing,
    enable_reranker,
    passage,
    rig,  # noqa: F401
    seed,
)


async def test_replay_keeps_what_still_fails_and_drops_what_never_can_succeed(rig: Rig) -> None:
    rig.queue.append({"content": CYBER, "metadata": meta().model_dump(mode="json")})
    rig.queue.append({"content": CURRENCY, "metadata": {"not": "valid"}})
    rig.embedder.fail = True
    assert await rig.memory.replay_queue() == 0
    assert len(rig.queue) == 1  # the valid one is kept for later; the malformed one is dropped


async def test_without_a_queue_a_failed_write_raises(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.memory._queue = None
    rig.embedder.fail = True
    with pytest.raises(Exception, match="simulated embedding failure"):
        await rig.memory.store(CYBER, meta())


async def test_ranking_over_a_fixed_corpus_puts_the_relevant_passage_first(rig: Rig) -> None:
    ids = await seed(rig)
    result = await rig.memory.search(
        "cybersecurity attempts to access networks and customer data", top_k=3
    )
    assert result.hits[0].record.id == ids["cyber"]
    assert result.hits[0].similarity is not None
    assert result.hits[0].similarity > 0.3
    sims = [h.similarity for h in result.hits if h.similarity is not None]
    assert sims == sorted(sims, reverse=True)  # same tier and age, so similarity decides
    unrelated = await rig.memory.search("zebra quartz marimba", top_k=3)
    assert unrelated.hits == ()  # nothing clears the similarity floor, so nothing is "relevant"
    scores = [h.rerank_score for h in result.hits]
    assert scores == sorted(scores, reverse=True)


async def test_the_score_is_half_similarity_quarter_tier_quarter_recency(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta())
    (hit,) = (await rig.memory.search(CYBER, top_k=1)).hits
    p = hit.parts
    assert p is not None
    assert p.weights == (0.5, 0.25, 0.25)
    assert p.tier == 1.0  # tier-1 filing, weight from config/source_tiers.yaml
    age_years = hit.age_days / 365.0
    assert p.recency == pytest.approx(0.5**age_years)  # filing half-life: one year
    assert hit.rerank_score == pytest.approx(0.5 * p.similarity + 0.25 * p.tier + 0.25 * p.recency)


async def test_a_better_tier_outranks_a_fresher_source_at_similar_similarity(rig: Rig) -> None:
    filing = await rig.memory.store(passage(), meta(chunk_type="a"))
    news = await rig.memory.store(
        passage(0, 1, 2, 3, 4, 5, 6, 7),
        meta(source_type=DocType.NEWS_ARTICLE, accession=None, source_url="https://n", date=NOW),
    )
    ranked = await rig.memory.search(passage(), top_k=5)
    assert [h.record.id for h in ranked.hits] == [filing.record_id, news.record_id]
    assert ranked.hits[1].parts is not None
    assert ranked.hits[1].parts.recency > 0.99
    assert ranked.hits[1].parts.tier == 0.5  # news is tier 4 (ERROR_LOG E2 corrected order)


async def test_filters_narrow_correctly(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(chunk_type="risk_factor", period=period("FY2025")))
    await rig.memory.store(
        CYBER + " The company is Apple.",
        meta(ticker="AAPL", chunk_type="risk_factor", date=datetime(2024, 11, 1, tzinfo=UTC)),
    )
    await rig.memory.store(
        "Apple reported cybersecurity threats unauthorized access networks cloud customer data",
        meta(
            ticker="AAPL",
            source_type=DocType.NEWS_ARTICLE,
            accession=None,
            source_url="https://n",
            date=datetime(2026, 10, 1, tzinfo=UTC),
            verified=False,
            confidence=0.5,
        ),
    )

    async def ids(**f: Any) -> set[str | None]:
        res = await rig.memory.search(
            "cybersecurity threats unauthorized access networks cloud customer data",
            top_k=10,
            memory_filter=MemoryFilter(**f),
        )
        assert res.strategy == "vector"  # the filter itself narrowed; nothing was relaxed
        return {
            h.record.ticker + "/" + h.record.source_type.value for h in res.hits if h.record.ticker
        }

    assert await ids(ticker="msft") == {"MSFT/10-K"}  # case-insensitive ticker
    assert await ids(ticker="AAPL", source_type=DocType.NEWS_ARTICLE) == {"AAPL/news_article"}
    assert await ids(date_from=date(2026, 1, 1)) == {"AAPL/news_article"}
    assert await ids(date_to=date(2025, 1, 1)) == {"AAPL/10-K"}
    assert await ids(verified_only=True) == {"MSFT/10-K", "AAPL/10-K"}
    assert await ids(fiscal_label="FY2025") == {"MSFT/10-K"}


async def test_a_strict_filter_that_matches_nothing_is_relaxed_and_says_so(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(period=period("FY2025")))
    res = await rig.memory.search(
        "cybersecurity customer data",
        top_k=3,
        memory_filter=MemoryFilter(ticker="MSFT", fiscal_label="FY2019", chunk_type="qa_pair"),
    )
    assert res.strategy == "relaxed_filters"
    assert res.relaxed == ("fiscal_label", "chunk_type")
    assert any("dropped fiscal_label, chunk_type" in d for d in res.disclosures)
    assert len(res.hits) == 1


async def test_the_ticker_is_never_relaxed_so_one_company_never_answers_for_another(
    rig: Rig,
) -> None:
    await rig.memory.store(CYBER, meta(ticker="MSFT"))
    res = await rig.memory.search(
        "cybersecurity customer data", top_k=3, memory_filter=MemoryFilter(ticker="AAPL")
    )
    assert res.hits == ()
    assert res.strategy == "empty"
    assert any("no stored record answers this" in d for d in res.disclosures)


async def test_verified_only_is_never_relaxed(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(verified=False, confidence=0.4))
    res = await rig.memory.search(
        "cybersecurity customer data", top_k=3, memory_filter=MemoryFilter(verified_only=True)
    )
    assert res.hits == ()


async def test_keyword_fallback_serves_when_nothing_is_similar_enough(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, min_similarity=0.99)
    await rig.memory.store(CYBER, meta())
    await rig.memory.store(CURRENCY, meta())
    res = await rig.memory.search("foreign currency exchange", top_k=2)
    assert res.strategy == "keyword"
    assert res.hits[0].match == "keyword"
    assert res.hits[0].similarity is None
    assert "foreign currency" in res.hits[0].record.content
    assert any("keyword (BM25)" in d for d in res.disclosures)
    nothing = await rig.memory.search("zebra quartz", top_k=2)
    assert nothing.strategy == "empty"


async def test_an_empty_store_says_so(rig: Rig) -> None:
    res = await rig.memory.search("anything at all", top_k=3)
    assert (res.strategy, res.hits, res.store_size) == ("empty", (), 0)
    assert res.disclosures == ("semantic memory is empty",)


async def test_staleness_is_annotated_and_confidence_decays_with_age(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(ttl_days=30, date=NOW - timedelta(days=10), confidence=0.8))
    fresh = (await rig.memory.search(CYBER, top_k=1)).hits[0]
    assert not fresh.stale
    assert fresh.staleness_note is None
    rig.clock.advance(days=60)
    res = await rig.memory.search(CYBER, top_k=1)
    old = res.hits[0]
    assert old.stale
    assert old.staleness_note is not None
    assert "past its 10-K lifetime by 30 days" in old.staleness_note
    assert old.effective_confidence < fresh.effective_confidence < 0.8 + 1e-9
    assert any("past their lifetime" in d for d in res.disclosures)


async def test_expired_news_is_withheld_but_an_expired_filing_is_returned_stale(rig: Rig) -> None:
    await rig.memory.store(
        "Microsoft shares rose after the cloud revenue announcement this week",
        meta(source_type=DocType.NEWS_ARTICLE, accession=None, source_url="https://n", date=NOW),
    )
    await rig.memory.store(CLOUD, meta(ttl_days=5))
    rig.clock.advance(days=8)
    res = await rig.memory.search("Microsoft cloud revenue", top_k=5)
    assert res.excluded_hard_stale == 1
    assert [h.record.source_type for h in res.hits] == [DocType.FILING_10K]
    assert res.hits[0].stale
    assert any("withheld (hard-stale)" in d for d in res.disclosures)


async def test_unverified_hits_are_disclosed(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(verified=False, confidence=0.5))
    res = await rig.memory.search(CYBER, top_k=1)
    assert any("1 of 1 recalled records are unverified" in d for d in res.disclosures)


async def test_the_embedding_is_returned_only_on_request(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta())
    assert (await rig.memory.search(CYBER, top_k=1)).hits[0].embedding is None
    asked = (await rig.memory.search(CYBER, top_k=1, include_embedding=True)).hits[0]
    assert asked.embedding is not None
    assert len(asked.embedding) == rig.store.dimension


async def test_a_cross_encoder_rescores_the_candidates_when_configured(tmp_path: Path) -> None:
    rig = make_rig(tmp_path, min_similarity=0.0)
    for text in (CYBER, CURRENCY, CLOUD):
        await rig.memory.store(text, meta())
    query = "cybersecurity currency cloud revenue data"
    baseline = await rig.memory.search(query, top_k=3)
    assert baseline.reranker is None
    enable_reranker(rig, Reversing())
    res = await rig.memory.search(query, top_k=3)
    assert res.reranker == "test/cross-encoder"
    assert res.hits[0].record.id == baseline.hits[-1].record.id  # the cross-encoder reordered
    assert all(h.parts is not None and h.parts.similarity != h.similarity for h in res.hits[:2])


async def test_a_cross_encoder_that_cannot_load_degrades_to_weighted_cosine(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    enable_reranker(rig, Broken())
    await rig.memory.store(CYBER, meta())
    res = await rig.memory.search("cybersecurity customer data", top_k=1)
    assert res.reranker is None
    assert len(res.hits) == 1
    assert any("cross-encoder unavailable" in d for d in res.disclosures)


# ------------------------------ verify / ingest
async def test_mark_verified_upgrades_records_after_the_verification_pass(rig: Rig) -> None:
    out = await rig.memory.store(CYBER, meta(verified=False, confidence=0.5))
    assert await rig.memory.mark_verified([out.record_id, "mem_missing"], confidence=0.85) == 1
    assert await rig.memory.mark_verified([out.record_id]) == 0  # already verified
    (hit,) = (await rig.memory.search(CYBER, top_k=1)).hits
    assert hit.record.verified
    assert hit.record.confidence == 0.85


async def test_ingest_embeds_a_document_in_one_batch_and_is_idempotent(rig: Rig) -> None:
    chunks = [
        ChunkSpec(CYBER, "risk_factor", f"{KEY}-a"),
        ChunkSpec(CURRENCY, "risk_factor", f"{KEY}-b"),
        ChunkSpec(CLOUD, "sec_section", f"{KEY}-c"),
    ]
    outcomes = await rig.memory.ingest(chunks, meta())
    assert [o.status for o in outcomes] == ["created"] * 3
    batch_calls = rig.embedder.calls
    assert batch_calls == 1  # one batched embed for three chunks (reads before it are hash lookups)
    again = await rig.memory.ingest(chunks, meta())
    assert [o.status for o in again] == ["skipped"] * 3
    filtered = await rig.memory.search(
        "risk", top_k=10, memory_filter=MemoryFilter(chunk_type="risk_factor")
    )
    assert {h.record.chunk_type for h in filtered.hits} <= {"risk_factor"}


async def test_a_near_duplicate_of_a_different_chunk_type_is_a_new_record(rig: Rig) -> None:
    await rig.memory.store(passage(), meta(chunk_type="risk_factor"))
    other = await rig.memory.store(passage(5), meta(chunk_type="sec_section"))
    assert other.status == "created"
    assert await rig.store.count() == 2
