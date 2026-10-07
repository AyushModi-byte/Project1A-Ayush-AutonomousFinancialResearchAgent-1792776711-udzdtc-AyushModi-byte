# Semantic (long-term) memory

Persistent, structure-aware memory of what ARA-1 has already researched, so a later run recalls a
verified finding instead of spending an API call on it (AB-4). Implemented in P15. Requirements: PRD
§24, §27–§31; Blueprint §6 T06/T07 and §7. Tools: [`vector_db_search`](tools/vector_db_search.md)
(T06) and [`vector_db_store`](tools/vector_db_store.md) (T07).

| Piece | Where |
|---|---|
| Records and the filter / outcome models | `ara/models/memory.py` (`MemoryRecord`), `ara/models/recall.py` |
| The contract the tools depend on | `ara/memory_api.py` (`SemanticMemoryAPI`) |
| Policy (all tunables) | `config/memory.yaml`, `memory/policy.py`; tier weights from `config/source_tiers.yaml` |
| Vector store (Chroma) | `memory/vector_store.py` |
| Structured statement store (SQLite) | `memory/structured_store.py` |
| Chunkers | `memory/chunking.py` |
| Write path and service | `memory/semantic.py`, `memory/write_policy.py`, `memory/write_queue.py` |
| Recall pipeline | `memory/recall.py`, `memory/rerank.py`, `memory/bm25.py` |
| Embedder | `memory/embeddings.py` (adapter), `memory.semantic.build_embedder` (adds model prefixes) |
| Migration | `memory/migrate.py`, `scripts/memory_migrate.py` |
| Benchmark | `scripts/benchmark_embedders.py`, `tests/fixtures/memory_benchmark/queries.yaml`, `results/embedder_benchmark_2026-10-07.json` |

`tools` and `memory` are sibling layers and may not import each other (Blueprint §13, enforced by
import-linter), so the tools speak the models in `ara` to anything implementing `SemanticMemoryAPI`;
the composition root (the agent, P18+) passes `SemanticMemory` in. **Nothing wires it yet** — see TD-082.

## The record

`MemoryRecord` holds the nine source fields (id, content, ticker, source_type, date, confidence,
researcher_session, verified — the ninth, the *embedding*, lives in Chroma keyed by id and is returned
on request: `include_embedding=true`) plus the PRD §24 additions: `as_of`, `period`, `tier`,
`source_url` / `accession`, `content_hash`, `entity_ids`, `chunk_type`, `supersedes_id`,
`ttl_expires_at`, `created_at`, and two P15 additions, `chunk_key` and `superseded_by_id`. A record
must be citable again: a filing with neither URL nor accession is refused.

Chroma stores a record as the content (its document), the **filter columns** (`ticker`,
`source_type`, epoch-second `date_ts`, `fiscal_label`, `chunk_type`, `verified`, `superseded`, TTL)
and the full record JSON. The Chroma `where` clause and the Python predicate used by the keyword
fallback and the structured store are tested to agree on every filter.

## Embedder, dimension and the mismatch error

The collection records the **embedder name and the dimension read from the loaded model** in its
metadata (`hnsw:space = cosine`). Opening it with a different embedder — or the same dimension from a
different model, whose vectors live in another space — raises `EmbedderMismatchError`:

> The collection at … was built with *X (n dimensions)*, but the embedder now in use is *Y*. Vectors
> from different models are not comparable. Either set `EMBEDDING_MODEL` back … or migrate:
> `python scripts/memory_migrate.py --path … --embedder Y` …

The migration reads every record's content and metadata, moves the old directory aside as
`<path>.bak-<timestamp>` (never deleted), builds a new collection and re-embeds. Records keep their
ids. A vector of the wrong length is the same error, never a silent truncation. No dimension literal
exists in `memory/` (ERROR_LOG E5 guard).

### Benchmark and the default (ADR-004)

Corpus: **956 chunks from recorded text only** — the five recorded 10-Ks (MSFT, AAPL, NVDA, TSLA, PLTR:
703 risk-factor, 154 business and 24 cybersecurity chunks, parsed with T01's real parser and cut by
`memory/chunking.py`) and 75 chunks of recorded Tavily news. **30 hand-written queries** (18 lexical, 8
paraphrase, 4 news); each names its answer by a phrase that must occur in the passage, and the run
fails if one matches nothing. "Unfiltered" ranks the whole mixed corpus; "filtered" restricts to the
query's ticker (how T06 is normally called).

