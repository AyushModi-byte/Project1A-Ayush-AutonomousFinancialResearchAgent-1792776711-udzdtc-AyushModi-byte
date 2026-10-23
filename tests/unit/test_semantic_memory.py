"""Semantic memory: the write policy, supersede, queue, and the recall pipeline (P15).

Each test uses a temp-dir Chroma collection and a deterministic hash embedder, so similarity is
predictable (shared words -> high cosine) and nothing touches the network.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ara.errors import MemoryStoreError, SchemaValidationError
from ara.models.enums import DocType
from ara.models.recall import MemoryFilter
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
from tests.unit.test_semantic_memory_support import (
    KEY,
    STATEMENT,
    passage,
    rig,  # noqa: F401
)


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
