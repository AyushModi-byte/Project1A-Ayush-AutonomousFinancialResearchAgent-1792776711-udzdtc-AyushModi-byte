# Tool T06 — `vector_db_search`

Recall what ARA-1 has already researched: prior verified findings, filing passages, transcript Q&A,
news. **Call this first when planning** (PRD §20): a recalled finding costs no API quota and counts
towards AB-4. Implemented in P15; behaviour in [../memory_semantic.md](../memory_semantic.md).

| Field | Value |
|---|---|
| **Purpose** | Ranked recall from semantic memory with staleness and decayed confidence. |
| **Use when** | At the start of any research step, before an external call. |
| **Do not use for** | Fresh data (T01–T05), or as proof that something does not exist: an empty result means *nothing is stored*. |
| **Module** | `tools/vector_db.py` (`VectorDbSearchTool`); logic in `memory/recall.py` via `ara.memory_api.SemanticMemoryAPI`. |
| **Timeout / cache** | 5 s; never cached (`vector_search: null`). |
| **Quota** | None (local). |
| **Fallbacks** | Internal: relaxed filters → BM25 keyword → disclosed empty result. No other tool in the chain. |

## Input (`VectorSearchArgs`)

| Field | Default | Notes |
|---|---|---|
| `query` | required | 2–500 characters, natural language. |
| `top_k` | 5 | 1–20. |
| `filter` | none | `ticker` (case-insensitive), `source_type`, `date_from`, `date_to`, `fiscal_label`, `chunk_type`, `verified_only`, `include_superseded`. Applied **before** the vector search. |
| `include_embedding` | false | Also return each stored vector (large). |

For stored statements use `filter: {ticker, source_type: "financial_statement"}`: they are structured
records retrieved by metadata, not by similarity.

## Output (`RecallResult`)

`hits[]`, each with `record` (all stored fields), `similarity` (cosine, `null` for keyword/metadata
matches), `rerank_score` and its `parts` (similarity, tier, recency, weights 0.5/0.25/0.25), `match`
(`vector` / `keyword` / `metadata`), `age_days`, `stale`, `staleness_note`, `effective_confidence`
(stored confidence decayed by age) and optionally `embedding`. Also `strategy`, `relaxed` (filters
dropped), `embedder`, `dimension`, `reranker`, `candidates_considered`, `store_size`,
`excluded_hard_stale` and `disclosures`.

## Status and confidence

| Outcome | `status` | `confidence_penalty` |
|---|---|---|
| Strict recall (or structured metadata) | `ok` | 0 |
| Filters relaxed (never `ticker` / `verified_only`) | `partial` | 0.05 |
| Keyword (BM25) fallback | `partial` | 0.10 |
| Nothing found | `partial`, `hits: []`, a disclosure naming the store size and filter | 0 |

Provenance: one `memory_record` entry per hit (the record's own tier, URL / accession, source date,
content hash); for an empty recall one tier-5 entry recording that the store was consulted.

## Errors

`EmbedderMismatchError` (the store was built by another embedder; message carries the migration
command) and `MemoryStoreError` (store unreadable). Invalid arguments are rejected by the registry.
