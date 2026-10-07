"""Policy, records, the Chroma store, BM25, re-rank helpers, the queue and migration (P15)."""

from __future__ import annotations

import gc
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import chromadb
import pytest
import yaml
from chromadb.config import Settings
from hypothesis import given, settings
from hypothesis import strategies as st

from ara.config import project_root
from ara.errors import ConfigError, EmbedderMismatchError, MemoryStoreError
from ara.models.enums import DocType
from ara.models.memory import MemoryRecord
from ara.models.recall import MemoryFilter, StoreMetadata
from memory.bm25 import Bm25Index, tokenize
from memory.migrate import migrate_collection
from memory.policy import load_memory_policy
from memory.records import chroma_where, hydrate, matches, to_metadata
from memory.rerank import CrossEncoderReranker, RerankError, combine, confidence_decay, recency
from memory.structured_store import StructuredStore
from memory.vector_store import ChromaVectorStore
from memory.write_policy import build_record, is_restatement, merge_exact_duplicate
from memory.write_queue import WriteQueue
from tests.unit.memory_support import (
    CLOUD,
    CURRENCY,
    CYBER,
    NOW,
    SESSION,
    HashEmbedder,
    make_rig,
    meta,
    period,
)

POLICY = load_memory_policy()


def record(**kw: Any) -> MemoryRecord:
    m = meta(**{k: v for k, v in kw.items() if k in StoreMetadata.model_fields})
    rest = {k: v for k, v in kw.items() if k not in StoreMetadata.model_fields}
    content = rest.pop("content", CYBER)
    return build_record(content, m, policy=POLICY, now=NOW, default_session=SESSION, **rest)


# ----------------------------------------------------------------------------------- policy
def test_the_shipped_policy_carries_the_specified_numbers() -> None:
    assert POLICY.retrieval.weights.model_dump() == {
        "similarity": 0.5,
        "tier": 0.25,
        "recency": 0.25,
    }
    assert POLICY.write.near_duplicate_cosine == 0.95
    assert POLICY.ttl_days["news_article"] == 7
    assert POLICY.ttl_days["earnings_transcript"] == 90
    assert POLICY.ttl_days["10-K"] == 365
    assert POLICY.tier_weights == {1: 1.0, 2: 0.85, 3: 0.7, 4: 0.5, 5: 0.2}  # source_tiers.yaml


def test_policy_helpers() -> None:
    assert POLICY.ttl_for("news_article") == timedelta(days=7)
    assert POLICY.ttl_for("news_article", 3) == timedelta(days=3)
    assert POLICY.ttl_for("unlisted") is None
    assert POLICY.half_life_days("news_article") == 14
    assert POLICY.half_life_days("10-K") == POLICY.recency_half_life_days["default"]
    assert POLICY.tier_for("news_article", None) == 4
    assert POLICY.tier_for("news_article", 2) == 2
    assert POLICY.tier_weight(9) == 0.0


