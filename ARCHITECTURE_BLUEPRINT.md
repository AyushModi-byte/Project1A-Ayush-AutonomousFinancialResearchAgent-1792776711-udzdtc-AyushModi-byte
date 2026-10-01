# ARA-1 Architecture Blueprint

Companion to `PRD.md`. Section numbers are referenced by implementation prompts. No implementation code appears here — only contracts, schemas, algorithms.

## 1. Architecture Decision: Pure ReAct vs Pure Plan-and-Execute vs Hybrid

| Criterion | Pure ReAct | Pure Plan-and-Execute | **Hybrid (selected)** |
|---|---|---|---|
| Research complexity (multi-company, multi-source) | Drifts, forgets coverage | Good coverage, brittle | Plan gives coverage; micro-loop adapts |
| Tool efficiency (AB-1 ≥70%) | Prone to redundant/exploratory calls | Best (planned, deduped) | Planned + duplicate guard |
| Dynamic replanning | Implicit only | Weak unless added | Explicit replan node triggered by restatement/segment change/gaps |
| Error recovery (AB-2) | Ad hoc in prompt | Step fails → plan stall | Step-level fallback chains + replan |
| Observability | Long free-text trace | Plan is inspectable; steps traceable | Plan + per-step decision records |
| Memory integration | Late/inconsistent | Planner consults memory once | Planner uses semantic+episodic; executor checks memory before each external call |
| Evaluation | Hard to score planning | AB-3 scorable on plan | AB-3 plan+revisions scorable |
| LangGraph fit | Loop with tool node | Linear + conditional edge (source example) | Native: planner→executor loop→router |
| Implementation complexity | Low | Medium | Medium-high (manageable via modular nodes) |
| Maintainability / extensibility to multi-agent | Poor | Good | Good (steps map to specialist agents) |

**Selected: Hybrid.** Justification tied to the project: Case-Study-3's failures (tool over-reliance, no error recovery, context overflow) are fixed by planning + fallback + summarization; Challenge 5/8 need adaptive behaviour ReAct provides; the source's own A1.4 says P&E needs revision when Step 1 reveals surprises → replan node.

## 2. LangGraph Design

```
START
 └► intake ─► query_analyzer ─► disambiguator ──(needs_clarification)──► INTERRUPT(ask) ─┐
                                     │(assume/proceed)                                   │
                                     ▼◄──────────────────────────────────────────────────┘
                              memory_recall ─► planner ─► plan_validator ─(invalid)─► planner
                                                              │ok
                                                              ▼
                        ┌────────────────────────►  step_selector
                        │                                │
                        │                                ▼
                        │                        executor(ReAct micro-loop ≤3)
                        │                                │ tool_intent
                        │                                ▼
                        │                          tool_runner (registry: validate→cache→breaker→budget→limit→exec→retry→fallback)
                        │                                │
                        │                                ▼
                        │                        evidence_normalizer ─► memory_write_incremental
                        │                                │
                        │                                ▼
                        │                            gap_checker
                        │           (more steps) ◄────┤────► (replan) ─► planner
                        └─────────────────────────────┘        (done | budget/circuit exhausted→degrade flag)
                                                              ▼
                                                        synthesizer ─► drafter(report draft w/ claims)
                                                              ▼
                                                          verifier ─(failures & attempts<2)─► corrector ─► verifier
                                                              │pass
                                                              ▼
                                                          reporter(final + disclosures)
                                                              ▼
                                                          evaluator ─► memory_writer(semantic+episodic) ─► END
```
- **State**: shared `ResearchState`; reducers for list fields (append-only with dedupe by ID).
- **Conditional edges**: `after_disambiguation`, `after_plan_validation`, `after_gap_check` (continue/replan/synthesize), `after_verification` (correct/report), `budget_guard` (any node → `degrade` flag then synthesizer).
- **Checkpointing**: SQLite checkpointer keyed by `thread_id=session_id`; resume after crash; time-travel used in tests.
- **Interrupts**: only at clarification; CLI passes answer back; non-interactive mode auto-assumes.
- **Multi-agent readiness** (ARCH-003): node contract `(state) → StateDelta`; `executor` receives `tool_subset` and `agent_role` (financial_statement | sentiment | competitive | risk | synthesis) so specialists can later be separate subgraphs.
- The source's sample graph (`planner→executor→synthesizer→verifier→reporter`) is the skeleton; verify its API calls against the installed LangGraph version (do not copy blindly).

