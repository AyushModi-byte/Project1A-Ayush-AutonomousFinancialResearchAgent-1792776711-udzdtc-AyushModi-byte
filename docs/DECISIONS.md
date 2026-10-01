# Architecture Decision Records

Record every important decision here. Do not change an accepted decision without a new ADR that supersedes it.

## ADR-001 — Agent pattern: hybrid Plan-and-Execute + bounded ReAct
- **Context:** Source permits ReAct, P&E or hybrid; must satisfy AB-1/AB-2/AB-3 and Challenges 5/8.
- **Options considered:** Pure ReAct; pure P&E; hybrid
- **Selected option:** Hybrid
- **Reason:** Coverage and tool economy from planning; adaptivity and failure handling from micro-loops; replan node fixes P&E rigidity (source A1.4).
- **Trade-offs:** More components than either pure pattern
- **Consequences:** Planner, executor, replan router, gap checker required
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-002 — LLM: provider-agnostic wrapper with free-tier providers
- **Context:** User constraint: good and free. Free quotas/models change often.
- **Options considered:** Single provider; wrapper with ≥2 providers
- **Selected option:** Wrapper; concrete default chosen in P02 after live verification
- **Reason:** Avoids lock-in; survives quota/model churn
- **Trade-offs:** Extra abstraction; per-provider quirks
- **Consequences:** Model routing by task class; recorded-output tests
- **Date:** (set on acceptance)
- **Status:** Proposed (finalize P02)

## ADR-003 — Vector DB: Chroma persistent local
- **Context:** Free tiers only; source recommends Chroma for development.
- **Options considered:** Chroma; Qdrant; Pinecone; Weaviate
- **Selected option:** Chroma behind VectorStore interface
- **Reason:** Zero cost/setup; interface allows migration
- **Trade-offs:** Single-node; limited ops features
- **Consequences:** Adapters possible later (OPT)
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-004 — Embeddings, re-ranker, sentiment run locally
- **Context:** No paid API budget; avoid quota coupling.
- **Options considered:** Hosted embeddings; local sentence-transformers
- **Selected option:** Local (model chosen by P15 benchmark); dimension read at runtime
- **Reason:** Free, deterministic, offline-testable
- **Trade-offs:** CPU latency; model download size
- **Consequences:** Embedder interface keeps swap open
- **Date:** (set on acceptance)
- **Status:** Accepted (model TBD P15)

## ADR-005 — SQLite for checkpoints, budgets, cache, episodic store
- **Context:** Simple, embedded, free; multi-process safe with WAL.
- **Options considered:** SQLite; Postgres; files
- **Selected option:** SQLite
- **Reason:** Zero-ops
- **Trade-offs:** Scale limits
- **Consequences:** Swap to Postgres via interfaces later
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-006 — Free-tier budget governor with persisted quotas
- **Context:** Free quotas are the main operational risk.
- **Options considered:** Ad hoc counters; governor
- **Selected option:** Central governor + cache + cassettes for dev
- **Reason:** Prevents surprise exhaustion; supports degrade decisions
- **Trade-offs:** Complexity
- **Consequences:** All external calls pass governor
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-007 — Tool-call budgeting: logical calls vs attempts
- **Context:** Source caps at 20 tool calls per task, but multi-company and failure-heavy tasks (C4, C5, C7, C8) need more, and retries would consume the cap.
- **Options considered:** Flat cap incl. retries; logical cap + separate attempt budget; unlimited
- **Selected option:** Per-report-type logical-call caps (default 20 for single-company brief; higher documented values for C4/C5/C8) with separate attempt budget; classification RECOMMENDED
- **Reason:** Preserves the source's intent (bounded, efficient) without making hard challenges impossible
- **Trade-offs:** Deviation from literal source text (disclosed)
- **Consequences:** Budgets in config; trace shows both counters
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-008 — Deterministic-first verification
- **Context:** LLM verification alone can hallucinate agreement.
- **Options considered:** LLM-only; deterministic-first
- **Selected option:** Deterministic numeric/citation/entity checks, then LLM entailment (never overriding a numeric mismatch)
- **Reason:** Reliability for FA metrics
- **Trade-offs:** More code
- **Consequences:** Verifier pipeline order fixed
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-009 — Source-tier order and weights are configuration
- **Context:** Tier ordering in source text is subject to Error Audit.
- **Options considered:** Hardcode; config
- **Selected option:** `config/source_tiers.yaml`, default set after audit
- **Reason:** Correctable without code change
- **Trade-offs:** –
- **Consequences:** Synthesis reads config only
- **Date:** (set on acceptance)
- **Status:** Proposed (finalize P03/P27)

## ADR-010 — Dependency versions and LangGraph/LangChain API surface
- **Context:** Source pins are minimums and samples may not match current APIs.
- **Options considered:** Copy source pins; check current stable
- **Selected option:** Chosen in P01 after checking current releases
- **Reason:** Avoids stale APIs
- **Trade-offs:** –
- **Consequences:** Record versions here
- **Date:** (set on acceptance)
- **Status:** Pending P01

## ADR-011 — Error Audit corrections applied to design
- **Context:** Seven deliberate errors in source.
- **Options considered:** –
- **Selected option:** Filled by P03 with each correction and guard
- **Reason:** Prevents propagation
- **Trade-offs:** –
- **Consequences:** Links to ERROR_LOG.md
- **Date:** (set on acceptance)
- **Status:** Pending P03

## ADR-012 — Tool unlock progression vs challenge tool lists
- **Context:** Source B4.4 unlocks tools after challenges, while earlier challenge lists already expect them.
- **Options considered:** Enforce unlocks always; ignore unlocks; configurable
- **Selected option:** Manifest supports `unlock_after`; default challenge runs enable all tools; `--progression` mode demonstrates unlocks
- **Reason:** Satisfies dynamic-registry requirement without blocking challenges
- **Trade-offs:** Two run modes
- **Consequences:** Tested in P50
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR template
ADR ID · Decision · Context · Options considered · Selected option · Reason · Trade-offs · Consequences · Date · Status
