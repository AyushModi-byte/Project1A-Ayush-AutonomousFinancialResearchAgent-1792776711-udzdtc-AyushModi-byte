# Tool T07 — `vector_db_store`

Persist a finding so a later run can recall it. Implemented in P15; policy in
[../memory_semantic.md](../memory_semantic.md#write-policy).

| Field | Value |
|---|---|
| **Purpose** | Write a finding under the dedupe / supersede / TTL policy. |
| **Use when** | After a finding is extracted (`verified=false`) and again after verification (`verified=true`). |
| **Do not use for** | Unsourced claims: `confidence` is required, and a filing needs a URL or accession. |
| **Module** | `tools/vector_db.py` (`VectorDbStoreTool`); logic in `memory/semantic.py`, `memory/write_policy.py`. |
| **Timeout / cache** | 10 s; never cached. **Quota:** none. |
| **Fallbacks** | Internal: one retry, then the write-ahead JSONL queue (replayed on the next write or `replay_queue()`). |

## Input (`VectorStoreArgs`)

`content` (1–20,000 chars) and `metadata`: `ticker`, `date` (of the *source information*),
`source_type`, `confidence` (0–1, required), `verified`, `source_url` / `accession`, and optionally
`researcher_session` (the tool fills its default), `tier` (defaults by source type), `as_of`, `period`,
`entity_ids`, `chunk_type`, `chunk_key`, `supersedes_id`, `ttl_days`, `corpus`.

* A statement (`source_type` `financial_statement` / `xbrl_companyfacts`) must be a **JSON object**
  and is stored structurally, not embedded.
* `chunk_key` is the passage's identity across filings; a later write with the same key from a
  different filing **supersedes** the earlier record instead of coexisting with it.

## Output (`StoreOutcome`)

`record_id`, `status` ∈ `created` / `updated` / `skipped` / `queued`, `reason`, `superseded_ids`,
`near_duplicate_of`, `similarity`. `updated` covers an exact duplicate upgraded to verified, a
near-duplicate (cosine ≥ 0.95) refreshed in place, and an in-place re-chunk. `queued` is returned as
`partial`: the store was unavailable and the write waits in the queue.

## Errors

`SchemaValidationError` (empty content, no session, no URL / accession for a filing, unknown
`supersedes_id`, non-JSON statement) and `EmbedderMismatchError`.