## 3. ResearchState (full)

| Field | Type | Purpose | Producer | Consumer | Lifecycle | Persist |
|---|---|---|---|---|---|---|
| session_id / trace_id | str | identity | intake | all | session | yes |
| query_raw | str | original text | intake | analyzer, report | session | yes |
| request | Request{stakeholder, urgency, format, deadline} | SLA & format | intake | planner, budget | session | yes |
| query_profile | QueryProfile | type, complexity, entities, timeframe, ambiguity | analyzer | disambiguator, planner, evaluator | session | yes |
| entities | list[EntityRef{name,ticker,cik,kind,confidence}] | resolved entities | analyzer | tools, synthesis | session | yes |
| ambiguity | AmbiguityReport | interpretations, missing dims, decision | disambiguator | planner, report | session | yes |
| assumptions | list[Assumption] | disclosed assumptions | disambiguator | planner, report | session | yes |
| clarification | Optional{question, answer} | ask flow | disambiguator | CLI | until answered | yes |
| memory_hits | list[MemoryHit] | semantic recall used | memory_recall/executor | planner, eval AB-4 | session | yes |
| strategy_hints | list[Hint] | episodic advice | memory_recall | planner | session | yes |
| plan | ResearchPlan (versioned) | steps/deps/tools | planner | executor | versioned | yes |
| plan_history | list[PlanRevision{reason}] | replan audit | planner | AB-3 judge | session | yes |
| current_step | str | pointer | step_selector | executor | dynamic | yes |
| step_status | dict[step_id,Status] | progress | executor | gap_checker | dynamic | yes |
| coverage | dict[section,CoverageState] | premature-stop guard | gap_checker | synthesizer | dynamic | yes |
| tool_calls | list[ToolCallRecord] | logical calls | tool_runner | AB-1, budget | append | yes |
| tool_attempts | list[AttemptRecord] | retries/fallbacks | tool_runner | AB-2 | append | yes |
| call_fingerprints | set[str] | circular guard | tool_runner | guards | session | yes |
| circuit_state | dict[tool,BreakerState] | resilience | breaker | tool_runner | session | yes |
| budgets | Budgets{calls, tokens, quotas, deadline} | limits | intake/budget | all | dynamic | yes |
| gathered_raw | dict[ref,RawDoc pointer] | large payload refs (in blob store) | tool_runner | normalizer | session | blob |
| evidence | list[Evidence] | normalized evidence | normalizer | synthesis, verifier | append | yes |
| conflicts | list[Conflict] | detected | synthesis | resolver | append | yes |
| resolutions | list[Resolution] | outcomes | resolver | report | append | yes |
| triangulations | list[Triangulation] | multi-source checks | synthesis | verifier | append | yes |
| insights | list[Insight] | non-obvious observations | synthesis | report, AD-1 | append | yes |
| narrative_threads | list[Thread] | story arcs | narrative | drafter | append | yes |
| calculations | list[CalcRecord] | deterministic results | calculation_engine | report, AD-3 | append | yes |
| draft_report | ReportDoc(AST) | draft w/ tagged claims | drafter | verifier | versioned | yes |
| claims | list[Claim] | extracted claims | verifier | corrector | dynamic | yes |
| verification_results | list[VerifResult] | per-claim verdict | verifier | corrector, eval | append | yes |
| degradation_notes | list[DegradationNote] | disclosed gaps | any | reporter | append | yes |
| errors | list[ErrorRecord] | classified errors | any | eval AB-2 | append | yes |
| final_report | ReportDoc + markdown | deliverable | reporter | user | end | file |
| metrics | dict[MetricID,MetricResult] | evaluation | evaluator | dashboard | end | yes |
| token_usage | dict[node,Usage] | cost | LLM wrapper | budget, eval | append | yes |
| latency | dict[node,ms] | timing | tracing | AB-5 | append | yes |
| trace_ref | path | trace file | tracing | gallery | end | file |