| Model | Dim | Window | MRR unfiltered | MRR filtered | R@1 | R@5 | MRR lexical | MRR paraphrase | chunks/s* |
|---|---|---|---|---|---|---|---|---|---|
| **intfloat/e5-small-v2** (chosen) | 384 | 512 | **0.831** | **0.831** | 0.73 | **0.97** | 0.919 | **0.549** | 8.9 |
| thenlper/gte-small | 384 | 512 | 0.798 | 0.817 | 0.73 | 0.90 | 0.903 | 0.460 | 1.7 |
| all-MiniLM-L6-v2 | 384 | 256 | 0.791 | 0.812 | 0.73 | 0.93 | 0.919 | 0.400 | 7.4 |
| BAAI/bge-small-en-v1.5 | 384 | 512 | 0.763 | 0.798 | 0.63 | 0.93 | 0.880 | 0.383 | 10.7 |

\*CPU throughput on a shared developer laptop; indicative only. The benchmark was run twice (`results/embedder_benchmark_2026-10-06.json` and `..._2026-10-07.json`); the metrics are identical, throughput differs. Selection rule (written before the
run): best mean of unfiltered and filtered MRR, and within 0.01 the faster model. e5-small-v2 won on
quality outright; it needs `query: ` / `passage: ` prefixes, which `config/memory.yaml` lists beside
the model name and `build_embedder` applies (omitting them silently degrades it).

**Read these numbers with care.** Thirty queries is a small sample: the gaps between the top four on
lexical queries are one or two queries, and only the paraphrase gap (0.55 against 0.38–0.46) is large.
All four find the right *topic*; none reliably puts a paraphrased answer first (paraphrase R@1 is
0.13–0.38). Chunks of 1,400 characters exceed all-MiniLM-L6-v2's 256-token window, which truncates
their tails. The earlier default (all-MiniLM-L6-v2, chosen in P02 before any measurement) is therefore
replaced — an existing collection built with it must be migrated.

### The similarity floor

e5 compresses cosine similarities into a narrow band. Measured with the real model: the best passage
for each of the 30 queries scored **0.838–0.916**; the best passage for six off-topic queries (recipes,
football, hiking, bicycle tyres, influenza, nonsense words) scored **0.743–0.820**. The floor
(`retrieval.min_similarity`, per embedder) is **0.80** for e5-small-v2 and 0.20 for an unmeasured model.
It removes clearly unrelated passages but still admits the highest off-topic score — the separation is
real and thin (TD-079). It is a first filter, not a relevance guarantee.

## Chunking

Pluggable chunkers with golden tests; every chunk starts with a context header (company, document,
section) so its embedding carries identity, and carries a stable `chunk_key`.

| Source | Chunk | Notes |
|---|---|---|
| SEC filing | one per Item section; one per **risk factor** inside Item 1A | T01 already delimits them; only an over-long passage is split (sentences, then words, with overlap) and keys get `#n` |
| Transcript | one per prepared-remarks turn; one per **Q&A pair** | a question is never separated from its answer; speakers in the header |
| News | **paragraphs**, each prefixed with headline + first paragraph | prefix capped (300 chars); no `chunk_key` (articles are not restated) |
| Financial statements | **not chunked for embedding**: one JSON record per (period, provider) | stored in the structured store, retrieved by metadata |

Header + body never exceeds `chunking.max_chars` (1,400); a header longer than a third of the window is
truncated. The chunkers read the tools' real result models through structural `Protocol` types.

## Write policy

Applied in this order to every write (`memory/semantic.py`, `memory/write_policy.py`):

1. **Exact duplicate** (content hash, whitespace-normalised) → never stored twice. The stored record
   is only *upgraded* if the new sighting is better: unverified → verified (with the higher
   confidence), a longer lifetime, a better tier. Otherwise `skipped`. Verification is never lowered.
   Text that was *superseded* is not resurrected.
2. **Supersede** — an explicit `supersedes_id`, or the same `chunk_key` from a **different filing**
   (different accession; different URL when neither has one): the new record is created, the old is
   kept, flagged `superseded_by_id`, and excluded from recall by default (`include_superseded` shows
   both). The same key from the *same* filing updates in place.
3. **Near duplicate** — cosine ≥ 0.95 to a live record of the same ticker, source type and chunk type
   → the stored record is **updated** (newer text replaces older; an older near-duplicate is
   `skipped`). It never merges across companies or source types.
4. Otherwise **created**.

