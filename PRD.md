# Product Requirements Document
# ARA-1 — Autonomous Financial Research Agent

Version 1.0 · Source of truth: ZeTheta Project 1A document ("Agentic AI – Autonomous Financial Research Agent with Multi-Source Synthesis"). Change classification used throughout: **[REQ]** REQUIRED BY PROJECT · **[REC]** RECOMMENDED IMPLEMENTATION · **[OPT]** OPTIONAL IMPROVEMENT. No project requirement is changed silently.

> **Notice.** The project specification contains seven deliberate errors that must be independently verified during implementation (Error Audit, Prompt 03, output `ERROR_LOG.md`). Definitions in this PRD are written to be safe against them; anything derived from the source text that is *numeric, dated, formulaic or an API/spec claim* is treated as UNVERIFIED until logged as verified.

---
## 1. Executive Summary
ARA-1 replicates a junior financial analyst: it receives a research query, disambiguates it, plans research, gathers evidence from SEC EDGAR, structured financial data, earnings transcripts, news/web search and its own memory, synthesizes conflicting evidence with a source-reliability hierarchy, verifies every numerical claim, and produces a professional cited report — without step-by-step human guidance. It must use a ReAct/Plan-and-Execute loop, a registry of ≥10 tools (12 specified), a three-layer memory (short-term, vector semantic, episodic), comprehensive error handling with fallback chains, and a 20+ metric evaluation framework, validated on 8 progressive challenges. Targets from the source: tool efficiency ≥70%, hallucination target 0 (source executive summary quotes <2% as a floor), error recovery ≥90%.

## 2. Product Vision
A trustworthy, auditable research engine whose every claim traces to a retrieved source, whose failures are disclosed rather than hidden, and whose behaviour improves across sessions via memory. Architecture must extend toward multi-agent operation (source C5.3).

## 3. Problem Statement
Junior-analyst research is repetitive, slow and error-prone. Naive LLM agents hallucinate figures, over-rely on web search, skip failed tools silently, overflow context, and forget prior work (source Case Study 3). ARA-1 is designed against each of those five failure modes.

## 4. Goals
G1 Autonomous plan→gather→synthesize→verify→report. G2 Zero untraceable claims. G3 Real integrations (free tiers) with resilient fallbacks. G4 Measurable quality: all 22 source metrics implemented. G5 Full observability (trace gallery of 5–8 annotated traces). G6 All 8 challenges executed with committed artifacts. G7 Complete documentation and error audit.

