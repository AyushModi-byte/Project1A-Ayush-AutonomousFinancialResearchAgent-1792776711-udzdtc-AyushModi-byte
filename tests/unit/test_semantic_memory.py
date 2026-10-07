"""Semantic memory: the write policy, supersede, queue, and the recall pipeline (P15).

Each test uses a temp-dir Chroma collection and a deterministic hash embedder, so similarity is
predictable (shared words -> high cosine) and nothing touches the network.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from ara.errors import MemoryStoreError, SchemaValidationError
from ara.models.enums import DocType
from ara.models.recall import MemoryFilter
from memory.chunking import ChunkSpec
from memory.rerank import RerankError
from tests.unit.memory_support import (
    ACCESSION,
    CLOUD,
    CURRENCY,
    CYBER,
    NOW,
    Rig,
    make_rig,
    meta,
    period,
)

WORDS = [
    "alpha",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "kilo",
    "lima",
    "mike",
    "november",
    "oscar",
    "papa",
    "quebec",
    "romeo",
    "sierra",
    "tango",
    "uniform",
    "victor",
    "whiskey",
    "xray",
    "yankee",
    "zulu",
    "amber",
    "birch",
    "cedar",
    "dune",
    "elm",
    "fir",
    "grove",
    "hazel",
    "iris",
    "juniper",
    "kelp",
    "larch",
    "maple",
    "nettle",
    "olive",
    "pine",
    "quince",
    "rowan",
    "sage",
]


def passage(*swap: int, extra: str = "") -> str:
    """A 40-word passage; ``swap`` replaces those word positions, so similarity is controllable."""
    words = list(WORDS)
    for i in swap:
        words[i] = f"changed{i}"
    return " ".join(words) + extra


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return make_rig(tmp_path)


# ------------------------------ creating
async def test_a_stored_finding_round_trips_with_every_field(rig: Rig) -> None:
    outcome = await rig.memory.store(CYBER, meta(chunk_type="risk_factor", period=period()))
    assert outcome.status == "created"
    assert outcome.record_id.startswith("mem_")
    result = await rig.memory.search("cybersecurity breach of customer data", top_k=3)
    (hit,) = result.hits
    r = hit.record
    assert r.id == outcome.record_id
    assert r.content == CYBER
    assert (r.ticker, r.source_type, r.confidence, r.verified) == (
        "MSFT",
        DocType.FILING_10K,
        0.9,
        True,
    )
    assert r.researcher_session == "ses_test0001"
    assert r.date == datetime(2025, 7, 30, tzinfo=UTC)
    assert r.tier == 1  # derived from the source type
    assert r.created_at == NOW
    assert r.ttl_expires_at == NOW + timedelta(days=365)
    assert r.period is not None
    assert r.period.fiscal_label == "FY2025"
    assert r.accession == ACCESSION
    assert r.content_hash
    assert result.strategy == "vector"
    assert result.embedder == "test/hash-embedder"
    assert result.dimension == 256


async def test_a_writer_stated_tier_and_ttl_win_over_the_defaults(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(tier=2, ttl_days=10))
    ((record, _),) = [(h.record, h) for h in (await rig.memory.search(CYBER, top_k=1)).hits]
    assert record.tier == 2
    assert record.ttl_expires_at == NOW + timedelta(days=10)


# ------------------------------ dedupe
async def test_identical_content_is_not_stored_twice(rig: Rig) -> None:
    first = await rig.memory.store(CYBER, meta())
    again = await rig.memory.store(CYBER, meta())
    spaced = await rig.memory.store("  ".join(CYBER.split()), meta())  # same words, other wrapping
    assert first.status == "created"
    assert again.status == spaced.status == "skipped"
    assert again.record_id == spaced.record_id == first.record_id
    assert await rig.store.count() == 1


async def test_a_duplicate_can_only_raise_verification_never_lower_it(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta(verified=False, confidence=0.5))
    upgrade = await rig.memory.store(CYBER, meta(verified=True, confidence=0.8))
    assert upgrade.status == "updated"
    assert "upgraded to verified" in upgrade.reason
    (hit,) = (await rig.memory.search(CYBER, top_k=1)).hits
    assert hit.record.verified is True
    assert hit.record.confidence == 0.8
    downgrade = await rig.memory.store(CYBER, meta(verified=False, confidence=0.4))
    assert downgrade.status == "skipped"
    (hit,) = (await rig.memory.search(CYBER, top_k=1)).hits
    assert hit.record.verified is True


async def test_a_near_duplicate_updates_the_existing_record_instead_of_adding_one(rig: Rig) -> None:
    first = await rig.memory.store(passage(), meta())
    second = await rig.memory.store(passage(5), meta(date=datetime(2025, 8, 5, tzinfo=UTC)))
    assert second.status == "updated"
    assert second.record_id == first.record_id
    assert second.near_duplicate_of == first.record_id
    assert second.similarity is not None
    assert second.similarity >= 0.95
    assert await rig.store.count() == 1
    (hit,) = (await rig.memory.search(passage(5), top_k=1)).hits
    assert "changed5" in hit.record.content  # the newer text replaced the older
    assert hit.record.created_at == NOW


async def test_an_older_near_duplicate_does_not_overwrite_a_newer_record(rig: Rig) -> None:
    await rig.memory.store(passage(), meta(date=datetime(2025, 8, 5, tzinfo=UTC)))
    older = await rig.memory.store(passage(5), meta(date=datetime(2025, 7, 1, tzinfo=UTC)))
    assert older.status == "skipped"
    assert "newer near-duplicate" in older.reason
    assert await rig.store.count() == 1


async def test_a_less_similar_passage_is_a_new_record(rig: Rig) -> None:
    await rig.memory.store(passage(), meta())
    other = await rig.memory.store(passage(*range(0, 40, 4)), meta())  # ten of forty words changed
    assert other.status == "created"
    assert await rig.store.count() == 2


async def test_near_duplicates_never_merge_across_tickers_or_source_types(rig: Rig) -> None:
    await rig.memory.store(passage(), meta())
    other_company = await rig.memory.store(passage(5), meta(ticker="AAPL"))
    other_source = await rig.memory.store(
        passage(7), meta(source_type=DocType.NEWS_ARTICLE, accession=None, source_url="https://n")
    )
    assert other_company.status == other_source.status == "created"
    assert await rig.store.count() == 3


# ------------------------------ supersede
KEY = "MSFT|10-K|item_1a|cybersecurity"


async def test_a_restatement_supersedes_the_older_record_but_keeps_it(rig: Rig) -> None:
    old = await rig.memory.store(passage(), meta(chunk_key=KEY, accession="0000000001-24-000001"))
    new = await rig.memory.store(
        passage(3), meta(chunk_key=KEY, accession="0000000002-25-000002")
    )  # near-identical text, different filing: still a restatement, not an in-place update
    assert new.status == "created"
    assert new.superseded_ids == (old.record_id,)
    assert await rig.store.count() == 2
    current = await rig.memory.search(passage(), top_k=5)
    assert [h.record.id for h in current.hits] == [new.record_id]
    assert current.hits[0].record.supersedes_id == old.record_id
    everything = await rig.memory.search(
        passage(), top_k=5, memory_filter=MemoryFilter(include_superseded=True)
    )
    flagged = {h.record.id: h.record.superseded_by_id for h in everything.hits}
    assert flagged == {old.record_id: new.record_id, new.record_id: None}


async def test_the_same_passage_from_the_same_filing_updates_in_place(rig: Rig) -> None:
    first = await rig.memory.store(passage(), meta(chunk_key=KEY))
    again = await rig.memory.store(passage(*range(0, 40, 2)), meta(chunk_key=KEY))
    assert again.status == "updated"
    assert again.record_id == first.record_id
    assert await rig.store.count() == 1


async def test_an_explicit_supersedes_id_is_honoured_and_must_exist(rig: Rig) -> None:
    old = await rig.memory.store(CYBER, meta())
    new = await rig.memory.store(CURRENCY, meta(supersedes_id=old.record_id))
    assert new.superseded_ids == (old.record_id,)
    with pytest.raises(SchemaValidationError, match="names no stored record"):
        await rig.memory.store(CLOUD, meta(supersedes_id="mem_doesnotexist"))


async def test_resubmitting_text_that_was_superseded_is_skipped_not_resurrected(rig: Rig) -> None:
    old = await rig.memory.store(CYBER, meta(chunk_key=KEY, accession="0000000001-24-000001"))
    await rig.memory.store(CURRENCY, meta(chunk_key=KEY, accession="0000000002-25-000002"))
    again = await rig.memory.store(CYBER, meta(chunk_key=KEY, accession="0000000001-24-000001"))
    assert again.status == "skipped"
    assert again.record_id == old.record_id
    assert "superseded" in again.reason


# ------------------------------ statements
STATEMENT = json.dumps(
    {"ticker": "MSFT", "fiscal_label": "FY2025", "metrics": {"Revenue": {"value": "281724000000"}}}
)


async def test_statements_are_stored_as_json_and_retrieved_by_metadata_not_embedded(
    rig: Rig,
) -> None:
    out = await rig.memory.store(
        STATEMENT,
        meta(
            source_type=DocType.FINANCIAL_STATEMENT,
            chunk_key="MSFT|income-statement|FY2025|sec_xbrl",
            period=period(),
            source_url="https://data.sec.gov/api/xbrl/companyfacts/CIK0000789019.json",
            accession=None,
        ),
    )
    assert out.status == "created"
    assert await rig.store.count() == 0  # nothing was embedded
    assert await rig.structured.count() == 1
    result = await rig.memory.search(
        "Microsoft revenue",
        top_k=3,
        memory_filter=MemoryFilter(ticker="msft", source_type=DocType.FINANCIAL_STATEMENT),
    )
    assert result.strategy == "metadata"
    (hit,) = result.hits
    assert hit.match == "metadata"
    assert hit.similarity is None
    assert json.loads(hit.record.content)["metrics"]["Revenue"]["value"] == "281724000000"
    # without the statement filter, similarity search never returns a statement
    plain = await rig.memory.search("Microsoft revenue", top_k=3)
    assert plain.strategy == "empty"


async def test_statements_dedupe_and_restate_by_key(rig: Rig) -> None:
    kw = {
        "source_type": DocType.FINANCIAL_STATEMENT,
        "chunk_key": "MSFT|income-statement|FY2025|sec_xbrl",
        "source_url": "https://data.sec.gov/x",
        "accession": "0000000001-25-000001",
    }
    first = await rig.memory.store(STATEMENT, meta(**kw))
    assert (await rig.memory.store(STATEMENT, meta(**kw))).status == "skipped"
    restated_text = STATEMENT.replace("281724000000", "281000000000")
    restated = await rig.memory.store(
        restated_text, meta(**{**kw, "accession": "0000000002-25-000002"})
    )
    assert restated.status == "created"
    assert restated.superseded_ids == (first.record_id,)
    live = await rig.memory.search(
        "x", top_k=5, memory_filter=MemoryFilter(source_type=DocType.FINANCIAL_STATEMENT)
    )
    assert [h.record.id for h in live.hits] == [restated.record_id]


async def test_a_statement_must_be_json(rig: Rig) -> None:
    with pytest.raises(SchemaValidationError, match="must be a JSON object"):
        await rig.memory.store(
            "Revenue was 281.7 billion", meta(source_type=DocType.FINANCIAL_STATEMENT)
        )


# ------------------------------ validation
async def test_schema_violations_are_loud(rig: Rig) -> None:
    with pytest.raises(SchemaValidationError, match="no url or accession"):
        await rig.memory.store(CYBER, meta(accession=None, source_url=None))
    with pytest.raises(SchemaValidationError, match="must not be empty"):
        await rig.memory.store("   ", meta())


async def test_a_write_with_no_known_session_is_rejected(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    rig.memory._session = None
    with pytest.raises(SchemaValidationError, match="researcher_session is required"):
        await rig.memory.store(CYBER, meta())
    assert (
        await rig.memory.store(CYBER, meta(researcher_session="ses_given01"))
    ).status == "created"


# ------------------------------ queue
async def test_a_failing_store_queues_the_write_and_a_replay_lands_it(rig: Rig) -> None:
    real = rig.store.upsert
    calls = 0

    async def broken(*args: object, **kwargs: object) -> None:
        nonlocal calls
        calls += 1
        raise MemoryStoreError("simulated: database is locked")

    rig.store.upsert = broken  # type: ignore[method-assign]
    queued = await rig.memory.store(CYBER, meta())
    assert queued.status == "queued"
    assert calls == 2  # one try and one retry before the queue
    assert len(rig.queue) == 1
    assert await rig.store.count() == 0

    rig.store.upsert = real  # type: ignore[method-assign]
    assert await rig.memory.replay_queue() == 1
    assert len(rig.queue) == 0
    (hit,) = (await rig.memory.search(CYBER, top_k=1)).hits
    assert hit.record.id == queued.record_id  # the id promised when queueing is the id it got


async def test_the_next_write_replays_the_queue_first(rig: Rig) -> None:
    rig.embedder.fail = True
    assert (await rig.memory.store(CYBER, meta())).status == "queued"
    rig.embedder.fail = False
    assert (await rig.memory.store(CURRENCY, meta())).status == "created"
    assert len(rig.queue) == 0
    assert await rig.store.count() == 2


async def test_replaying_a_write_that_already_landed_creates_no_duplicate(rig: Rig) -> None:
    await rig.memory.store(CYBER, meta())
    rig.queue.append(
        {"content": CYBER, "metadata": meta().model_dump(mode="json"), "queued_at": "x"}
    )
    assert await rig.memory.replay_queue() == 1
    assert await rig.store.count() == 1
    assert len(rig.queue) == 0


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


# ------------------------------ recall
async def seed(rig: Rig) -> dict[str, str]:
    ids = {}
    for name, text, kw in (
        ("cyber", CYBER, {"chunk_type": "risk_factor"}),
        ("currency", CURRENCY, {"chunk_type": "risk_factor"}),
        ("cloud", CLOUD, {"chunk_type": "sec_section", "period": period("FY2025")}),
    ):
        ids[name] = (await rig.memory.store(text, meta(**kw))).record_id
    return ids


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


# ------------------------------ reranker
class Reversing:
    """A cross-encoder double that scores passages in the reverse of the cosine order given."""

    name = "test/cross-encoder"

    async def score(self, query: str, passages: list[str]) -> list[float]:
        return [(i + 1) / (len(passages) + 1) for i in range(len(passages))]


class Broken:
    name = "test/broken"

    async def score(self, query: str, passages: list[str]) -> list[float]:
        raise RerankError("model could not be loaded")


def enable_reranker(rig: Rig, reranker: object) -> None:
    cfg = rig.policy.retrieval.reranker.model_copy(update={"enabled": True})
    policy = rig.policy.model_copy(
        update={"retrieval": rig.policy.retrieval.model_copy(update={"reranker": cfg})}
    )
    rig.memory._recaller._policy = policy
    rig.memory._recaller._reranker = reranker  # type: ignore[assignment]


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