`verified=False` is the incremental write; `mark_verified(ids)` is the post-verification upgrade
(Blueprint §7). `confidence` is mandatory — only verified or explicitly confidence-tagged findings are
stored. **TTL** comes from `ttl_days` by source type unless the writer states one (news 7 d, transcripts
90 d, filings 365 d …). **Statements** (`financial_statement`, `xbrl_companyfacts`) must be a JSON
object, are stored in the structured store, and follow the same hash / restatement rules.

**Failure.** A store or embedding failure is retried once, then the write is appended to the
**write-ahead JSONL queue** and reported `queued`. `replay_queue()` (also tried at the start of each
write) re-submits it; a write that had actually landed becomes a `skipped` duplicate. A malformed entry
is dropped so it cannot block the rest.

## Recall

`metadata filter → vector search → threshold → re-rank → annotate` (`memory/recall.py`):

* **Filter first**, pushed into the vector query: ticker (case-insensitive), source type, date range,
  fiscal label, chunk type, `verified_only`; superseded records excluded unless asked.
* **Candidates** `max(20, 4 × top_k)` by cosine; below the per-embedder floor → dropped.
* **Re-rank** `0.5 × similarity + 0.25 × tier + 0.25 × recency`. Tier = the weight from
  `source_tiers.yaml` (filing 1.0, API 0.85, management 0.70, news 0.50, social 0.20 — the corrected
  order, ERROR_LOG E2). Recency = `0.5 ** (age / half-life)` (news/web 14 d, transcripts 90 d,
  filings 365 d). A configured **cross-encoder** (`cross-encoder/ms-marco-MiniLM-L-6-v2`, optional,
  lazily loaded, off by default) replaces cosine in the similarity term for the top 20; if it cannot
  load, recall continues with weighted cosine and says so. The score terms are returned on every hit.
* **Annotate**: age in days, `stale` (past TTL), a staleness note, and **confidence decayed by age**.
  Expired news and web pages (*hard-stale*) are withheld and counted; an expired filing is returned
  flagged. All-stale and unverified-hit disclosures are added.

**Fallback chain** (Blueprint T06), each step named on the result and costing confidence
(`fallbacks.yaml`): strict recall → **relaxed filters** (drop, in order: date_from, date_to,
fiscal_label, chunk_type, source_type; penalty 0.05) → **keyword BM25** over the stored text (penalty
0.10) → an **explicit empty result** saying what the store holds. `ticker` and `verified_only` are
**never relaxed**: relaxing them would let one company answer for another, or unverified claims pass.
Statements are recalled with `filter.source_type = financial_statement` (+ ticker), by metadata.

## Tests

| Suite | Proves |
|---|---|
| `test_semantic_memory.py` (40) | round trip with every field; dedupe, verified monotonicity, near-duplicate update, older near-duplicate skipped, no merge across ticker / source type / chunk type; restatement supersede and in-place update; explicit supersede; statements structured and not embedded; queue, replay, retry; ranking over a fixed corpus, the 0.5/0.25/0.25 formula, filters, relaxation, ticker never relaxed, keyword fallback, empty store, staleness, hard-stale news, cross-encoder rescoring and degradation, `mark_verified`, batched `ingest` |
| `test_memory_components.py` (39) | policy validation; record ↔ metadata round trip; Chroma filter == Python predicate on 12 filters; collection metadata, mismatch errors (other model, other dimension, no record), wrong-length vector, persistence across reopen, update keeps the vector; structured store; BM25 (incl. IDF); re-rank maths; lazy cross-encoder; queue; migration |
| `test_memory_chunking.py` (12) | golden outputs for SEC, transcript, news, statements; splitting properties (Hypothesis) |
| `test_vector_db_tools.py` (15) | T07 → T06 through the registry and executor with all nine fields; statuses, penalties, provenance, validation, queued write |
| `test_benchmark_embedders.py` (7) | gold matching, metrics, selection rule, the recorded corpus answers every query |
| `test_memory_live.py` (live) | real `e5-small-v2` + real Chroma over the recorded Apple 10-K; right risk factor recalled |

All Chroma tests use a temp directory and a deterministic hash embedder (no network, no torch).
A 22-mutation check of the write, recall, filter and scoring rules caught all but one equivalent
mutant (a `ticker` entry in a field list the policy already forbids relaxing).

## Limits (see TECHNICAL_DEBT TD-079 to TD-085)

The similarity floor separates thinly; the policy numbers (TTLs, half-lives, default tiers) are
defaults, not measurements; the benchmark is 30 queries; nothing yet writes to memory during a run
(the composition root is P18+); keyword fallback ranks a filtered scan of at most 5,000 records; entity
filtering (`entity_ids`) is stored but not yet a recall filter.