## 4. System Components (packages)
`ara/` (models, errors, config, logging, tracing, usage, budget, clock) · `agent/` (intake, query_analyzer, disambiguation, prompts, parser, planner, core/executor, error_handler, fallback_chains, circuit_breaker, degradation, guards) · `graph/` (build, nodes, routing, checkpoint) · `tools/` (registry + 12 tools + schemas + manifest) · `memory/` (context_manager, vector_store, chunking, embeddings, episodic, recall) · `synthesis/` (normalize/, tiers, engine, conflict_resolver, temporal, narrative, sentiment_fact, confidence) · `verification/` (claims, numeric, citations, temporal, entity, contradiction, principles, policy, pipeline) · `evaluation/` (metric_specs.yaml, metrics, judge, scoring, badges, attribution, benchmarks/, dashboard) · `scripts/` · `config/` · `tests/`.

## 5. Data Models (Pydantic; field names normative)
- `Provenance{tool, doc_type, tier, url|accession, retrieved_at, as_of, raw_hash, snippet, char_span}`
- `ToolResult{status: ok|partial|error|fallback, data, provenance[], error?, attempts[], latency_ms, cache_hit, confidence_penalty}`
- `Evidence` (PRD §32) · `MemoryRecord` (PRD §24) · `Episode` (PRD §25)
- `Claim{claim_id, text, kind: FACT|CALCULATION|INTERPRETATION|UNCERTAINTY, numeric?{value,unit,scale,period,entity,metric}, evidence_ids[], calc_ids[], section}`
- `VerifResult{claim_id, verdict: verified|corrected|removed|downgraded|unverifiable, checks{numeric,citation,temporal,entity,contradiction}, confidence, note}`
- `Conflict{conflict_id, entity, metric, period, members[evidence_ids], cause_candidates[], detected_by}`; `Resolution{...}` (PRD §38)
- `MetricResult{id, value|None, reason_if_none, inputs_ref, method}`

## 6. Tool Architecture — specifications

**Common contract** (all tools): async `run(args: Model) -> ToolResult`; JSON Schema generated from Pydantic; all outputs carry Provenance; caching key = (tool, canonical args); logging = span + structured event without secrets; tests = schema tests, recorded-fixture tests, error-path tests, live tests (marker). Retry policy default: ERR-001 policy on transient errors. Confidence penalties on fallback are defined in `config/fallbacks.yaml`.

