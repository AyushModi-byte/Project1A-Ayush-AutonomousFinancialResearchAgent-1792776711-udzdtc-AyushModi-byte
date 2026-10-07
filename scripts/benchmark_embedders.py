"""Benchmark candidate local embedding models on a small real financial retrieval set (P15).

The corpus is built from **recorded** text only (CLAUDE.md section 0.2 keeps invented data out of
production code, and a benchmark on invented passages would measure nothing): the five 10-K
filings recorded in ``tests/fixtures/sec_filing_search/`` (Item 1 Business, Item 1A risk factors,
Item 1C cybersecurity - parsed with T01's real parser and chunked with ``memory/chunking.py``)
and the recorded Tavily news results in ``tests/fixtures/web_search/``. The queries are
hand-written questions in ``tests/fixtures/memory_benchmark/queries.yaml``; each names the
passages that answer it by a phrase that must occur in them, and the run fails if a phrase
matches nothing.

For each model it reports, over the whole mixed corpus (*unfiltered*, the hard case) and
restricted to the query's ticker (*filtered*, how T06 is normally called): MRR and Recall@1/3/5 -
overall and by query kind (lexical, paraphrase, news) - plus embedding throughput and the model's
dimension and window.

Run (downloads each model once, ~100 MB each)::

    python scripts/benchmark_embedders.py     # writes results/embedder_benchmark_<date>.json

The default is chosen by the rule printed at the end (best mean of unfiltered and filtered MRR;
within 0.01, the faster model) and recorded in docs/memory_semantic.md and ADR-004.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from ara.config import project_root
from memory.chunking import ChunkSpec, chunk_news, chunk_sec
from memory.embeddings import Embedder, SentenceTransformerEmbedder
from memory.policy import ChunkingPolicy, load_memory_policy
from tools.sec_html import html_to_document
from tools.sec_sections import locate_sections, split_risk_factors

__all__ = [
    "BenchChunk",
    "BenchQuery",
    "ModelSpec",
    "build_corpus",
    "evaluate",
    "gold_ids",
    "load_queries",
]

TICKERS = ("MSFT", "AAPL", "NVDA", "TSLA", "PLTR")
SEC_SECTIONS = {"business": "Item 1. Business", "cybersecurity": "Item 1C. Cybersecurity"}


@dataclass(frozen=True)
class ModelSpec:
    """A candidate model and the prefixes its authors specify for retrieval."""

    name: str
    query_prefix: str = ""
    doc_prefix: str = ""


CANDIDATES = (
    ModelSpec("sentence-transformers/all-MiniLM-L6-v2"),
    ModelSpec("BAAI/bge-small-en-v1.5"),
    ModelSpec("thenlper/gte-small"),
    ModelSpec("intfloat/e5-small-v2", query_prefix="query: ", doc_prefix="passage: "),
)


@dataclass(frozen=True)
class BenchChunk:
    """One passage of the benchmark corpus."""

    id: str
    ticker: str | None
    kind: str
    title: str
    text: str


@dataclass(frozen=True)
class BenchQuery:
    """One hand-written question and the phrase that locates its answer."""

    id: str
    kind: str
    ticker: str | None
    text: str
    field: str
    contains: str


@dataclass
class _Part:
    """Structural stand-in for T01's ``TextChunk`` (the chunker reads four attributes)."""

    index: int
    kind: str
    title: str | None
    text: str


# --------------------------------------------------------------------------------- corpus
def _filing_html(fixtures: Path, ticker: str) -> str:
    data = json.loads(
        (fixtures / "sec_filing_search" / f"{ticker}.json").read_text(encoding="utf-8")
    )
    for item in data["interactions"]:
        if item["url"].endswith(".htm"):
            return str(item["response_body"])
    raise ValueError(f"no recorded 10-K body for {ticker}")


