# Long-term memory service

`memory/service.py` (P19; PRD §24; Blueprint §7; MEM-002). The layer the planner, executor and graph call. It sits over `SemanticMemory` ([memory_semantic.md](memory_semantic.md): store, write policy, recall pipeline) and adds research-run semantics: recall for a plan, memory instead of an external call, incremental write with a verification upgrade, and AB-4 accounting. The short-term session ([memory_short_term.md](memory_short_term.md)) hands its evidence to this layer at write-back.

```text
planner ──recall_for_plan(profile)────────────┐
executor ─recall_before_call(tool, args)──────┤   LongTermMemory ──► SemanticMemory ──► Chroma / SQLite
verification ─finalize_session(claims)────────┤        │                (P15)
context manager ─write_back(snapshot)─────────┘        └──► SubstitutionLedger  (AB-4)
```

## Files

| File | Role |
|---|---|
| `memory/service.py` | `LongTermMemory`: the four operations and the contamination re-check |
| `memory/recall_policy.py` + `config/recall.yaml` | plan topics, substitutable tools and their argument-to-filter rules, confidence floor, source type to `ttl.yaml` cache class |
| `memory/evidence_records.py` | `Evidence` to a store call; the write-side entity guard |
| `memory/recall_convert.py` | recalled record to `MemoryHit` and to `Evidence` that cites the original source |
| `memory/recall_counters.py`, `memory/recall_models.py` | `SubstitutionLedger`, `LedgerSnapshot` (AB-4), result models |
| `memory/semantic.py` | gained `verify_records` (per-record confidence, both stores) and a `policy` property |

`memory/recall.py` still holds P15's `Recaller` (the pipeline); the service is a separate module so P15's tools and tests are untouched (ADR-067).

## 1. Recall for a plan

`recall_for_plan(profile, query=None) -> list[MemoryHit]` (and `plan_recall` for the version that also reports what was skipped).

