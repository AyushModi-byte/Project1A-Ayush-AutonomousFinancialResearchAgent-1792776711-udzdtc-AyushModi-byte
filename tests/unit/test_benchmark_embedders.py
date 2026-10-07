"""The embedder benchmark's corpus, gold matching, metrics and selection rule (P15 requirement 6).

The models themselves are not loaded here (that needs a download); the live run is
``python scripts/benchmark_embedders.py`` and its numbers are in ``docs/memory_semantic.md``.
"""

from __future__ import annotations

from typing import ClassVar

import pytest

from memory.policy import load_memory_policy
from scripts.benchmark_embedders import (
    BenchChunk,
    BenchQuery,
    build_corpus,
    choose,
    evaluate,
    gold_ids,
    load_queries,
)
from tests.unit.memory_support import HashEmbedder

CORPUS = [
    BenchChunk("a1", "AAA", "risk_factor", "Currency risk", "exchange rates affect revenue abroad"),
    BenchChunk(
        "a2", "AAA", "risk_factor", "Supply risk", "single source suppliers may fail to deliver"
    ),
    BenchChunk("b1", "BBB", "risk_factor", "Currency risk", "exchange rates affect revenue abroad"),
    BenchChunk(
        "n1", None, "news", "Recall headline", "the company recalled vehicles over a window flaw"
    ),
]


def query(**kw: object) -> BenchQuery:
    base = {
        "id": "q",
        "kind": "lexical",
        "ticker": "AAA",
        "text": "exchange rates revenue",
        "field": "title",
        "contains": "currency",
    }
    return BenchQuery(**{**base, **kw})  # type: ignore[arg-type]


def test_gold_is_the_ticker_scoped_chunks_containing_the_phrase() -> None:
    assert gold_ids(query(), CORPUS) == {"a1"}  # BBB has the same title but a different ticker
    assert gold_ids(query(ticker="BBB"), CORPUS) == {"b1"}
    assert gold_ids(query(ticker=None, contains="recall"), CORPUS) == {"n1"}  # news queries
    assert gold_ids(query(field="text", contains="single source"), CORPUS) == {"a2"}


def test_a_query_with_no_answer_fails_loudly() -> None:
    with pytest.raises(ValueError, match="no chunk contains 'warranty'"):
        gold_ids(query(contains="warranty"), CORPUS)


async def test_evaluate_reports_mrr_and_recall_unfiltered_and_filtered() -> None:
    queries = [
        query(),
        query(id="r", ticker="AAA", text="suppliers deliver single source", contains="supply"),
        query(
            id="n",
            ticker=None,
            kind="news",
            text="recalled vehicles window flaw",
            contains="recall",
        ),
    ]
    result = await evaluate(HashEmbedder(), CORPUS, queries)
    m = result["metrics"]
    # "exchange rates revenue" ties a1 with b1 on cosine; the tie breaks by id, so a1 ranks first
    assert m["unfiltered"] == {"rr": 1.0, "r1": 1.0, "r3": 1.0, "r5": 1.0}
    assert m["filtered"]["rr"] == 1.0
    assert set(m) == {
        "unfiltered",
        "filtered",
        "unfiltered/lexical",
        "filtered/lexical",
        "unfiltered/news",
        "filtered/news",
    }
    assert result["chunks"] == 4
    assert result["embed_seconds"] >= 0


async def test_the_filter_removes_other_companies_distractors() -> None:
    q = query(ticker="BBB", contains="currency")  # BBB's chunk is the *later* id on a cosine tie
    unfiltered = (await evaluate(HashEmbedder(), CORPUS, [q]))["metrics"]
    assert (
        unfiltered["unfiltered"]["rr"] == 0.5
    )  # a1 (the AAA copy) outranks b1 on the id tie-break
    assert unfiltered["filtered"]["rr"] == 1.0


async def test_prefixes_are_applied_to_queries_and_documents() -> None:
    class Spy(HashEmbedder):
        seen: ClassVar[list[str]] = []

        async def embed_documents(self, texts):  # type: ignore[no-untyped-def]
            Spy.seen += list(texts)
            return await super().embed_documents(texts)

    await evaluate(Spy(), CORPUS[:2], [query()], query_prefix="query: ", doc_prefix="passage: ")
    assert Spy.seen[0].startswith("passage: ")
    assert any(t.startswith("query: ") for t in Spy.seen)


def result(rr_u: float, rr_f: float, speed: float) -> dict[str, object]:
    return {
        "metrics": {"unfiltered": {"rr": rr_u}, "filtered": {"rr": rr_f}},
        "chunks_per_second": speed,
    }


def test_the_default_is_the_best_mean_mrr_and_the_faster_of_near_ties() -> None:
    assert (
        choose({"slow-best": result(0.9, 0.9, 5), "fast-worse": result(0.7, 0.7, 50)})
        == "slow-best"
    )
    assert (
        choose({"slow-best": result(0.90, 0.90, 5), "fast-near": result(0.895, 0.895, 50)})
        == "fast-near"
    )


# ------------------------------ recorded corpus
def test_the_recorded_corpus_is_real_chunked_within_the_window_and_answers_every_query() -> None:
    corpus = build_corpus()
    limit = load_memory_policy().chunking.max_chars
    assert len(corpus) > 500
    assert max(len(c.text) for c in corpus) <= limit
    kinds = {c.kind for c in corpus}
    assert {"risk_factor", "business", "cybersecurity", "news"} <= kinds
    assert {c.ticker for c in corpus if c.ticker} == {"MSFT", "AAPL", "NVDA", "TSLA", "PLTR"}
    queries = load_queries()
    assert len(queries) >= 30
    assert {q.kind for q in queries} == {"lexical", "paraphrase", "news"}
    for q in queries:
        assert gold_ids(q, corpus), q.id  # every query is answerable from the recorded text
    risk = next(c for c in corpus if c.ticker == "MSFT" and c.kind == "risk_factor")
    assert risk.text.startswith("MSFT 10-K | Item 1A. Risk Factors | ")  # header carries identity