| ID | Tool | Purpose / When to use / When NOT | Input (source baseline) | Output | Primary dependency & auth | Limits/timeout | Cache TTL | Fallback chain (≥2) | Key error cases |
|---|---|---|---|---|---|---|---|---|---|
| T01 | sec_filing_search | Official filings (10-K,10-Q,8-K,DEF 14A). Use for audited facts, risk factors, segments. Not for news/price. | ticker, filing_type∈{10-K,10-Q,8-K,DEF 14A}, year? (+optional section, accession) | filing text (sectioned), filing date, accession, URL | EDGAR data.sec.gov submissions + Archives; no key; UA header `AppName email` (SEC_CONTACT_EMAIL) | ≤10 req/s (use ≤5 default), 45s | 30d (filings immutable) | 1) EDGAR full-text search (efts) 2) XBRL companyfacts for numerics 3) web_search restricted to sec.gov 4) memory | unknown ticker/CIK, no filing for year, 403 (missing UA), HTML parse failure, huge doc |
| T02 | web_search | Current news/analysis/commentary. Not for structured numbers available elsewhere. | query, num_results=10, date_range? | list[{url,title,snippet,published_at?}] | Tavily (key) | quota per verified free tier; 15s | 24h | 1) Brave/SerpAPI (if key) 2) DuckDuckGo lib 3) GDELT doc API 4) memory | 401/429/quota, empty results, dup URLs |
| T03 | earnings_transcript | Management commentary, Q&A, guidance. | ticker, quarter Q1–Q4, year | transcript with speaker labels, Q&A pairs | FMP (key) — verify free availability | 250/day (verify) ,30s | 90d | 1) SEC 8-K Ex-99.1 earnings release + 10-Q MD&A (disclosed as not-a-transcript) 2) web page fetch of publicly available transcript (ToS/robots respected) 3) memory | not found, paywalled, fiscal-quarter mismatch |
| T04 | financial_data_api | Structured statements & ratios. Prefer full-statement pulls. | ticker, statement_type∈{income,balance,cashflow,ratios}, period∈{annual,quarterly}, years | normalized JSON statements (units, currency, period labels) | FMP (key) | quota verify | 24h (market) / 30d (annual hist) | 1) SEC XBRL companyfacts 2) yfinance 3) Alpha Vantage 4) web summary 5) memory | schema drift, unit/scale ambiguity, restated periods |
| T05 | news_sentiment | Sentiment scores + summaries of recent articles. | query, num_articles, lookback_days | per-article sentiment (label, score, model), summaries, aggregate, dispersion | Tavily/GDELT fetch + local VADER/FinBERT | 60s | 6h | 1) GDELT tone 2) headline-only VADER 3) memory | few articles, non-English, duplicate syndication |
| T06 | vector_db_search | Recall prior verified findings; call FIRST in planning. | query, top_k, filter? | chunks + similarity + metadata + staleness | Chroma local | local; 5s | none | 1) relaxed filters 2) keyword (BM25) over metadata store 3) empty-result disclosure | empty collection, dim mismatch, stale-only |
| T07 | vector_db_store | Persist verified findings. | content, metadata{ticker,date,source_type,confidence,verified,…} | id, dedupe status (created/updated/skipped) | Chroma | local | – | 1) retry 2) write-ahead JSONL queue replayed later | schema violation, duplicate, embed failure |
| T08 | company_profile | Sector, industry, market cap, executives, description. | ticker | profile JSON w/ as_of dates | FMP profile + SEC submissions (SIC, name, exchange) + DEF 14A officers | 20s | 7d | 1) SEC submissions + 10-K Item 1 2) yfinance info 3) web | conflicting executive lists (disclose), stale market cap |
| T09 | peer_comparison | Peer identification and metric matrix/rankings. | ticker, num_peers, metrics[] | matrix + rank + peer selection rationale | SIC/industry from T08 + T04 (composition) | 60s | 24h | 1) peers via SIC codes + market-cap proximity 2) LLM-suggested peers validated against SEC list 3) user-supplied peers | metric not available for peer, fiscal misalignment |
| T10 | report_generator | Render structured report from verified sections. Not to invent content. | template, sections{}, sources[] | markdown (+ charts) + citation map | local | – | – | 1) simplified template 2) plain sections dump | missing required section → degradation notice |
| T11 | fact_checker | Verify a claim vs ≥2 independent sources. | claim, sources? | verdict, evidence[], confidence, discrepancy % | verifier libs + T01/T04/T02 | 60s | – | 1) evidence-store only 2) LLM entailment over evidence with UNVERIFIED cap | no independent source → single-source flag |
| T12 | calculation_engine | Deterministic finance math. | calculation_type, inputs{} | result, formula, steps, units, warnings | local | – | – | none needed (pure); validation errors surfaced | division by zero, unit mismatch, negative base for CAGR |

Tool descriptions given to the LLM are treated as prompt engineering and versioned (`tools/schemas/*.json`, changelog in optimization log). Registry manifest supports `enabled`, `unlock_after: {challenge:N}` so unlocks are config-only.

## 7. Memory Architecture
**Short-term**: `ContextManager` maintains (query, assumptions, plan, rolling summary, evidence digest, pinned facts). Summarize oldest step summaries when token estimate > 60% of budget; never summarize away numbers without evidence IDs. Large tool outputs → chunked into evidence store; prompt gets digest + IDs.
**Semantic (long-term)**: what: verified findings, filing-section chunks, transcript Q&A chunks, news summaries (not raw statements — stored as JSON records). When: incremental after normalization (confidence-tagged, `verified=false`) and final upgrade after verification (`verified=true`). Retrieval trigger: planner start + executor before each external call. Relevance: metadata filter → similarity → rerank (0.5 sim + 0.25 tier + 0.25 recency-decay) → threshold. Dedup, supersede on restatement, TTL by source type (news 7d hard-stale, transcripts 90d, filings 365d, statements per period end). Identity: `researcher_session`. Influence on planning: fresh memory hits mark steps `satisfied_by_memory` (counts toward AB-4).
**Episodic**: what: process facts (plan summary, tool sequence, outcomes, errors+recovery, metrics, lessons). When: end of run + on notable events (breaker trip). Retrieval: at planning by query signature. Influence: reorder steps, choose fallbacks first (avoid known-bad tool), raise budget for known-hard types. Retention: keep all; compact lessons after N episodes into generalized rules (marked derived, with support count). **Why not the same as semantic**: different object (procedure vs fact), different query key, different decay, different consumer, different correctness criterion (utility vs truth).