* One search per **company x topic x period**. The company is a hard `ticker` filter, so a comparison never mixes companies; a record that comes back tagged with another ticker is dropped and counted (`contamination_blocked`).
* Topics: the user's own words, then one per `metric_focus`, then the generic topics for the query type (`config/recall.yaml`), capped per entity.
* Periods: each `profile.periods` label is a `fiscal_label` filter. If a period is not held, P15's relax chain shows other periods and the report says so (`nothing held for FY2025; showing other periods`); the hit's `fiscal_label` says which period it is.
* Entities that are not companies with a ticker (a segment, a sector) are skipped and named: a record cannot be checked against a tag they do not have.
* An unreadable store gives no hits and a note, not a failed run.
* `MemoryHit` now carries the original source (`source_url`, `accession`, `source_type`, `fiscal_label`), `researcher_session`, `verified` and `effective_confidence` (stored confidence decayed by the **document's** age, PRD §24).

Plan recall does **not** count towards AB-4: a hit shown to the planner has not replaced anything.

## 2. Memory instead of an external call

`recall_before_call(tool, args, step_id=None) -> Substitution | None`; `lookup_before_call` returns the same with the reason when it is `None`.

Memory stands in only for tools it can answer exactly (`config/recall.yaml`):

| Tool | When | Needs |
|---|---|---|
| `sec_filing_search` | 10-K only, with `year` and `section` stated | a passage for that fiscal year whose chunk key names the section (`item_1a` ...) |
| `earnings_transcript` | `quarter` and `year` stated | at least 3 passages of that call (one stray passage is not the call) |
| `company_profile` | always | one stored profile |

Not substituted, by design: `financial_data_api` (memory cannot show it holds every period asked for), `web_search` / `news_sentiment` (query-shaped, not entity-keyed), `peer_comparison` (a derived matrix), and the local tools.

**Freshness.** A record may replace a call only if it is no older than the result the cache would have reused: its age *since it was written* against the tool's lifetime in `config/ttl.yaml` (10-K 30 d, transcript 90 d, profile 7 d, news 6 h ...). This is separate from the record's retention lifetime in `config/memory.yaml` (news hard-stale after 7 d, filings 365 d), which says whether it is current evidence at all. A source type with no mapping, or one `ttl.yaml` sets to `null`, is never substitutable; a mapping to a cache class that does not exist fails at load.

**Confidence.** The stored confidence is decayed by the age of the *reading* (when written) with the record's half-life (`memory.yaml`), and must stay at least 0.70. The decay at planning time uses the document date instead; the two answer different questions (ADR-067).

**Every hit is checked again** in the service (ticker, source type, period, section key, freshness, confidence), independently of the filter pushed into the store, so a store that ignored the filter still cannot contaminate a substitute.

**What comes back** is `Substitution`: `evidence` (one `Evidence` per passage, `source.doc_type`/`url`/`accession` those of the **original** source, `source.tool="vector_db_search"`, `retrieved_at` the first fetch), the same passages as `MemoryHit` with `satisfied_step` set, the lifetime and the age of the oldest passage, and disclosures (answered from memory, not a live call; unverified passages). When the answer is `None` the reason is one of `tool_not_substitutable`, `arguments_not_specific`, `no_entity`, `doc_type_not_held`, `section_not_held`, `only_other_scope`, `stale`, `too_little`, and each is counted.

## 3. Write, verify, finalize

* `write_incremental(evidence) -> WriteReport`: each `Evidence` is stored **unverified**, with `confidence = min(extraction_confidence, tier ceiling)` (tier 4 news is never above 0.70), `researcher_session` set, and the entity as a ticker tag. Refused, counted and reported per item: no entity tag, an entity that is not a ticker (a CIK is resolved through the injected map or refused), evidence recalled from memory (re-recording it would refresh a stale record's age), a report or memory record, text claiming a statement source, empty or oversized content, a `supersedes` target the store does not hold.
* Numeric evidence from a statement source (`financial_statement`, `xbrl_companyfacts`) goes to the structured store as JSON; other numbers become a one-line prose record. The chunk key is `ticker|metric|period|scope|origin` (the accession is deliberately not in it), so a later filing with a different accession **supersedes** the older figure, which stays in the store, flagged, and drops out of recall. `Evidence.supersedes` (an evidence id of this session) becomes an explicit supersede of the record it produced. Identical content is deduplicated by P15's hash and cosine rules.
* `finalize_session(verified_claims) -> FinalizeReport`: records behind the claims the verification pass **accepted** become `verified=True`, with the lowest confidence of the claims that cite them. Only evidence this session wrote is upgraded; other ids are reported as unmatched. An already verified record is never changed. `verified_claims_from(claims, results)` builds the input and keeps `VERIFIED` verdicts only (a corrected, downgraded or removed claim is not verified).
* `write_back(snapshot)` is the P18 hook: `context.add_write_back("semantic", ltm.write_back)` records the session's evidence incrementally at session end.

`researcher_session` is the run's identity. A later session recalls the records like any others and sees which session wrote them.

## 4. AB-4 accounting

`SubstitutionLedger` (`ltm.ledger`, `ltm.note_external_call(tool)`). AB-4 is **memory hits divided by external API calls** (ERROR_LOG E1: a division, not a product):

* numerator: external calls memory replaced, counted once per call however many passages answered it - incremented when a `Substitution` is handed out, taken back by `decline()` if the call is made anyway;
* denominator: external calls actually made, fed by the executor through `note_external_call`;
* `ab4` is `None` when no external call was made: undefined is not a score.

`LedgerSnapshot` also carries the calls avoided per tool, the miss reasons, the distinct records used, the contamination blocks and the rejected writes per reason. Nothing is estimated or defaulted.

## 5. Entity guard

Both directions: **write** refuses evidence without a ticker tag; **recall** filters on the ticker (never relaxed, P15), then re-checks every returned record's tag, drops and counts mismatches. Plan recall searches each company separately. Documents that merely *mention* another company are not detected: the tag is the document's subject, not its vocabulary (TD-103).

## Limits

See TD-101 to TD-105: the numbers in `recall.yaml` are policy defaults; the similarity floor against a real embedder for the substitution queries is unmeasured; the ledger is not yet fed by an executor (P24); nothing constructs the service in a run (P23/P24).