def policy_dir(tmp_path: Path, mutate: Any) -> Path:
    for name in ("memory.yaml", "source_tiers.yaml"):
        shutil.copy(project_root() / "config" / name, tmp_path / name)
    raw = yaml.safe_load((tmp_path / "memory.yaml").read_text(encoding="utf-8"))
    mutate(raw)
    (tmp_path / "memory.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r["retrieval"]["weights"].update(similarity=0.9), "sum to 1"),
        (lambda r: r["retrieval"].update(relax_order=["ticker", "date_from"]), "may not contain"),
        (lambda r: r["recency_half_life_days"].pop("default"), "needs a 'default'"),
        (lambda r: r["default_tier"].update({"10-K": 9}), "1-5"),
        (lambda r: r["chunking"].update(overlap_chars=900), "less than half"),
    ],
)
def test_an_invalid_policy_is_a_config_error_at_load_time(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_memory_policy(policy_dir(tmp_path, mutate))


def test_a_missing_policy_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_memory_policy(tmp_path)


# ----------------------------------------------------------------------------------- write policy
def test_build_record_derives_what_the_writer_does_not_state() -> None:
    r = record(source_type=DocType.NEWS_ARTICLE, accession=None, source_url="https://n")
    assert r.tier == 4
    assert r.ttl_expires_at == NOW + timedelta(days=7)
    assert r.created_at == NOW
    assert r.id.startswith("mem_")
    assert len(r.content_hash) == 32


def test_restatement_needs_the_same_key_from_a_different_filing() -> None:
    a = record(chunk_key="K", accession="0000000001-24-000001")
    assert is_restatement(a, record(chunk_key="K", accession="0000000002-25-000002"))
    assert not is_restatement(a, record(chunk_key="K", accession="0000000001-24-000001"))
    assert not is_restatement(a, record(chunk_key="OTHER", accession="0000000002-25-000002"))
    assert not is_restatement(record(), record())  # no key at all
    web = record(
        source_type=DocType.WEB_PAGE, accession=None, source_url="https://a", chunk_key="K"
    )
    assert is_restatement(
        web,
        record(source_type=DocType.WEB_PAGE, accession=None, source_url="https://b", chunk_key="K"),
    )


def test_merging_an_exact_duplicate_is_monotone() -> None:
    old = record(verified=False, confidence=0.5, tier=3)
    newer = build_record(
        CYBER,
        meta(verified=True, confidence=0.7, tier=1, ttl_days=900),
        policy=POLICY,
        now=NOW + timedelta(days=1),
        default_session=SESSION,
    )
    merged, changes = merge_exact_duplicate(old, newer)
    assert merged.verified
    assert merged.confidence == 0.7
    assert merged.tier == 1
    assert set(changes) == {"upgraded to verified", "lifetime extended", "source tier improved"}
    again, none = merge_exact_duplicate(merged, old)
    assert none == ()
    assert again is merged


# ----------------------------------------------------------------------------------- records
def test_a_record_round_trips_through_flat_metadata_with_every_field() -> None:
    r = record(
        chunk_type="risk_factor",
        chunk_key="K",
        period=period("FY2025"),
        entity_ids=("0000789019",),
        as_of=datetime(2025, 6, 30, tzinfo=UTC),
        corpus="seed",
    ).model_copy(update={"supersedes_id": "mem_old", "superseded_by_id": "mem_new"})
    flat = to_metadata(r)
    assert all(isinstance(v, str | int | float | bool) for v in flat.values())  # Chroma-storable
    assert hydrate(r.content, flat) == r
    assert flat["superseded"] is True
    assert flat["fiscal_label"] == "FY2025"


def test_hydrating_a_foreign_row_is_a_store_error() -> None:
    with pytest.raises(MemoryStoreError, match="no record_json"):
        hydrate("x", {"ticker": "A"})
    with pytest.raises(MemoryStoreError, match="not valid"):
        hydrate("x", {"record_json": '{"id": 3}'})


FILTERS = [
    MemoryFilter(),
    MemoryFilter(ticker="MSFT"),
    MemoryFilter(ticker="aapl", source_type=DocType.FILING_10K),
    MemoryFilter(source_type=DocType.NEWS_ARTICLE),
    MemoryFilter(date_from=date(2025, 7, 30)),
    MemoryFilter(date_to=date(2025, 7, 30)),
    MemoryFilter(date_from=date(2025, 7, 1), date_to=date(2025, 8, 1)),
    MemoryFilter(fiscal_label="FY2025"),
    MemoryFilter(chunk_type="risk_factor"),
    MemoryFilter(verified_only=True),
    MemoryFilter(include_superseded=True),
    MemoryFilter(
        ticker="MSFT", verified_only=True, fiscal_label="FY2025", chunk_type="risk_factor"
    ),
]


async def test_the_chroma_filter_and_the_python_predicate_agree_on_every_filter(
    tmp_path: Path,
) -> None:
    """The keyword fallback and the structured store use ``matches``; the vector route uses
    ``chroma_where``. If they ever disagree, a fallback would answer a different question."""
    rig = make_rig(tmp_path)
    corpus = [
        record(content="a one", chunk_type="risk_factor", period=period("FY2025")),
        record(content="a two", ticker="AAPL", verified=False),
        record(content="a three", date=datetime(2025, 8, 1, 23, 59, tzinfo=UTC)),
        record(
            content="a four",
            source_type=DocType.NEWS_ARTICLE,
            accession=None,
            source_url="https://n",
        ),
        record(content="a five", date=datetime(2025, 7, 29, 23, 59, 59, tzinfo=UTC), ticker="AAPL"),
        record(content="a six").model_copy(update={"superseded_by_id": "mem_x"}),
    ]
    for r in corpus:
        await rig.store.upsert(r, await rig.embedder.embed_query(r.content))
    for f in FILTERS:
        in_chroma = {r.id for r in await rig.store.list_records(f)}
        in_python = {r.id for r in corpus if matches(r, f)}
        assert in_chroma == in_python, f
    assert chroma_where(None) == {"superseded": {"$eq": False}}
    assert chroma_where(MemoryFilter(include_superseded=True)) is None


# ----------------------------------------------------------------------------------- Chroma store
async def test_the_collection_records_the_embedder_and_dimension_it_was_built_with(
    tmp_path: Path,
) -> None:
    emb = HashEmbedder(dim=64, name="vendor/model-a")
    ChromaVectorStore.open(
        tmp_path / "c", collection="findings", embedder_name=emb.model_name, dimension=emb.dimension
    )
    client = chromadb.PersistentClient(
        path=str(tmp_path / "c"), settings=Settings(anonymized_telemetry=False)
    )
    meta_ = client.get_collection("findings").metadata
    assert meta_["embedder"] == "vendor/model-a"
    assert meta_["dimension"] == 64  # read from the embedder, not written in code
    assert meta_["hnsw:space"] == "cosine"
    again = ChromaVectorStore.open(
        tmp_path / "c", collection="findings", embedder_name="vendor/model-a", dimension=64
    )
    assert (again.embedder_name, again.dimension) == ("vendor/model-a", 64)


@pytest.mark.parametrize(
    ("name", "dim"),
    [("vendor/model-b", 64), ("vendor/model-a", 32)],
    ids=["other-model", "other-dimension"],
)
async def test_opening_with_another_embedder_or_dimension_is_a_hard_error_with_the_fix(
    tmp_path: Path, name: str, dim: int
) -> None:
    ChromaVectorStore.open(
        tmp_path / "c", collection="findings", embedder_name="vendor/model-a", dimension=64
    )
    with pytest.raises(EmbedderMismatchError) as caught:
        ChromaVectorStore.open(
            tmp_path / "c", collection="findings", embedder_name=name, dimension=dim
        )
    text = str(caught.value)
    assert "vendor/model-a (64 dimensions)" in text
    assert "scripts/memory_migrate.py" in text
    assert "--embedder" in text


async def test_a_collection_with_no_embedder_record_is_refused(tmp_path: Path) -> None:
    client = chromadb.PersistentClient(
        path=str(tmp_path / "c"), settings=Settings(anonymized_telemetry=False)
    )
    client.create_collection("findings")
    with pytest.raises(EmbedderMismatchError, match="unknown embedder"):
        ChromaVectorStore.open(
            tmp_path / "c", collection="findings", embedder_name="x", dimension=8
        )


async def test_a_vector_of_the_wrong_length_is_a_mismatch_error_not_a_silent_truncation(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path)
    with pytest.raises(EmbedderMismatchError, match="256 dimensions"):
        await rig.store.upsert(record(), [0.1, 0.2])
    with pytest.raises(EmbedderMismatchError):
        await rig.store.query([0.1], 3)


async def test_records_persist_across_reopening_the_store(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    r = record()
    await rig.store.upsert(r, await rig.embedder.embed_query(r.content))
    reopened = ChromaVectorStore.open(
        rig.path,
        collection=rig.policy.collection,
        embedder_name=rig.embedder.model_name,
        dimension=rig.embedder.dimension,
    )
    assert await reopened.count() == 1
    assert (await reopened.get([r.id])) == [r]
    assert await reopened.get([]) == []


async def test_lookup_by_hash_and_chunk_key_ignores_superseded_records(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    live = record(content="live text", chunk_key="K")
    dead = record(content="dead text", chunk_key="K").model_copy(
        update={"superseded_by_id": "mem_x"}
    )
    for r in (live, dead):
        await rig.store.upsert(r, await rig.embedder.embed_query(r.content))
    assert [r.id for r in await rig.store.find_by_chunk_key("K")] == [live.id]
    assert (
        await rig.store.find_by_hash(dead.content_hash)
    ) == dead  # hash lookup sees every record
    assert await rig.store.find_by_hash("0" * 32) is None


async def test_update_keeps_the_vector_and_missing_records_cannot_be_updated(
    tmp_path: Path,
) -> None:
    rig = make_rig(tmp_path)
    r = record()
    await rig.store.upsert(r, await rig.embedder.embed_query(r.content))
    before = (await rig.store.export_all())[0][1]
    await rig.store.update_record(r.model_copy(update={"verified": False}))
    ((after_record, after_vector),) = await rig.store.export_all()
    assert after_vector == before
    assert after_record.verified is False
    with pytest.raises(MemoryStoreError, match="not stored"):
        await rig.store.update_record(record(content="never stored"))


async def test_delete_and_export(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)
    a, b = record(content="alpha text"), record(content="beta text")
    for r in (a, b):
        await rig.store.upsert(r, await rig.embedder.embed_query(r.content))
    await rig.store.delete([a.id])
    await rig.store.delete([])
    assert [r.id for r, _ in await rig.store.export_all()] == [b.id]


async def test_chroma_failures_surface_as_store_errors(tmp_path: Path) -> None:
    rig = make_rig(tmp_path)

    class Broken:
        def count(self) -> int:
            raise RuntimeError("disk gone")

    rig.store._collection = Broken()
    with pytest.raises(MemoryStoreError, match="failed during count"):
        await rig.store.count()


# ----------------------------------------------------------------------------------- structured
async def test_the_structured_store_persists_and_orders_newest_first(tmp_path: Path) -> None:
    path = tmp_path / "s.sqlite"
    store = StructuredStore(path)
    old = record(
        content='{"a": 1}',
        source_type=DocType.FINANCIAL_STATEMENT,
        date=datetime(2024, 1, 1, tzinfo=UTC),
    )
    new = record(
        content='{"a": 2}',
        source_type=DocType.FINANCIAL_STATEMENT,
        date=datetime(2025, 1, 1, tzinfo=UTC),
    )
    other = record(content='{"a": 3}', source_type=DocType.FINANCIAL_STATEMENT, ticker="AAPL")
    for r in (old, new, other):
        await store.put(r)
    store.close()
    reopened = StructuredStore(path)
    try:
        got = await reopened.query(MemoryFilter(ticker="msft"))
        assert [r.id for r in got] == [new.id, old.id]
        assert await reopened.get(new.id) == new
        assert await reopened.get("nope") is None
        assert await reopened.count() == 3
    finally:
        reopened.close()
    with pytest.raises(MemoryStoreError, match="invalid table name"):
        StructuredStore(None, "bad name; drop")


# ----------------------------------------------------------------------------------- bm25
def test_bm25_ranks_the_passage_with_the_query_words_first() -> None:
    docs = [CYBER, CURRENCY, CLOUD]
    scores = Bm25Index(docs).scores("foreign currency exchange rates")
    assert scores.index(max(scores)) == 1
    assert scores[0] == 0.0 or scores[0] < scores[1]
    assert Bm25Index([]).scores("x") == []
    assert Bm25Index(["only one"]).scores("zzz") == [0.0]


def test_tokenize_keeps_figures_whole_and_drops_stop_words() -> None:
    assert tokenize("The revenue grew 39% to $281.7 billion.") == [
        "revenue",
        "grew",
        "39%",
        "$281.7",
        "billion",
    ]


@settings(max_examples=40, deadline=None, derandomize=True)
@given(
    st.lists(st.text(alphabet="abcde ", min_size=1, max_size=40), min_size=1, max_size=6),
    st.text(alphabet="abcde ", max_size=20),
)
def test_bm25_scores_are_non_negative_and_aligned(docs: list[str], query: str) -> None:
    scores = Bm25Index(docs).scores(query)
    assert len(scores) == len(docs)
    assert all(s >= 0.0 for s in scores)


# ----------------------------------------------------------------------------------- rerank math
def test_recency_halves_at_each_half_life_and_never_goes_negative() -> None:
    assert recency(0, 365) == 1.0
    assert recency(365, 365) == pytest.approx(0.5)
    assert recency(730, 365) == pytest.approx(0.25)
    assert recency(-5, 10) == 1.0
    with pytest.raises(ValueError, match="positive"):
        recency(1, 0)


def test_confidence_decays_with_age() -> None:
    assert confidence_decay(0.8, 0, 100) == pytest.approx(0.8)
    assert confidence_decay(0.8, 100, 100) == pytest.approx(0.4)


def test_combine_is_a_clamped_weighted_sum_and_ignores_negative_similarity() -> None:
    score, parts = combine(0.8, 1.0, 0.5, (0.5, 0.25, 0.25))
    assert score == pytest.approx(0.4 + 0.25 + 0.125)
    assert parts.weights == (0.5, 0.25, 0.25)
    assert combine(-0.9, 0.0, 0.0, (0.5, 0.25, 0.25))[0] == 0.0
    assert combine(1.0, 1.0, 1.0, (0.9, 0.9, 0.9))[0] == 1.0


def is_loaded(reranker: CrossEncoderReranker) -> bool:
    return reranker.is_loaded


class Stub:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.loaded = 0

    def predict(self, pairs: list[tuple[str, str]]) -> list[float]:
        if self.fail:
            raise RuntimeError("model blew up")
        return [0.0 if "alpha" in p else 2.0 for _, p in pairs]


async def test_the_cross_encoder_is_loaded_lazily_and_scores_are_sigmoid_scaled() -> None:
    loads: list[str] = []

    def loader(name: str) -> Stub:
        loads.append(name)
        return Stub()

    reranker = CrossEncoderReranker("vendor/ce", loader=loader)
    assert reranker.name == "vendor/ce"
    assert not is_loaded(reranker)
    assert loads == []
    assert await reranker.score("q", []) == []
    assert loads == []  # nothing to score, nothing loaded
    scores = await reranker.score("q", ["alpha text", "beta text"])
    assert scores[0] == pytest.approx(0.5)
    assert scores[1] == pytest.approx(0.8808, abs=1e-3)
    assert is_loaded(reranker)
    assert loads == ["vendor/ce"]
    await reranker.score("q", ["gamma"])
    assert loads == ["vendor/ce"]  # loaded once


async def test_a_cross_encoder_failure_is_a_rerank_error_not_a_crash() -> None:
    with pytest.raises(RerankError, match="failed"):
        await CrossEncoderReranker("m", loader=lambda n: Stub(fail=True)).score("q", ["x"])


# ----------------------------------------------------------------------------------- queue
def test_the_write_ahead_queue_appends_drains_and_replaces_atomically(tmp_path: Path) -> None:
    q = WriteQueue(tmp_path / "wal" / "q.jsonl")
    assert q.drain() == []
    assert len(q) == 0
    q.append({"n": 1})
    q.append({"n": 2})
    assert [e["n"] for e in q.drain()] == [1, 2]
    q.replace([{"n": 2}])
    assert [e["n"] for e in q.drain()] == [2]
    q.replace([])
    assert not q.path.exists()
    assert len(q) == 0
    assert list((tmp_path / "wal").glob("*.tmp")) == []


def test_a_torn_line_does_not_block_the_rest_of_the_queue(tmp_path: Path) -> None:
    q = WriteQueue(tmp_path / "q.jsonl")
    q.path.write_text('{"n": 1}\n{"n": 2, "tor\n\n[1, 2]\n{"n": 3}\n', encoding="utf-8")
    assert [e["n"] for e in q.drain()] == [1, 3]


def test_an_unwritable_queue_is_a_loud_store_error(tmp_path: Path) -> None:
    directory = tmp_path / "is_a_dir"
    directory.mkdir()
    with pytest.raises(MemoryStoreError, match="cannot write the write-ahead queue"):
        WriteQueue(directory).append({"n": 1})


# ----------------------------------------------------------------------------------- migration
async def test_migration_re_embeds_every_record_under_the_new_model_and_keeps_a_backup(
    tmp_path: Path,
) -> None:
    old = HashEmbedder(dim=64, name="vendor/old")
    path = tmp_path / "chroma"
    store = ChromaVectorStore.open(
        path, collection=POLICY.collection, embedder_name=old.model_name, dimension=64
    )
    ids = []
    for text in (CYBER, CURRENCY, CLOUD):
        r = record(content=text)
        await store.upsert(r, await old.embed_query(text))
        ids.append(r.id)
    # a real migration runs in its own process; here, release this process's open Chroma files
    del store
    gc.collect()
    new = HashEmbedder(dim=128, name="vendor/new")
    report = await migrate_collection(path, POLICY.collection, new, tag=NOW)
    assert (report.records, report.old_embedder, report.old_dimension) == (3, "vendor/old", 64)
    assert (report.new_embedder, report.new_dimension) == ("vendor/new", 128)
    assert report.backup.exists()
    assert report.backup.name.endswith("20261007T120000")
    migrated = ChromaVectorStore.open(
        path, collection=POLICY.collection, embedder_name="vendor/new", dimension=128
    )
    assert sorted(r.id for r in await migrated.list_records()) == sorted(ids)  # ids preserved
    q = await new.embed_query("cybersecurity breach customer data")
    best = (await migrated.query(q, 1))[0]
    assert best.record.id == ids[0]
    with pytest.raises(EmbedderMismatchError):  # and the old model no longer opens it
        ChromaVectorStore.open(
            path, collection=POLICY.collection, embedder_name="vendor/old", dimension=64
        )
    with pytest.raises(MemoryStoreError, match="already exists"):
        await migrate_collection(path, POLICY.collection, new, tag=NOW)


def test_the_similarity_floor_is_per_embedder_because_cosine_scales_differ() -> None:
    assert POLICY.min_similarity_for("intfloat/e5-small-v2") == 0.80
    assert (
        POLICY.min_similarity_for("test/hash-embedder") == POLICY.retrieval.min_similarity.default
    )
    assert POLICY.retrieval.min_similarity.default == 0.20


def test_bm25_weights_rare_terms_above_common_ones() -> None:
    docs = [
        "revenue revenue revenue growth growth growth",  # the common words, repeated
        "revenue growth quarterly cryptocurrency",  # one rare word
        "revenue growth outlook",
        "revenue growth margin",
    ]
    scores = Bm25Index(docs).scores("revenue growth cryptocurrency")
    assert scores.index(max(scores)) == 1  # a bare term count would pick document 0