def _filing_chunks(
    fixtures: Path, ticker: str, policy: ChunkingPolicy
) -> list[tuple[ChunkSpec, str, str]]:
    """Return (chunk, kind, title) for a filing's business, risk-factor and cybersecurity text."""
    document = html_to_document(_filing_html(fixtures, ticker))
    sections = {s.key: s for s in locate_sections(document, "10-K")}
    out: list[tuple[ChunkSpec, str, str]] = []
    risks = sections.get("risk_factors")
    if risks is not None:
        for index, factor in enumerate(split_risk_factors(document, risks)):
            part = _Part(
                index, "risk_factor", factor.title, document.text[factor.start : factor.end]
            )
            for chunk in chunk_sec(
                [part], ticker=ticker, form="10-K", section_key="item_1a",
                section_title="Item 1A. Risk Factors", fiscal_label=None, policy=policy,
            ):  # fmt: skip
                out.append((chunk, "risk_factor", factor.title))
    for key, title in SEC_SECTIONS.items():
        span = sections.get(key)
        if span is None:
            continue
        part = _Part(0, "section", None, document.text[span.start : span.end])
        for chunk in chunk_sec(
            [part], ticker=ticker, form="10-K", section_key=key, section_title=title,
            fiscal_label=None, policy=policy,
        ):  # fmt: skip
            out.append((chunk, key, title))
    return out


def _news_chunks(fixtures: Path, policy: ChunkingPolicy) -> list[tuple[ChunkSpec, str, str]]:
    seen: set[str] = set()
    out: list[tuple[ChunkSpec, str, str]] = []
    for path in sorted((fixtures / "web_search").glob("tavily__*.json")):
        for interaction in json.loads(path.read_text(encoding="utf-8"))["interactions"]:
            if "tavily" not in interaction["url"]:
                continue
            body = json.loads(interaction["response_body"])
            for result in body.get("results", []):
                if result["url"] in seen or not result.get("content"):
                    continue
                seen.add(result["url"])
                host = result["url"].split("/")[2]
                for chunk in chunk_news(
                    result["title"], result["content"], publisher=host, policy=policy
                ):
                    out.append((chunk, "news", result["title"]))
    return out


def build_corpus(
    fixtures: Path | None = None, policy: ChunkingPolicy | None = None
) -> list[BenchChunk]:
    """Build the corpus from the recorded filings and news, deterministically."""
    root = fixtures or project_root() / "tests" / "fixtures"
    pol = policy or load_memory_policy().chunking
    corpus: list[BenchChunk] = []
    for ticker in TICKERS:
        for n, (chunk, kind, title) in enumerate(_filing_chunks(root, ticker, pol)):
            corpus.append(BenchChunk(f"{ticker}-{n}", ticker, kind, title, chunk.text))
    for n, (chunk, kind, title) in enumerate(_news_chunks(root, pol)):
        corpus.append(BenchChunk(f"news-{n}", None, kind, title, chunk.text))
    return corpus


def load_queries(path: Path | None = None) -> list[BenchQuery]:
    """Load the hand-written queries."""
    file = path or project_root() / "tests" / "fixtures" / "memory_benchmark" / "queries.yaml"
    raw = yaml.safe_load(file.read_text(encoding="utf-8"))
    return [BenchQuery(**q) for q in raw["queries"]]


def gold_ids(query: BenchQuery, corpus: Sequence[BenchChunk]) -> set[str]:
    """Return the ids of the chunks that answer ``query``.

    Raises:
        ValueError: The query's phrase matches no chunk, so it could never be answered.
    """
    needle = query.contains.lower()
    found = {
        c.id
        for c in corpus
        if (c.ticker == query.ticker if query.ticker else c.kind == "news")
        and needle in (c.title if query.field == "title" else c.text).lower()
    }
    if not found:
        raise ValueError(
            f"query {query.id!r}: no chunk contains {query.contains!r} in {query.field}"
        )
    return found


# --------------------------------------------------------------------------------- evaluation
def _rank(scores: list[float], ids: list[str]) -> list[str]:
    return [i for _, i in sorted(zip(scores, ids, strict=True), key=lambda p: (-p[0], p[1]))]


def _metrics(ranked: list[str], gold: set[str]) -> dict[str, float]:
    first = next((n for n, i in enumerate(ranked, 1) if i in gold), None)
    return {
        "rr": 0.0 if first is None else 1.0 / first,
        "r1": float(first is not None and first <= 1),
        "r3": float(first is not None and first <= 3),
        "r5": float(first is not None and first <= 5),
    }


def _mean(rows: list[dict[str, float]]) -> dict[str, float]:
    return (
        {k: round(sum(r[k] for r in rows) / len(rows), 4) for k in ("rr", "r1", "r3", "r5")}
        if rows
        else {}
    )