## 8. Synthesis Architecture
**Pipeline**: raw → `Evidence` (extract) → normalize {entity (SEC ticker/CIK table + alias map), temporal (fiscal calendar), unit (scale ×1/×1e3/×1e6/×1e9, %, bps, currency w/ as-of FX note), metric (canonical names: Revenue, OperatingIncome, NetIncome, EPS_diluted, FCF, …; GAAP vs non-GAAP flag)} → group key (entity, metric, period) → conflict detect.

**Conflict resolution algorithm** (per group with >1 distinct value beyond tolerance):
1. Verify comparability: same scope (consolidated vs segment), basis (GAAP/non-GAAP), unit/scale. If mismatch → `cause=definition/unit`, reconcile by converting; if not reconcilable → not a conflict, keep both labelled.
2. Temporal check: different period labels/as-of → `cause=temporal`; keep both under proper periods.
3. Restatement check: same period, differing `filed` dates from filings/XBRL → newest filing wins, older `superseded`, disclose "restated (from X to Y)".
4. Tier rule: else prefer highest tier; if tiers equal, prefer primary over derived and newer `as_of`; if still tied → present range (no averaging).
5. Confidence: base by tier × extraction_confidence × corroboration bonus (independent agreement) − penalties (fallback source, staleness, single-source); residual uncertainty stored.
6. Document: `Resolution.disclosure_text` auto-rendered into "Cross-Source Findings" and Data Limitations.
**Examples**: (a) Revenue FY2023: FMP=$60.9B, 10-K=$61.0B(rounding) → within 1% → agree, report 10-K value. (b) Revenue FY2022 in 2022 10-K vs FY2022 comparative in 2023 10-K differ → restatement → use latest, disclose. (c) News says "op margin 18.5%" vs 10-K computed 5.3% → tier + recomputation via calculation_engine; news claim rejected, logged as `misattribution/scope` candidate. (d) Three sources all differ → range + reasons. (Illustrative numbers only; never used in code.)
**Triangulation**: independence groups (`origin_id`) defined in `config/source_origins.yaml` so FMP/yfinance (both aggregators) aren't counted twice unless origin differs.
**Sentiment–fact alignment**: direction(sentiment)=sign(score−neutral band); direction(fact)=sign(Δmetric); divergence → insight with both evidence sets.
**Narrative threading**: cluster evidence by theme/time; thesis via LLM constrained to cited evidence; require ≥2 source types else mark `single-source thread`; include counter-evidence.
**Uncertainty propagation**: claim confidence = min/product over dependencies for calculations (inputs' confidence combined conservatively), displayed as High/Medium/Low + numeric.

## 9. Error-Handling Architecture (Detection → Classification → Recovery → Fallback → Confidence impact → Logging → Disclosure → Test)

| Error | Detection | Class | Recovery | Fallback | Conf. impact | Disclosure | Test |
|---|---|---|---|---|---|---|---|
| Timeout | httpx timeout | transient | retry (1s×2^n, ≤5, +0–500ms jitter) | next in chain | −0.05/fallback | only if fallback used | fake-clock retry test |
| Rate limit 429 | status/`Retry-After` | transient/quota | wait then retry; quota exhausted → skip | next in chain | −0.05 | if fallback | limiter test |
| API outage 5xx | status | transient→circuit | retry; breaker opens after 3 | next; breaker cooldown | −0.1 | yes | breaker tests |
| Auth 401/403 | status/missing key | permanent | no retry; mark tool `unavailable` | next | −0.1 | yes (config action) | auth test |
| Malformed response | schema validation | permanent-ish | one re-fetch; else parse-salvage | next | −0.15 | yes | malformed fixtures |
| Stale data | as_of vs TTL | quality | refresh if possible | use with flag | −0.1 to −0.3 | yes | staleness test |
| Missing data | empty/None | quality | fallback; else gap | chain | section incomplete | Data Limitations | gap test |
| Contradictory data | conflict detector | synthesis | resolution protocol | range | per resolution | Cross-Source | conflict tests |
| Hallucination | verifier fail | reasoning | remove/correct claim | – | claim dropped | Verification notes | verifier tests |
| Circular reasoning | fingerprint repeat | reasoning | return cached + replan | – | – | trace only | guard test |
| Premature termination | coverage unmet | reasoning | continue/disclose | – | – | if gap | coverage test |
| Tool failure total | all chain exhausted | fatal-step | degrade step | memory-only | large | yes + suggested actions | e2e degrade test |
**Circuit breaker**: CLOSED→OPEN (3 consecutive failures or >50% failures over last 10), OPEN cooldown 30s (configurable) → HALF_OPEN one probe. **Graceful degradation**: `DegradationNote{section, cause, tried[], impact, user_suggestion}`.

## 10. Fact Verification Pipeline
Draft (structured claims are emitted *by the drafter* with evidence IDs) → **Claim Extraction** (structured + LLM sweep for unstructured numbers/entities) → **Classification** (numeric/entity/temporal/qualitative/interpretation) → **Source Mapping** (claim→evidence IDs; unmapped = suspect) → **Numerical Verification** (normalize both sides; tolerance by type; derived numbers recomputed via calculation_engine) → **Citation Verification** (cited evidence exists in this run; URL/accession retrieved; snippet contains/supports) → **Temporal** (period labels equal; no cross-period mixing) → **Entity** (ticker/name/exec/product against tables & evidence; cross-company contamination) → **Contradiction** (pairwise inside report + vs evidence; principle rules) → **Confidence** (as §8) → **Correct/Remove** (fix from evidence if unambiguous; else remove; interpretation kept only if premises verified and labelled) → **Final** report + verification appendix. Max 2 correction loops; remaining failures are removed, never shipped. Rule: no numeric claim without evidence or calc record.

## 11. Evaluation & Testing Architecture
**Evaluation**: `metric_specs.yaml` (22 source metrics + badges + RQB weights) → `metrics.py` deterministic engines → `judge.py` rubric LLM judge (median of 3, temp 0, different model family when available) → `scoring.py` (per-challenge 700-pt matrix mapping dimensions Accuracy/Completeness/Insight/Architecture to metric groups; RQB weights) → `dashboard.py` (HTML/markdown) → reports v1/v2/final. Attribution (source C5.4): which tools' evidence cited most, which synthesis steps produced insights.
**Testing pyramid**: Unit (models, chunkers, normalizers, calculators, retry/breaker with fake clock) → Component (each tool with cassette fixtures, memory with tmp Chroma, synthesis on synthetic evidence) → Integration (registry+cache+limiter+breaker; graph sub-paths) → E2E (8 challenges offline replay + live) → Benchmark (metrics vs gold) → Stress (5 concurrent, max context, all-APIs-down) → Failure injection (seeded 10% baseline; 50% on T01+T04). Required coverage areas: tool schemas, tools, registry, state transitions, planner, executor, memory, retrieval, synthesis, conflict resolution, error handling, fallback chains, circuit breaker, disambiguation, fact checker, report generation, metrics.

## 12. Observability — Trace Schema (JSONL, one span per line)
```
{ "trace_id","span_id","parent_id","ts_start","ts_end","kind":
  "query|analysis|disambiguation|plan|plan_revision|step|thought|tool_call|attempt|fallback|breaker|memory_read|memory_write|evidence|conflict|resolution|verification|report|metric",
  "component","name","attrs":{...kind-specific...},"status":"ok|error|degraded",
  "tokens":{"in","out","model"},"latency_ms","error":{"class","message_redacted"} }
```
kind-specific attrs: tool_call{tool, args (redacted), reason, alternatives_rejected, expected_output, cache_hit}, attempt{n, delay_ms, jitter_ms, outcome}, evidence{evidence_id, tier, metric}, conflict/resolution{ids, cause, method, rationale}, verification{claim_id, verdict, checks}, metric{id,value}. Redaction processor strips keys matching `*key*|*token*|*secret*|Authorization`. Trace viewer renders Thought→Action→Observation timeline for the gallery.

## 13. Repository Structure
```
Project1A-[YourName]-AutonomousFinancialResearchAgent/
├── README.md  .zetheta-project.json  .env.example  requirements.txt  pyproject.toml  setup.py(shim)  Makefile  ERROR_LOG.md
├── CLAUDE.md  PRD.md  ARCHITECTURE_BLUEPRINT.md  PROJECT_PROGRESS.md  FINAL_AUDIT_REPORT.md(later)  architecture_diagram.png/.svg
├── ara/          # models/, errors.py, config.py, logging.py, tracing.py, usage.py, budget.py, clock.py, cache.py, http.py
├── agent/        # __init__ core prompts parser error_handler fallback_chains circuit_breaker query_analyzer disambiguation + intake planner degradation guards llm/
├── graph/        # build.py nodes.py routing.py checkpoint.py
├── tools/        # __init__ tool_registry sec_edgar financial_api web_search news_sentiment earnings company_profile peer_comparison calculator fact_checker report_gen manifest.yaml schemas/
├── memory/       # vector_store context_manager episodic chunking embeddings recall
├── synthesis/    # engine conflict_resolver narrative temporal tiers confidence sentiment_fact normalize/
├── verification/ # pipeline claims numeric citations temporal entity contradiction principles policy
├── evaluation/   # metrics metric_specs.yaml judge scoring badges attribution dashboard benchmarks/
├── config/       # source_tiers.yaml fallbacks.yaml budgets.yaml ttl.yaml source_origins.yaml models.yaml
├── scripts/      # run_challenge.py inject_failures.py build_trace_gallery.py seed_corpus.py verify_quotas.py
├── results/      # challenge_1..8.md evaluation_report.md(+_v2) stress_test_report.md token_usage_analysis.md traces/
├── docs/         # architecture_specification_final.md trace_gallery.md optimization_log.md evaluation_report_final.md DECISIONS.md REQUIREMENT_TRACEABILITY.md TECHNICAL_DEBT.md challenges/
└── tests/        # test_tools.py test_memory.py test_agent.py test_synthesis.py (required) + unit/ component/ integration/ e2e/ stress/ faults/ fixtures/
```
Module boundaries: `ara` depends on nothing; `tools`, `memory`, `synthesis`, `verification`, `evaluation` depend on `ara`; `agent` depends on `ara`,`tools`,`memory`,`synthesis`; `graph` depends on all; `scripts` on `graph`. No cycles (enforced by import-linter in `make check`).

## 14. Implementation Dependency Graph & Parallelism
```
P01→P02→P03(audit scaffold)→P04→P05→P06→{P07,P08,P09,P10,P11,P12,P14}(tools, parallel-safe after P06)
P13←P08,P12   P15(vector)←P02,P04   P16(fact tool shell)←P14,P15   P17←P14
P18,P19,P20 (memory)←P15   P21,P22←P02   P23←P18,P19,P20,P21,P22   P24←P05,P23   P25←P24  P26←P25
P27→P28→P29→P30 (synthesis)←P08,P14   P31←P16,P30   P32→P33→P34→P35→P36 (resilience; can start after P05, before P24 for tool layer integration)
P37←(P25,P30,P31,P36,P17)  P38→P39→P40→P41  P42..P49 (challenges, sequential per source unlock order)  P50..P58 finishing
```
Parallel-safe groups (separate branches/sessions): {P07..P12,P14} ; {P18,P19,P20} ; {P21,P22} ; {P32..P36 with P27..P30}. Everything else sequential.

## 15. Risks & Mitigations
R1 quota exhaustion → governor, caching, cassette replay for dev · R2 FMP transcripts/consensus not free → SEC 8-K/MD&A fallback + disclosure; consensus disclosed unavailable if absent · R3 free-LLM limits → provider-agnostic wrapper, model routing, backoff, offline cassette tests · R4 segment data → parse 10-K segment notes/XBRL segment facts; disclose non-comparability · R5 EDGAR HTML brittleness → XBRL-first for numerics, HTML section parser with fallbacks · R6 numeric hallucination → deterministic verification + calculation engine · R7 scope → strict sequential prompts + parallel groups · R8 judge bias → deterministic-first, different judge model, calibration · R9 ToS → fetch only permitted public pages; cache; no bulk scraping · R10 free-tier drift → `scripts/verify_quotas.py` at start of each live session.