## 5. Non-Goals
Investment advice/recommendations/price targets; real-time trading; paid data licences; full multi-agent system (only extensibility); OCR/Indian-market tooling beyond extensibility hooks and fiscal-year handling [REC: design for it, don't build it].

## 6. Target Users
Portfolio managers, risk officers, client-relationship managers (source B4.1 stakeholders); evaluators (Research Quality Board: accuracy 40%, insight 35%, systems 25%); the student-engineer defending the code in a viva.

## 7. Core User Experience
CLI (`ara research "<query>" --urgency standard --format full_report`) and Python API. Input: query, stakeholder, urgency (standard 4h / urgent 1h / critical 30m SLA), output format (full_report | executive_brief | data_table | risk_alert). Output: markdown report + JSON trace + metrics. If clarification is essential the CLI asks once; otherwise it proceeds with disclosed assumptions. [REQ]

## 8. System Capabilities
Query analysis & disambiguation · hybrid planning · 12-tool registry with dynamic unlock (no code change) · 3-layer memory · evidence store + normalization · conflict detection/resolution · triangulation · sentiment–fact alignment · narrative threading · calculation engine · fact verification · report generation · retries/fallbacks/circuit breaker/degradation · tracing · evaluation · benchmark · failure injection.

## 9. Functional Requirements (summary; full IDs in §Traceability)
FR-001 autonomous planning · FR-002 query classification · FR-003 disambiguation · FR-004 hybrid loop · FR-005 replanning · FR-006 templated report · FR-007 urgency/format adaptation · FR-008 dynamic tool unlock · FR-009 private/IPO/insufficient-history edge cases · FR-010 rate-of-change flag · FR-011 multi-fiscal-year date logic · FR-012 tool-call budget · FR-020 fact verification · FR-021 citation verification.

## 10. Non-Functional Requirements
NFR-001 latency <5 min single-company (source AB-5) · NFR-002 tool efficiency ≥70% · NFR-003 hallucination 0 target · NFR-004 free-tier budget compliance · NFR-005 5 concurrent tasks stable · NFR-006 deterministic offline test-suite <5 min · NFR-007 no secrets in logs/repo · NFR-008 files ≤400 lines.

## 11. Agent Architecture
**Decision: Hybrid Plan-and-Execute + bounded ReAct micro-loops** [REC; source permits "ReAct, Plan-and-Execute, or hybrid"]. Comparison in `ARCHITECTURE_BLUEPRINT.md §1`. Rationale: planning gives inspectability, tool-call economy (AB-1) and coverage (AB-3); bounded ReAct inside each step gives adaptivity for failures/unexpected data; replan node handles restatements/segment changes (source A1.4 weakness).

## 12. LangGraph Architecture
StateGraph nodes: `intake → query_analyzer → disambiguator → memory_recall → planner → executor(ReAct micro-loop) ⇄ tool_runner → evidence_normalizer → gap_checker → (replan | synthesizer) → verifier → (correct → verifier | reporter) → evaluator → memory_writer → END`. Conditional edges: clarification needed, replan needed, budget/circuit exhausted → degrade, verification failures → correct loop (max 2). Checkpointer: SQLite. Interrupt: `clarification` only. Detailed in blueprint §2.

## 13. State Model
`ResearchState` (Pydantic + TypedDict reducers) with 40+ fields incl. query, query_profile, entities, ambiguity, assumptions, plan, current_step, memory_hits, tool_calls, tool_attempts, evidence, conflicts, resolutions, narrative_threads, calculations, draft_report, claims, verification_results, final_report, degradation_notes, errors, budgets, metrics, trace_id, token_usage, latency. Full table in blueprint §3.

## 14. Query Analysis
Classify: `query_type` (company_profile, earnings, risk, comparison, contradiction_investigation, ambiguous_market, memory_synthesis, full_report), complexity (1–5), entities (companies, tickers, segments, sectors, periods), timeframe (with fiscal-year convention), ambiguity score (0–1), missing dimensions, urgency, requested format. LLM structured output validated by Pydantic; ticker resolution via SEC company-tickers file (real data), never LLM guess. [REQ FR-002]

## 15. Query Disambiguation
Pipeline: detect ambiguity → enumerate interpretations with probabilities → identify missing dimensions (entity set, geography, time window, metric focus, audience) → decide: **ask** iff (ambiguity ≥ 0.75 AND cheapest interpretations diverge in tool plan) else **assume**. Assumptions recorded in state, rendered in report §"Scope & Assumptions", and logged. Worked case "What is happening with the banks?": default assumption set = US large-cap banks (JPM, BAC, C, WFC, GS, MS), last 2 completed quarters + last 30 days news, focus = earnings/credit quality/regulatory/rates; alternatives disclosed (regional banks, global banks, crypto/bank runs). Edge cases: private company (no SEC filings → disclose, use web/news only, lower confidence tier), new IPO (S-1/424B + short history flag, no 3-year trend, CO-3 exemption noted), rapidly changing events (temporal-sensitivity flag + as-of timestamps), incomplete API results (partial-data disclosure). Historical-context disambiguation uses verified dates only (see Error Audit). [REQ FR-003, FR-009, FR-010]

## 16. Planning Architecture
Planner emits a `ResearchPlan`: ordered steps {id, objective, tool_candidates (primary+fallbacks), expected_output, depends_on, success_criteria, priority, est_calls}. Inputs: query_profile, assumptions, memory_hits, episodic strategy hints, tool availability/circuit state, budget. Plans are validated (DAG, tool existence, budget fit, coverage vs template sections) before execution. Plans record why memory can substitute an external call. [REQ FR-001, AB-3]

## 17. ReAct / Plan-and-Execute Execution Model
Executor runs each step as a bounded ReAct loop (max 3 thought-action-observation iterations/step). Thought is a short structured rationale (need, chosen tool, alternatives rejected, expected output) — logged as decision record (source C5.4). Loop guards: identical (tool, args-hash) repeat blocked (circular-reasoning guard); premature-termination guard requires coverage checklist satisfied or explicit disclosed gap; global caps on steps and calls. [REQ]

## 18. Tool Registry
Central `ToolRegistry`: metadata, JSON-Schema validation, provider-format adapters (OpenAI-function format per source + Anthropic `input_schema` + LangChain `StructuredTool`), execution routing, auth check, rate limit, cache, retry, fallback chain, circuit breaker hooks, usage accounting, dynamic enable/disable via YAML manifest (`tools/manifest.yaml`) so capabilities unlock without code changes (source B4.4). Tools supplied as data-driven `unlock_after` rules. [REQ TOOL-013, FR-008]

## 19. Tool Specifications
Twelve tools, full per-tool specs in blueprint §6: `sec_filing_search`, `web_search`, `earnings_transcript`, `financial_data_api`, `news_sentiment`, `vector_db_search`, `vector_db_store`, `company_profile`, `peer_comparison`, `report_generator`, `fact_checker`, `calculation_engine`. Input/output schemas from source A2.2 are the baseline; extra optional fields allowed, required fields never removed.

## 20. Tool Selection Logic
Ordered heuristics injected to planner/executor: (1) memory first when a fresh verified record exists (TTL by source type); (2) structured over unstructured (financial_data_api/sec over web_search); (3) right granularity (full statements not single ratios); (4) verify critical numerics with an independent source; (5) cost/rate aware ordering (scarce free-tier tools last, cache first); (6) episodic hints reorder steps. Anti-patterns from the source (redundant calls, wrong granularity, missing verification, ignoring memory, web over-reliance) become automated trace lint rules. [REQ]

## 21. Tool Execution Layer
Pipeline per call: validate args → memory/cache lookup → circuit check → budget check → rate-limit acquire → timeout-wrapped execute → parse/validate output schema → record `ToolResult` (status, data, provenance, latency, attempt log) → emit trace span. Provenance object is mandatory (source URL/accession, retrieved_at, as_of, tier, raw_hash). [REQ]

## 22. Three-Layer Memory Architecture
Distinct stores, distinct semantics: short-term (session working set), long-term semantic (vector DB of verified findings/documents), episodic (process experience: strategies, tool outcomes, error/recovery patterns). Episodic ≠ semantic: semantic answers "what do we know about X"; episodic answers "how did we successfully research things like this, and what broke". Different keys (query-type/strategy signatures vs. content embeddings), different retention, different consumers (planner vs. evidence layer). [REQ MEM-001..003]

## 23. Short-Term Memory
Context manager keeps: query, assumptions, plan, rolling summary of completed steps, evidence digest (top facts with IDs), pinned findings. Triggers progressive summarization at 60% of model context budget; tool outputs chunked and stored in evidence store with only digests in prompt; token budgeting per source doc (40% primary data / 30% supporting evidence / 20% prompt+tools / 10% generation, treated as configurable defaults). Discarded at session end after episodic/semantic write-back. [REQ MEM-001]

## 24. Long-Term Semantic Memory
Chroma persistent collection. Record schema per source A3.3: id, content, embedding, ticker, source_type, date, confidence, researcher_session, verified; plus [REC] fields: as_of, period, fiscal_convention, tier, source_url/accession, content_hash, entity_ids, chunk_type, supersedes_id, ttl_expires_at, created_at. Write policy: only verified or explicitly-confidence-tagged findings, deduped by content_hash + near-duplicate cosine>0.95 (update, don't duplicate; older marked superseded on restatement). Retrieval: metadata-filter first (ticker, source_type, date), then vector search, then re-rank (recency × tier × similarity), confidence-decayed by age. Structured financial statements stored as JSON records retrieved by metadata, not embedded (source chunking rule). Post-Challenge-7 unlock: import 500 industry research summaries corpus [REQ B4.4] — see Prompt 48 for legitimate sourcing (generated from real public filings/news by the agent itself, labelled `corpus=seed`; never fabricated).

## 25. Episodic Memory
SQLite store of `Episode`: {episode_id, session_id, query_signature (type, entities-kind, complexity), plan_summary, tool_sequence, outcomes per tool (success/fail/fallback), errors + recovery, metrics (AB-1, AB-2, latency, tokens), quality_score, lessons[]}. Retrieval: similarity over query_signature embeddings + exact filters; output = strategy hints (e.g., "transcript early for forward-looking queries"). Updated by post-run reflection with evidence-backed lessons only. [REQ MEM-003]

## 26. RAG Architecture
Six stages per source A8: query transformation (3–5 sub-queries) → multi-source retrieval → relevance filtering/re-ranking → context assembly → grounded generation → post-generation verification. Adaptive retrieval by query type; HyDE optional for memory search [OPT]; iterative RAG through gap_checker loop [REC]. Failure modes A8.4 each map to an automated guard (see §55).

## 27. Retrieval Pipeline
Dispatch in parallel (bounded) to memory, EDGAR, financial data, news/web, transcripts; normalize each to `Evidence` records; dedupe; re-rank with a free local cross-encoder (sentence-transformers) [REC] with financial-term expansion; threshold filter; diversity enforcement across source types; recency ordering; token budgeting.

## 28. Chunking Strategy [REQ]
SEC filings: by Item/section (Risk Factors, MD&A, Financial Statements) then per risk factor/topic. Transcripts: per speaker turn; each Q&A pair one chunk. News: paragraph chunks each prefixed with headline + first paragraph. Financial statements: structured JSON, metadata-filtered. Implemented as pluggable chunkers with golden tests.

## 29. Embeddings
Free local model default (`BAAI/bge-small-en-v1.5` or `sentence-transformers/all-MiniLM-L6-v2`; final choice benchmarked in Prompt 15 on financial retrieval set). Provider-agnostic `Embedder` interface; embedding dimension read from the model at runtime and stored in collection metadata (never hardcoded). Hosted embeddings [OPT] behind the same interface.

## 30. Vector Database
Chroma (persistent, local, free) as primary [REQ-compatible; source recommends Chroma for dev]. `VectorStore` interface allows Qdrant/Pinecone/Weaviate adapters [OPT]. Collections: `findings`, `documents`, `episodes_index`. Migration/export script.

## 31. Metadata Schema
See §24; enforced by Pydantic `MemoryRecord`; filter keys indexed; ISO-8601 UTC datetimes; fiscal period canonical form `FY2024Q3` + convention field.

## 32. Evidence Model
`Evidence`: {evidence_id, claim_kind (numeric|textual|sentiment|event), entity_id, metric (canonical), value + unit + scale + currency, period {start,end,fiscal_label,convention}, as_of, filing_date, source {tool, doc_type, tier, url|accession, retrieved_at, raw_hash, snippet, char_span}, extraction_confidence, restated_flag, supersedes}. Every report claim references ≥1 evidence_id. [REQ]

## 33. Multi-Source Synthesis
Stages: normalize (entity, temporal, unit, metric) → group by (entity, metric, period) → detect conflicts → classify cause (temporal, restatement, scope/definition, unit, true disagreement) → resolve → triangulate → align sentiment vs facts → thread narratives → propagate uncertainty → emit `SynthesisBundle`. Never average conflicting financial data. Full algorithm + worked examples in blueprint §8.

## 34. Source Reliability Hierarchy
Configurable weights in `config/source_tiers.yaml`. Source text lists five tiers but **inverts its own last two** (it ranks anonymous social media above edited journalism, contradicting its own descriptions of both). The Error Audit confirmed this as error **E2** (`ERROR_LOG.md`, 2026-10-01) and the ordering is now signed off, not provisional: **T1** SEC filings (10-K audited; 10-Q reviewed/unaudited → weight slightly below 10-K) → **T2** structured financial APIs → **T3** earnings-call transcripts/press releases (management, spin-prone) → **T4** major news outlets (editorial oversight) → **T5** social/forums (unverified, manipulable; never a sole source for a numeric claim). Resolution never uses tier alone when temporal/restatement analysis explains a difference. [REQ SYN-001; ordering audited and accepted per ADR-009]

## 35. Conflict Detection
Two evidence records conflict when same (entity, metric, period-normalized) and relative difference > tolerance (default 1% for statement-derived figures, 5% flag threshold per source A4.3 for cross-source verification) after unit/scale normalization; textual/sentiment conflicts detected by stance classification. Missing-period pairs are *not* conflicts.

## 36. Temporal Reasoning
Canonical period model supporting calendar year, April–March, October–September and 52/53-week fiscal years; conversion between fiscal and calendar labels; as-of vs period-of-record distinction; staleness scoring against configurable TTLs; "recent events" windows.

## 37. Restatement Detection
If a later filing (10-K/A, subsequent 10-K/10-Q comparative columns, 8-K Item 4.02) reports a different value for an earlier period, mark old evidence `superseded_by`, prefer latest as-reported-in-latest-filing for that period, and disclose "restated". Comparative columns in EDGAR XBRL facts (multiple `filed` dates per period) are the primary machine signal.

## 38. Conflict Resolution [REQ SYN-002]
Six-step protocol from source A6.3 implemented verbatim as ordered rules: identify → assess tiers → check temporal differences → look for restatements → apply highest-tier rule → document. Extended with scope/definition check (GAAP vs non-GAAP, segment vs consolidated) and unit check before tier rule. Output `Resolution` {method, chosen_evidence, rejected_evidence, rationale, residual_uncertainty, disclosure_text}.

## 39. Quantitative Triangulation
For each critical metric seek ≥3 independent sources where feasible (independence = different originating dataset, not different mirrors of Yahoo/FMP). 2-of-3 agreement within tolerance → HIGH confidence; all disagree → report range + probable reasons; <2 sources → single-source flag and confidence cap.

## 40. Sentiment–Fact Alignment
Compute sentiment score per source group (news, transcript tone) and factual trend direction (growth, margins, guidance delta). Divergence beyond threshold emits an `Insight` of type `sentiment_fact_divergence` with evidence links.

## 41. Narrative Threading
Thread = thesis + ordered evidence from ≥2 source types + counter-evidence + confidence. Chronological or thematic; each thread cites evidence IDs; feeds AD-1/AD-2 metrics.

## 42. Financial Calculation Engine
Deterministic Python (Decimal-safe) — LLM never does arithmetic. Operations: growth (YoY, QoQ, CAGR), margins, ROE, ROA, ROIC, EBITDA/margin, FCF (OCF − CapEx), leverage, coverage, P/E, EV/EBITDA, DCF (explicit assumptions, sensitivity table), efficiency ratio, basis-point deltas, statistical summaries, peer rankings. Returns result + formula + inputs + intermediate steps + evidence IDs + units. Formulas verified against standard definitions (Error Audit input). [REQ TOOL-012]

## 43. Fact Verification
Pipeline in blueprint §10: claim extraction → classification → source mapping → numerical verification → citation verification → temporal → entity → contradiction → confidence → correct/remove → final. A dedicated verifier pass (separate LLM call + deterministic checks). Deterministic checks first (number found in evidence within tolerance/unit/period), LLM entailment second. [REQ]

## 44. Report Generation
Templates per query type/format. Full report sections: Executive Summary; Scope & Assumptions; Company Overview; Financial Analysis; Key Developments; Risk Assessment; Competitive Position; Cross-Source Findings; Quantitative Analysis; Outlook/Scenario Analysis (labelled INTERPRETATION, no recommendations); Research Methodology; Data Limitations; Sources; Confidence & Verification Notes. Statement tagging: FACT/CALCULATION/INTERPRETATION/UNCERTAINTY. Charts/tables where appropriate (matplotlib PNG or markdown tables). Page-length targets per challenge (profile 3–5, earnings 5–7, risk 8–10, comparison 10–12, contradiction 8–10, ambiguous 5–7, sector 10–15, full 15–20). [REQ]

## 45. Citation Architecture
Inline `[E12]` markers → bibliography with source type, title, date, URL/accession, retrieved_at, tier. Citation verifier checks: evidence exists in run's evidence store, URL/accession was actually retrieved (no invented citations), snippet/number supports claim. Live-link reachability check optional (HEAD, cached).

## 46. Error Handling
Taxonomy from source A4.2 (tool, reasoning, data-quality errors) implemented as typed exceptions + `ErrorClass` enum; each class has detection, recovery, fallback, confidence impact, logging, disclosure, test (matrix in blueprint §9).

## 47. Retry System
tenacity-based wrapper, policy per tool, only for transient classes (timeouts, 429, 5xx, connection). Not for auth/validation/permanent 4xx.

## 48. Exponential Backoff
Initial delay 1s, ×2 each attempt, max 5 retries (source A4.3) [REQ]; `Retry-After` header honoured when larger; cap configurable.

## 49. Jitter
Additive uniform random 0–500 ms (source A4.3) [REQ]; RNG injectable for deterministic tests.

## 50. Timeout Handling
Per-tool connect/read timeouts (defaults: search 15s, financial 20s, EDGAR filing 45s, LLM 90s); global per-task deadline derived from urgency SLA; timeouts classified transient.

## 51. Rate-Limit Handling
Token-bucket per provider honouring documented limits (EDGAR ≤10 req/s with mandatory descriptive User-Agent [REQ]; free-tier daily/monthly quotas tracked persistently in SQLite budget governor); 429 → backoff; quota exhausted → skip to fallback without burning retries.

## 52. Fallback Chains [REQ ERR-002: ≥2 fallbacks per primary tool]
Defined in `config/fallbacks.yaml`; e.g. financial data: FMP → SEC XBRL companyfacts → yfinance → web summary → memory. Each fallback lowers confidence by configured penalty and is disclosed.

## 53. Circuit Breaker
Per-tool CLOSED/OPEN/HALF-OPEN; open after N consecutive failures (default 3) or failure rate >50% over window; cooldown then single probe. Prevents one tool exhausting retry budget. [REQ ERR-003]

## 54. Graceful Degradation
Per source A4.3: state which sections incomplete and why; use best available info; suggest user actions for missing data; never fabricate. Report gets Data Limitations section, section-level completeness flags, confidence downgrades. [REQ ERR-004]

## 55. Hallucination Prevention
Grounded generation rules; claim-to-evidence enforcement; deterministic numeric verification; citation verification; entity/ticker validation against SEC ticker table; cross-company contamination filter by entity tag; temporal tag enforcement; refusal to state unsupported claims (removal, not softening).

## 56. Circular Reasoning Prevention
(tool, canonical-args) hash set per session; repeated call returns cached prior result + `duplicate_call` trace event; two blocked repeats trigger replan.

## 57. Premature Termination Prevention
Coverage checklist derived from template + plan success criteria; synthesizer refuses to start until each section is `satisfied` or `gap_disclosed`; self-reflection pass (source A7.2) may trigger extra research within budget.

## 58. Observability
OpenTelemetry-style spans exported to JSONL; every decision logged (source C5.4): reasoning, chosen tool vs alternatives, expected output; confidence per claim; disagreement tracking; performance attribution per component.

## 59. Structured Logging
`structlog` JSON; fields: ts, level, trace_id, span_id, component, event, attrs; secret-redaction processor tested with canary secrets.

## 60. Trace Architecture
Trace = ordered spans (`query`, `analysis`, `plan`, `step`, `thought`, `tool_call`, `attempt`, `fallback`, `memory_read/write`, `evidence`, `conflict`, `resolution`, `verification`, `report`, `metrics`) with parent links; schema in blueprint §12 supports rendering annotated Trace Gallery.

## 61. Evaluation Framework
Automated metrics + LLM-as-judge + benchmark comparison + RQB-style weighted scoring (accuracy 40 / insight 35 / systems 25) + per-challenge scoring matrix (source B3, total 700) + badges (B3.2).

## 62. Complete Evaluation Metrics (22 in source)
| ID | Metric | Kind | Target (source) |
|---|---|---|---|
| FA-1 | Numerical Accuracy Rate | Auto | >98% |
| FA-2 | Citation Accuracy | Auto (+live check) | 100% |
| FA-3 | Temporal Accuracy | Auto+Judge | 100% |
| FA-4 | Entity Accuracy | Auto | 100% |
| FA-5 | Hallucination Rate (untraceable claims) | Auto | 0 |
| CO-1 | Section Coverage | Auto | 100% |
| CO-2 | Data Source Diversity | Auto | ≥4 types |
| CO-3 | Temporal Coverage | Auto | ≥3 years |
| CO-4 | Risk Factor Coverage vs 10-K | Auto+Judge | ≥80% |
| AD-1 | Insight Density | Judge | ≥3/page |
| AD-2 | Cross-Source Synthesis count | Auto (thread/evidence link count) | ≥5/report |
| AD-3 | Quantitative Reasoning (original calcs) | Auto (calc tool records in report) | ≥10 |
| AD-4 | Forward-Looking sections | Auto+Judge | ≥2 |
| CS-1 | Logical Flow | Judge | rubric 1–5 |
| CS-2 | Internal Consistency | Auto+Judge | 0 contradictions |
| CS-3 | Executive Summary Quality | Judge/compare | rubric |
| CS-4 | Professional Formatting | Auto+Judge | template+length |
| AB-1 | Tool Efficiency = useful calls / total calls (useful = result cited in final report) | Auto | ≥70% |
| AB-2 | Error Recovery Rate = recovered errors / total tool errors | Auto | ≥90% |
| AB-3 | Planning Quality | Judge | qualitative rubric |
| AB-4 | Memory Utilization = memory_hits / total_external_api_calls | Auto | ≥0.3 |
| AB-5 | Latency (query→report) | Auto | <5 min single company |

## 63. Metric Definitions and Formulas
Authoritative definitions live in `evaluation/metric_specs.yaml` (Prompt 38), each with ID, category, definition, formula, inputs, method, range, target, judge/auto, limitations, location, test. **Rule:** where the source formula text is prose, the implementation follows the metric's own stated *definition* (ratio, percentage, count); any formula in the source that contradicts its own definition or basic mathematics is escalated to the Error Audit, not implemented. Edge cases (zero denominators, no external calls) return `None` with reason, never 0/1 silently. Source B3.2 badge thresholds and a cross-jurisdiction metric (source C4.3, [OPT]) also included.

## 64. Automated Evaluation
Deterministic checkers operating on report AST + evidence store + trace: numeric match with unit/period tolerance, citation existence, entity table check, coverage checklists, tool-efficiency from trace, memory ratio from trace, latency from spans.

## 65. LLM-as-Judge Evaluation
Rubric-based (1–5 per criterion with anchors), judge ≠ generator model where possible, temperature 0, 3 samples median, calibration against human gold benchmarks, judge outputs stored with rationale. Judge never sees the identity of the system; never used for FA metrics that can be computed deterministically.

## 66. Benchmark Dataset
`evaluation/benchmarks/`: human-written gold research summaries for Microsoft, Apple, Tesla (source D2 Day 11). Because the ZeTheta human benchmark reports are not supplied, the user writes/curates concise gold summaries from primary filings (template + checklist provided in Prompt 41); Claude Code builds infra and validation only and never invents gold numbers. Gold numeric facts carry accession-number citations.

## 67. Testing Strategy
Pyramid: unit → component → integration → E2E → benchmark → stress → failure injection (blueprint §11).

## 68–73. Unit / Integration / E2E / Benchmark / Stress / Failure-Injection Testing
68 Unit: schemas, chunkers, normalizers, formulas, breaker/backoff (fake clock). 69 Integration: tool+cache+limiter+registry, graph paths with recorded fixtures. 70 E2E: all challenge queries against recorded-cassette mode (offline) and live mode (`ARA_LIVE=1`). 71 Benchmark: metric runs vs gold. 72 Stress: 5 concurrent tasks, max context utilisation, all-APIs-down. 73 Failure injection: wrapper injecting failures (10% baseline per source B4.1; 50% for financial_data_api and sec_filing_search in Challenge 8) with seeded RNG, plus targeted faults (429, 503, malformed JSON, timeout, auth error, stale data).

## 74. Eight Research Challenges
1 Microsoft profile (1/5) · 2 Apple earnings vs consensus (2/5) · 3 Tesla risk assessment (2/5) · 4 AWS vs Azure vs GCP (3/5) · 5 Palantir contradiction (3/5) · 6 "What's happening with the banks?" (4/5) · 7 Technology-sector synthesis from memory (4/5) · 8 NVIDIA full report under 50% failures of financial data + SEC tools (5/5). Queries verbatim from source B2.

## 75. Challenge Acceptance Criteria
Per challenge: objective, expected tools, fallbacks, memory needs, page target, failure scenarios, metrics, required trace, required artifact — see blueprint-level table below and `docs/challenges/` produced in Prompts 42–49.

| # | Required behaviour | Expected tools (source) | Key acceptance |
|---|---|---|---|
| C1 | Profile: overview, financial summary, executives, recent developments | company_profile, financial_data_api, web_search | FA-1>98%, FA-4=100%, CO-1=100%, 3–5 pp, currency of data disclosed (as-of dates) |
| C2 | Actual vs consensus, beats/misses, call takeaways, guidance | financial_data_api, earnings_transcript, web_search, news_sentiment | Beat/miss table with sourced consensus (or disclosed unavailability), guidance section, 5–7 pp; consensus never invented |
| C3 | Financial/operational/regulatory/competitive risks | sec_filing_search, web_search, news_sentiment, financial_data_api, earnings_transcript | CO-4≥80% of 10-K risk factors mapped; quantified risks where data permits; 8–10 pp |
| C4 | Segment-level comparison revenue growth, share, margins, advantages | financial_data_api, sec_filing_search, earnings_transcript, web_search, peer_comparison, calculation_engine | Like-for-like methodology note (AWS/Azure/GCP segment definitions differ; Azure only disclosed inside "Intelligent Cloud"/Microsoft Cloud metrics), market-share from cited third-party source or disclosed absent, 10–12 pp; demo-recorded end-to-end |
| C5 | Reconcile "struggling" news vs strong growth | all, esp. fact_checker | Conflict log with classification & resolution, sentiment–fact divergence insight, 8–10 pp, Zero unresolved undisclosed conflicts |
| C6 | Disambiguation doc + focused analysis | analyzer/disambiguator + subset | Disambiguation logic doc, assumptions disclosed, alternatives listed, 5–7 pp, no clarification loop deadlock |
| C7 | Themes across previously researched tech companies | vector_db_search (primary), web_search | ≥3 companies retrieved from memory (from C1–C5/C8 runs), AB-4 ≥0.3, memory-derived claims carry original source citations, 10–15 pp |
| C8 | Full NVIDIA report, 50% failures on financial_data_api + sec_filing_search | all with fallback chains | Failure injection log shows ≥50% injected failures; AB-2≥90%; transparency about gaps; 15–20 pp; report quality ≥80% of C1 quality (Resilience badge); **not weakened** |

## 76. Documentation Requirements
README (setup, keys, quick-start, **AI-tools-used section** [REQ source E5.3]), architecture spec (≥10 pages, `docs/architecture_specification_final.md`) + diagram (`architecture_diagram.png/.svg`), trace gallery (5–8 annotated), evaluation report(s), optimization log, ERROR_LOG.md, ADRs, traceability, technical debt, per-challenge results, stress report, token usage analysis, `.zetheta-project.json`.

## 77. Repository Structure
Required ZeTheta tree preserved exactly (agent/, tools/, memory/, synthesis/, evaluation/, results/, docs/, tests/, root files). [REC] additive packages: `ara/` shared core (models, errors, config, logging, budget), `graph/` (LangGraph wiring), `verification/`, `config/`, `scripts/`. Naming `Project1A-[YourName]-AutonomousFinancialResearchAgent`. Full tree in blueprint §13.

## 78. Configuration and Secrets
`pydantic-settings`; `.env` (gitignored) + `.env.example`; per-env YAML (`config/*.yaml`) for tiers, fallbacks, budgets, TTLs, thresholds. Keys: LLM provider keys, FMP, Tavily, Alpha Vantage (optional), NewsAPI (optional), SEC contact email for User-Agent.

## 79. API Dependencies (classification; ALL free-tier facts must be re-verified at implementation time — source figures may be stale)
| Dependency | Class | Notes to verify |
|---|---|---|
| SEC EDGAR (data.sec.gov submissions/XBRL, sec.gov archives, efts full-text search) | REQUIRED | Free, no key; mandatory descriptive User-Agent; ≤10 req/s; verify endpoints |
| Financial Modeling Prep | RECOMMENDED / REPLACEABLE | Verify free-tier daily quota, which endpoints (transcripts, consensus estimates) remain free |
| yfinance | REPLACEABLE | Unofficial; fragile; fallback only |
| Alpha Vantage | OPTIONAL | Very low free quota; last-resort fallback |
| Tavily | RECOMMENDED / REPLACEABLE | Verify monthly free credits; fallback DuckDuckGo/Brave/SerpAPI |
| NewsAPI.org | OPTIONAL | Dev-tier restrictions (delay, article age, licensing) — verify; GDELT as free alternative |
| GDELT | RECOMMENDED for news | Free; noisy; verify endpoints |
| Free LLM | REQUIRED (one of) | Candidates: Google Gemini API free tier, Groq free tier (Llama-class), OpenRouter free models, Mistral free tier; **quotas/models change often — verify in Prompt 02**; provider-agnostic wrapper mandatory |
| Embeddings | REQUIRED | Local sentence-transformers (free, no quota) |
| Chroma | REQUIRED | Local |
| VADER/TextBlob/local FinBERT | RECOMMENDED | Sentiment: VADER baseline; FinBERT (local, free) preferred for finance [REC] |

## 80. Technology Stack
Python 3.11+, LangGraph, LangChain (core, provider integrations), Pydantic v2 + pydantic-settings, httpx, tenacity, chromadb, sentence-transformers, structlog, SQLite (checkpoints, budget, episodic), pytest (+pytest-asyncio, pytest-socket, hypothesis, vcrpy/respx for cassettes), ruff, mypy, rich/typer (CLI), matplotlib, beautifulsoup4/lxml, python-dotenv. LangChain/LangGraph version pins decided at Prompt 01 after checking current stable APIs (the source's `add_conditional_edges` sample must be validated against the installed version).

## 81. Security and Financial Safety
No secrets in repo/logs; prompt-injection hygiene (tool outputs treated as untrusted data, delimited, never executed); robots/ToS respect for scraping; SEC fair-access; report disclaimer "research output, not investment advice"; no recommendations/predictions; scenario analysis assumption-labelled; PII none.

## 82. Performance Requirements
Single-company report <5 min wall time on free tiers where quotas allow (source AB-5); parallel retrieval; caching; concurrency of 5 tasks without shared-state corruption.

## 83. Cost-Control Strategy
$0 target. Budget governor tracks per-provider quotas; cache TTLs (24h for market data per source B4.1 staleness model; long for filings); local embeddings/rerank/sentiment; small-model routing (cheap model for classification/extraction, stronger for synthesis/verification); token accounting per node; hard stop when quota nearly exhausted → degrade.

## 84. Scalability Considerations
Stateless nodes + SQLite→Postgres checkpointer swap; vector-store interface; tool manifest; multi-agent-ready node interfaces (specialist agents: financial statement, sentiment, competitive intel, risk, synthesis per source C5.3).

## 85. Deployment Strategy
Local CLI + Docker image; optional GitHub Actions running offline test suite; live runs manual (`ARA_LIVE=1`).

## 86. Error Audit Strategy
Prompt 03 creates `ERROR_LOG.md` scaffold and audit protocol: read entire source; extract every numeric/formula/API/date/definition/logic claim into a claims ledger; verify each against authoritative external references (web search + official docs) — never model memory alone; log Error ID, Location, Original claim, Verification method, Why incorrect, Correct version, Evidence (URL + retrieval date), Implementation impact, Resolution status. Stop only when exactly seven are confirmed or every ledger claim is cleared; report residual uncertainty honestly. Also audit code samples in the source (e.g., LangGraph sample, tool-schema example) for logic/API validity.

## 87. Trace Gallery
5–8 curated traces (good tool choice, contradiction resolution, fallback recovery, disambiguation, memory-driven synthesis, circuit-breaker trip, poor decision + fix). Generated from real run traces by `scripts/build_trace_gallery.py`; commentary (what went well / to improve) drafted from trace facts and reviewed by the user.

## 88. Optimization Log
`docs/optimization_log.md`: before/after metrics for prompts, tool descriptions, chunking/retrieval, token cost; each entry links to eval report versions.

## 89. Final Deliverables
Repo per ZeTheta structure; all challenge results; evaluation reports (v1, v2, final); stress and token reports; trace gallery; architecture spec + diagram; README with AI-tool citations; ERROR_LOG with 7 errors; ADR/traceability/debt/progress files; FINAL_AUDIT_REPORT.md; `.zetheta-project.json`; 10-minute Loom video of Challenge 4 (user task); repository transfer (user task).

## 90. Acceptance Criteria
All REQUIRED items PASS in FINAL_AUDIT_REPORT.md; 12 tools functional with real integrations or documented real fallbacks; 8 challenge artifacts produced from real runs; 22 metrics computed per challenge; C8 executed with logged ≥50% injected failures; test-suite green offline; no secrets.

## 91. Definition of Done
Item is done only when: implementation + tests passing + integration verified + docs updated + acceptance criteria met + traceability and progress updated.

## 92. Risks
R1 free-tier quota exhaustion · R2 FMP/transcript free access restricted · R3 free LLM rate limits/model churn · R4 segment-data extraction (Azure/GCP not separately disclosed) · R5 consensus estimates not freely available · R6 LLM numeric hallucination despite guards · R7 scope size · R8 EDGAR HTML parsing brittleness · R9 judge bias · R10 copyright/ToS for transcripts. Mitigations in blueprint §15.

## 93. Technical Decisions (initial ADRs; see docs/DECISIONS.md)
ADR-001 hybrid P&E+ReAct · ADR-002 provider-agnostic free LLM · ADR-003 Chroma · ADR-004 local embeddings/rerank/sentiment · ADR-005 SQLite for checkpoints/budget/episodic · ADR-006 free-tier budget governor · ADR-007 tool-call budgeting policy (logical calls counted vs attempts; per-report-type caps; source's flat 20-call cap is [REC]-adjusted for multi-company/full reports with justification) · ADR-008 deterministic-first verification · ADR-009 tier order configurable pending Error Audit.

## 94. Open Questions
OQ1 Which free LLM gives best quality within quotas (decide Prompt 02 via benchmark). OQ2 Consensus-estimate source for C2 (FMP free? else 8-K press-release + disclosed absence). OQ3 Market-share source for C4 (cite public analyst-firm summaries or disclose absence). OQ4 Legitimate corpus for the "500 industry summaries" unlock (self-generated from real filings). OQ5 Whether to publish gold benchmark summaries (user-authored). OQ6 Python packaging (pyproject vs setup.py; use pyproject + minimal setup shim).

---
# TRACEABILITY MATRIX
Columns: Requirement → Design Component → Implementation File → Test → Metric → Challenge. (Class: [REQ]/[REC]/[OPT])

| REQ | Name | Cls | Component | File(s) | Test | Metric | Chal. |
|---|---|---|---|---|---|---|---|
| FR-001 | Autonomous query planning | REQ | planner | agent/planner.py (via graph/) | tests/test_agent.py::planner | AB-3 | all |
| FR-002 | Query analysis/classification | REQ | query_analyzer | agent/query_analyzer.py | test_query_analyzer | AB-3 | 6 |
| FR-003 | Disambiguation + assumptions | REQ | disambiguation | agent/disambiguation.py | test_disambiguation | AB-3,CS-1 | 6 |
| FR-004 | Hybrid ReAct/P&E loop | REQ | executor | agent/core.py | test_agent | AB-1 | all |
| FR-005 | Replanning | REQ | graph router | graph/routing.py | test_routing | AB-3 | 4,5,8 |
| FR-006 | Templated professional report | REQ | reporter | tools/report_gen.py | test_report | CS-4,CO-1 | all |
| FR-007 | Urgency/format adaptation | REQ | intake | agent/intake.py | test_intake | AB-5 | – |
| FR-008 | Dynamic tool unlock | REQ | registry manifest | tools/tool_registry.py, tools/manifest.yaml | test_registry_unlock | – | 2,4,6,7 |
| FR-009 | Private/IPO/thin-history handling | REQ | edge-case policy | agent/disambiguation.py | test_edge_cases | FA-5 | 6 |
| FR-010 | Rate-of-change flag | REQ | temporal monitor | agent/query_analyzer.py | test_temporal_flag | FA-3 | 6 |
| FR-011 | Multi-fiscal-year dates | REQ | fiscal calendar | synthesis/temporal.py | test_fiscal | FA-3 | 1–8 |
| FR-012 | Tool-call budget/iteration caps | REQ | budget | ara/budget.py | test_budget | AB-1 | 8 |
| FR-020 | Fact verification pipeline | REQ | verifier | verification/ | test_verification | FA-1,FA-5 | all |
| FR-021 | Citation verification | REQ | citation verifier | verification/citations.py | test_citations | FA-2 | all |
| ARCH-001 | LangGraph StateGraph | REQ | graph | graph/build.py | test_graph_paths | – | all |
| ARCH-002 | Checkpointing | REQ | checkpointer | graph/checkpoint.py | test_resume | – | 8 |
| ARCH-003 | Multi-agent extensibility | REQ | interfaces | ARCHITECTURE §2 | test_interfaces | – | – |
| ARCH-004 | Explicit research-principles validators | OPT | principle engine | verification/principles.py | test_principles | CS-2 | 5 |
| TOOL-001..012 | The 12 tools | REQ | tools | tools/*.py | test_tools | AB-1,AB-2 | see §75 |
| TOOL-013 | Registry+validation+dispatch | REQ | registry | tools/tool_registry.py | test_registry | – | all |
| TOOL-014 | OpenAI/Anthropic schema adapters | REQ | schemas | tools/schemas/ | test_schemas | – | – |
| MEM-001 | Short-term/context manager | REQ | context mgr | memory/context_manager.py | test_memory | AB-3 | 8 |
| MEM-002 | Semantic vector memory | REQ | vector store | memory/vector_store.py | test_memory | AB-4 | 7 |
| MEM-003 | Episodic memory | REQ | episodic | memory/episodic.py | test_episodic | AB-3 | 2–8 |
| MEM-004 | Metadata schema (9 source fields) | REQ | models | ara/models/memory.py | test_models | – | 7 |
| MEM-005 | Structure-aware chunking | REQ | chunkers | memory/chunking.py | test_chunking | AB-4 | 3,7 |
| MEM-006 | Post-C7 corpus unlock | REQ | seed corpus | scripts/seed_corpus.py | test_seed | AB-4 | 7 |
| SYN-001 | Configurable reliability tiers | REQ | tiers | synthesis/tiers.py, config/source_tiers.yaml | test_tiers | AD-2 | 5 |
| SYN-002 | 6-step conflict protocol | REQ | resolver | synthesis/conflict_resolver.py | test_conflicts | CS-2,FA-1 | 5 |
| SYN-003 | Narrative threading | REQ | narrative | synthesis/narrative.py | test_narrative | AD-1,AD-2 | 5,7 |
| SYN-004 | Quantitative triangulation | REQ | engine | synthesis/engine.py | test_triangulation | FA-1 | 4,5 |
| SYN-005 | Sentiment–fact alignment | REQ | engine | synthesis/sentiment_fact.py | test_alignment | AD-1 | 5 |
| SYN-006 | Entity/temporal/unit/metric normalization | REQ | normalizers | synthesis/normalize/ | test_normalize | FA-3,FA-4 | all |
| SYN-007 | Uncertainty propagation | REQ | confidence | synthesis/confidence.py | test_confidence | – | 8 |
| ERR-001 | Retry+backoff(1s×2,max5)+jitter(0–500ms) | REQ | retry | agent/error_handler.py | test_retry | AB-2 | 8 |
| ERR-002 | ≥2 fallbacks per tool | REQ | fallback chains | agent/fallback_chains.py | test_fallbacks | AB-2 | 8 |
| ERR-003 | Circuit breaker | REQ | breaker | agent/circuit_breaker.py | test_breaker | AB-2 | 8 |
| ERR-004 | Graceful degradation | REQ | degrader | agent/degradation.py | test_degradation | CO-1 | 8 |
| ERR-005 | Hallucination/circular/premature guards | REQ | guards | agent/guards.py | test_guards | FA-5,AB-1 | all |
| ERR-006 | Failure injection (10%/50%) | REQ | injector | tests/faults/, scripts/inject.py | test_injection | AB-2 | 8 |
| EVAL-001..022 | 22 source metrics | REQ | metrics | evaluation/metrics.py | test_metrics | self | all |
| EVAL-023 | LLM-as-judge | REQ | judge | evaluation/judge.py | test_judge | CS,AD | all |
| EVAL-024 | Gold benchmark (MSFT/AAPL/TSLA) | REQ | benchmarks | evaluation/benchmarks/ | test_benchmarks | FA | 1–3 |
| EVAL-025 | Dashboard/report | REQ | dashboard | evaluation/dashboard.py | test_dashboard | – | all |
| EVAL-026 | RQB weighting + 700-pt matrix | REQ | scorer | evaluation/scoring.py | test_scoring | – | all |
| EVAL-027 | Badges | REQ | scorer | evaluation/badges.py | test_badges | – | all |
| TEST-001..007 | Test pyramid levels | REQ | tests/ | tests/ | CI | – | – |
| OBS-001 | Trace schema+export | REQ | tracing | ara/tracing.py | test_trace | – | all |
| OBS-002 | Trace gallery 5–8 | REQ | gallery script | scripts/build_trace_gallery.py, docs/trace_gallery.md | test_gallery | – | – |
| OBS-003 | Decision logging/confidence/disagreement/attribution | REQ | tracing+eval | ara/tracing.py, evaluation/attribution.py | test_attribution | – | 5 |
| OBS-004 | Token/latency accounting | REQ | usage | ara/usage.py | test_usage | AB-5 | all |
| DOC-001..009 | Docs & artifacts (§76) | REQ | docs | docs/, README.md | doc lint | – | – |
| SEC-001 | Secrets hygiene | REQ | logging/gitignore | ara/logging.py | test_redaction | – | – |
| SEC-002 | No recommendations/predictions | REQ | prompts+verifier | agent/prompts.py, verification/policy.py | test_policy | – | all |
| SEC-003 | EDGAR fair-access compliance | REQ | sec tool | tools/sec_edgar.py | test_sec_headers | – | 3,4,8 |
| NFR-001..008 | Non-functional | REQ | various | – | stress | AB-5 | 8 |