async def evaluate(
    embedder: Embedder,
    corpus: Sequence[BenchChunk],
    queries: Sequence[BenchQuery],
    *,
    query_prefix: str = "",
    doc_prefix: str = "",
) -> dict[str, Any]:
    """Score one embedder: MRR and Recall@k, unfiltered and ticker-filtered, overall and by kind."""
    started = time.perf_counter()
    vectors = await embedder.embed_documents([doc_prefix + c.text for c in corpus])
    seconds = time.perf_counter() - started
    ids = [c.id for c in corpus]
    by_id = {c.id: c for c in corpus}
    rows: dict[str, list[dict[str, float]]] = defaultdict(list)
    for q in queries:
        qv = await embedder.embed_query(query_prefix + q.text)
        scores = [sum(a * b for a, b in zip(qv, v, strict=True)) for v in vectors]
        gold = gold_ids(q, corpus)
        unfiltered = _metrics(_rank(scores, ids), gold)
        keep = [
            n
            for n, i in enumerate(ids)
            if (by_id[i].ticker == q.ticker if q.ticker else by_id[i].kind == "news")
        ]
        filtered = _metrics(_rank([scores[n] for n in keep], [ids[n] for n in keep]), gold)
        for label, m in (("unfiltered", unfiltered), ("filtered", filtered)):
            rows[label].append(m)
            rows[f"{label}/{q.kind}"].append(m)
    return {
        "metrics": {k: _mean(v) for k, v in sorted(rows.items())},
        "chunks": len(corpus),
        "embed_seconds": round(seconds, 2),
        "chunks_per_second": round(len(corpus) / seconds, 1) if seconds else None,
    }


def choose(results: dict[str, dict[str, Any]]) -> str:
    """Pick the default: best mean of unfiltered and filtered MRR; within 0.01, the faster model."""

    def score(name: str) -> float:
        m = results[name]["metrics"]
        return float(m["unfiltered"]["rr"] + m["filtered"]["rr"]) / 2

    best = max(score(n) for n in results)
    near = [n for n in results if best - score(n) <= 0.01]
    return max(near, key=lambda n: results[n]["chunks_per_second"] or 0.0)


async def run(models: Sequence[ModelSpec], out: Path) -> dict[str, Any]:
    """Benchmark every model and write the JSON report."""
    corpus, queries = build_corpus(), load_queries()
    for q in queries:
        gold_ids(q, corpus)  # fail fast on an unanswerable query
    report: dict[str, Any] = {
        "date": datetime.now(UTC).date().isoformat(),
        "corpus": {
            "chunks": len(corpus),
            "by_kind": {
                k: sum(1 for c in corpus if c.kind == k) for k in sorted({c.kind for c in corpus})
            },
            "queries": len(queries),
            "gold_per_query": {q.id: len(gold_ids(q, corpus)) for q in queries},
        },
        "models": {},
    }
    for spec in models:
        embedder = SentenceTransformerEmbedder(spec.name)
        result = await evaluate(
            embedder, corpus, queries, query_prefix=spec.query_prefix, doc_prefix=spec.doc_prefix
        )
        model = embedder._load()
        result.update(
            dimension=embedder.dimension, max_seq_length=getattr(model, "max_seq_length", None)
        )
        report["models"][spec.name] = result
        m = result["metrics"]
        print(
            f"{spec.name:45s} dim={result['dimension']:<4} win={result['max_seq_length']}  "
            f"MRR unf={m['unfiltered']['rr']:.3f} fil={m['filtered']['rr']:.3f}  "
            f"R@1={m['unfiltered']['r1']:.2f} R@5={m['unfiltered']['r5']:.2f}  "
            f"{result['chunks_per_second']} chunks/s"
        )
    report["chosen_default"] = choose(report["models"])
    report["selection_rule"] = (
        "best mean of unfiltered and filtered MRR; within 0.01, the faster model"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
    print(f"\nchosen default: {report['chosen_default']}\nwrote {out}")
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--models", nargs="*", help="model ids (default: the four candidates)")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    specs = [s for s in CANDIDATES if not args.models or s.name in args.models]
    out = (
        args.out
        or project_root() / "results" / f"embedder_benchmark_{datetime.now(UTC):%Y-%m-%d}.json"
    )
    asyncio.run(run(specs, out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
