# ARA-1 Implementation Prompts — Part 2 (P21–P41)

Shorthand as defined in Part 1 (`STD-READ`, `GATE`, `PROGRESS`). Same workflow rules in CLAUDE.md apply to every prompt: inspect → read → plan → implement → GATE → validate → document → PROGRESS → stop.

---
============================================================
IMPLEMENTATION PROMPT 21
TITLE: Query Analyzer
============================================================
OBJECTIVE
Classify and structure incoming queries.

READ FIRST: STD-READ (PRD §14; Blueprint §3 QueryProfile). Depends P02, P04.

REQUIREMENTS
1. `agent/intake.py`: build `Request` (stakeholder, urgency → SLA 4h/1h/30m, format full_report|executive_brief|data_table|risk_alert), deadline, budgets by urgency/format (depth scaling).
2. `agent/query_analyzer.py`: LLM structured output → `QueryProfile{query_type, complexity 1–5, entities, timeframe (with fiscal convention hint), metrics_of_interest, ambiguity_score, missing_dimensions, requested_sections}`; query types listed in PRD §14.
3. Entity resolution: names→tickers/CIK via SEC ticker table (deterministic); LLM proposes, table validates; unresolved entity → flagged (private/foreign/unknown).
4. Rate-of-change/temporal-sensitivity detector: keywords + recency signals (pending M&A, guidance change, breaking news) → `temporal_sensitivity` flag with as-of requirement (FR-010; extended after retrieval in P26).
5. Prompts in `agent/prompts.py` (versioned constants).

ERROR HANDLING: LLM malformed output → one repair retry then deterministic heuristic fallback + flag.
TESTS: table-driven set of ≥30 queries (all 8 challenge queries verbatim + edge cases: "Analyze Amazon", private company, recent IPO, multi-company, ambiguous "the banks"); deterministic entity resolution tests; LLM tests via recorded structured outputs.
VALIDATION: GATE. ACCEPTANCE: all 8 challenge queries classified to expected types; ambiguous ones scored ≥ threshold. DOCS: `docs/query_analysis.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 22
TITLE: Query Disambiguation and Edge-Case Policy
============================================================
OBJECTIVE
Ask-or-assume decision with disclosed assumptions; edge-case handling.

READ FIRST: STD-READ (PRD §15; Blueprint §2).

REQUIREMENTS
1. `agent/disambiguation.py`: enumerate interpretations with probabilities, missing dimensions, plan-divergence estimate; decision rule ask iff ambiguity ≥ 0.75 AND interpretations diverge materially in required tools/entities (thresholds config), else assume.
2. Assumption objects rendered later into report "Scope & Assumptions"; alternatives listed; clarifying question generator (single concise question with options) for interactive mode; non-interactive auto-assume mode.
3. Policy handlers: private company (no SEC filings → proceed with non-SEC sources, cap confidence, disclose), newly IPO'd company (S-1/424B, short history flag, CO-3 exemption with disclosure), insufficient history, rapidly changing events (temporal flag → as-of stamps, recheck near end of run), incomplete API results (partial-data disclosure).
4. Default assumption pack for "What's happening with the banks?" per PRD §15 (configurable YAML `config/disambiguation_defaults.yaml`); also handles "Analyze Amazon" style (e-commerce vs AWS vs employer vs logistics) with stated primary interpretation.
5. Historical-context disambiguation hook using only *verified* reference facts in `config/reference_facts.yaml` (populated during Error Audit outputs; each fact with source URL).
6. `docs/challenges/challenge_6_disambiguation_logic.md` generator (documentation artifact required by Challenge 6) from decision records.

TESTS: threshold boundary tests; ask vs assume decisions on fixtures; policy handlers with real fixtures (private company e.g., a well-known private firm; a recent IPO); assumption rendering.
VALIDATION: GATE. ACCEPTANCE: banks query → assume path with disclosed alternatives; "Analyze Amazon" → primary interpretation + disclosure; private company path doesn't crash and never fabricates filings.
DOCS: `docs/disambiguation.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 23
TITLE: Planner
============================================================
OBJECTIVE
Produce validated, memory-aware research plans.

READ FIRST: STD-READ (PRD §16, §20; Blueprint §2–3). Depends P18–P22.

REQUIREMENTS
1. `agent/planner.py`: LLM planner producing `ResearchPlan` (steps with objective, tool candidates incl. fallbacks, expected outputs, depends_on, success criteria, priority, est_calls) from QueryProfile + assumptions + memory hits + episodic hints + tool availability/circuit states + budgets + template required sections.
2. `plan_validator`: DAG check, tool existence & enabled-state, budget fit (logical calls per ADR-007), template coverage (every required section has ≥1 producing step or declared gap), memory-satisfied steps marked, duplicate-step detection.
3. Tool-selection heuristics (PRD §20) encoded both in prompt and as validator lint (e.g., web_search used for structured numeric data without justification → warning).
4. Replan API `replan(state, reason)` producing `PlanRevision` (reason, delta) preserving completed steps.
5. Plan quality self-check hook feeding AB-3 rubric data.

ERROR HANDLING: invalid plan → up to 2 repair passes with validator feedback → deterministic template-based default plan (disclosed).
TESTS: valid/invalid plan fixtures; each of the 8 challenge queries yields plans covering expected tools/sections; memory hit marks step satisfied; replan preserves completed steps; budget fit failure triggers step pruning by priority.
VALIDATION: GATE. ACCEPTANCE: plan validator catches all seeded defects; challenge plans reference source-expected tools. DOCS: `docs/planner.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 24
TITLE: ReAct Execution Layer (Executor) and Guards
============================================================
OBJECTIVE
Bounded ReAct micro-loops per plan step with decision logging and loop guards.

READ FIRST: STD-READ (PRD §17, §55–57; Blueprint §2). Depends P05, P23.

REQUIREMENTS
1. `agent/core.py` executor: for the current step, run ≤3 Thought→Action→Observation iterations; Thought = structured decision record {need, chosen_tool, alternatives_rejected, expected_output, memory_checked}; tool call intents parsed by `agent/parser.py` (strict schema; malformed → repair once → fail step with error).
2. `recall_before_call` before every external call (P19); memory substitution recorded.
3. `agent/guards.py`: circular-reasoning guard (fingerprint of tool+canonical args, duplicates return cached and log; two repeats → request replan), premature-termination guard (coverage checklist), max iterations/steps/logical-call caps, tool-call budget from Budgets.
4. Observation summarization hooks to context manager; evidence handoff to normalizer (interface only until P27).
5. System prompt assembly with registry injection (only enabled tools, with descriptions) and constraints from source A7.1 adapted (no fabrication, cite, cross-reference numerics, report conflicts, no recommendations/predictions, budgets).

TESTS: deterministic executor runs with scripted LLM (test double) covering: success, retry-needed, duplicate call blocked, malformed intent repaired, budget exhaustion, memory substitution; decision record schema validity; guard unit tests.
VALIDATION: GATE. ACCEPTANCE: executor completes a mocked-tool plan with correct traces; duplicate calls never reach tools. DOCS: `docs/executor.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 25
TITLE: LangGraph StateGraph Assembly
============================================================
OBJECTIVE
Wire nodes into the graph of Blueprint §2 with checkpointing.

READ FIRST: STD-READ (PRD §12–13; Blueprint §2–3). Verify current LangGraph API from installed package docs — do not copy the source sample verbatim.

REQUIREMENTS
1. `graph/nodes.py` thin wrappers around agent/tool/memory functions (no business logic in nodes); `graph/build.py` builds StateGraph with all nodes; placeholders for synthesis/verification nodes call interfaces with `NotImplemented`-free minimal pass-through adapters that are clearly flagged in TECHNICAL_DEBT until P30/P31 (no fake results: pass-through produces an explicit `not_yet_implemented` degradation note).
2. `graph/checkpoint.py` SQLite checkpointer; `thread_id=session_id`; resume test.
3. Interrupt at clarification only; CLI entry `ara research` (typer) with flags (urgency, format, non-interactive, live, inject-faults profile, output dir).
4. Trace wiring: each node emits spans; state deltas logged.
5. Streaming progress via rich (optional).

TESTS: graph compiles; path tests with scripted LLM (happy path, clarification interrupt/resume, replan loop bound, budget-exhaust degrade); checkpoint resume after simulated crash.
VALIDATION: GATE; `ara research "Create a comprehensive profile of Microsoft Corporation..." --offline-replay` runs on cassettes producing a trace (report may be minimal at this stage).
ACCEPTANCE: end-to-end skeleton runs; traces valid. DOCS: `docs/graph.md` with diagram. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 26
TITLE: Conditional Routing, Replanning and Gap Checker
============================================================
OBJECTIVE
Complete routing logic: continue / replan / synthesize / degrade.

READ FIRST: STD-READ (PRD §16–17, §57; Blueprint §2).

REQUIREMENTS
1. `graph/routing.py`: `after_gap_check` decisions using coverage map, step statuses, restatement/segment-change signals, new-entity discoveries, temporal-sensitivity re-check, budget/circuit state; replan limits (max 3 revisions) with reasons.
2. `gap_checker` node: maps evidence to template sections; identifies missing data & low-confidence sections; self-reflection pass (source A7.2) generating gap list and optional extra steps within budget.
3. Degrade routing: when budgets/circuits prevent completion, mark sections `gap_disclosed` with DegradationNote and proceed.
4. Temporal-sensitivity re-check near end of run for flagged queries (refresh key volatile items if budget allows; stamp as-of).

TESTS: routing table tests for every branch; replan triggered by injected segment-change evidence; loop bounds; degrade path.
VALIDATION: GATE. ACCEPTANCE: all conditional edges covered by tests; no infinite loops under adversarial scripted LLM. DOCS update `docs/graph.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 27
TITLE: Evidence Normalization (entity, temporal, unit, metric)
============================================================
OBJECTIVE
Turn heterogeneous tool outputs into normalized `Evidence` records.

READ FIRST: STD-READ (PRD §32–33, §36; Blueprint §8; ERROR_LOG.md; config/source_tiers.yaml).

REQUIREMENTS
1. `synthesis/normalize/`: entity (SEC tables + aliases + product/exec dictionaries), temporal (`synthesis/temporal.py`: Gregorian, April–March, October–September, 52/53-week fiscal years; fiscal↔calendar mapping using company fiscal-year-end from submissions; as-of vs period-of-record), unit (scale/currency/percent vs bps; explicit FX as-of note), metric (canonical registry `config/metrics_registry.yaml` with aliases, GAAP/non-GAAP flag).
2. Extractors from each tool output type → Evidence (structured statements direct; text → LLM span-extraction with char spans and extraction_confidence; sentiment → sentiment Evidence).
3. Tier assignment from `config/source_tiers.yaml` (loaded, validated; weights configurable).
4. Incremental memory write hook (unverified) via P19.

TESTS: fiscal-period golden tests across Apple/Microsoft/NVIDIA fiscal calendars and an April–March company (real fiscal year-end data from fixtures); unit-scale ambiguity (thousands/millions/billions); percent vs bps; extractor span correctness (snippet contains the number); tier config validation.
VALIDATION: GATE. ACCEPTANCE: MSFT/NVDA statement Evidence has correct fiscal labels; text extraction always includes verifiable snippet; property test: normalization idempotent.
DOCS: `docs/normalization.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 28
TITLE: Conflict Detection
============================================================
OBJECTIVE
Detect true conflicts vs comparability differences.

READ FIRST: STD-READ (PRD §35–37; Blueprint §8).

REQUIREMENTS
1. `synthesis/engine.py` grouping by (entity, metric, period); tolerance config (default 1%; cross-source flag threshold per audited value); comparability checks (scope, basis, unit) before conflict declaration; qualitative/stance conflict detection (LLM stance classification constrained to evidence spans).
2. Restatement signal detection using multi-`filed` XBRL facts and later filings; cause candidates list.
3. Output `Conflict` records with cause_candidates and evidence IDs.

TESTS: synthetic evidence sets (in tests) plus real recorded restatement case; no-conflict for missing periods; rounding differences below tolerance; scope mismatch not flagged as conflict; stance-conflict cases.
VALIDATION: GATE. ACCEPTANCE: precision/recall on labelled fixture set ≥ documented thresholds (set thresholds, record numbers honestly). DOCS: `docs/synthesis.md` §detection. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 29
TITLE: Conflict Resolution
============================================================
OBJECTIVE
Implement the 6-step protocol (+ extensions) without averaging.

READ FIRST: STD-READ (PRD §38–39; Blueprint §8).

REQUIREMENTS
1. `synthesis/conflict_resolver.py`: ordered rules — comparability → temporal → restatement → tier rule (tie-break: primary over derived, newer as_of) → range presentation; residual uncertainty; `disclosure_text` templated.
2. `synthesis/confidence.py`: confidence = tier × extraction × corroboration − penalties (fallback, staleness, single-source); uncertainty propagation for calculations (conservative combination).
3. Triangulation with independence groups (`config/source_origins.yaml`); outcomes HIGH/RANGE/SINGLE_SOURCE.
4. Every resolution appended to state and trace with rationale (disagreement tracking).

TESTS: worked examples from Blueprint §8 as fixtures (illustrative values live only in tests); no-averaging property test (resolver never outputs a value not present in inputs unless computed via calculation record); independence-group tests; confidence monotonicity tests.
VALIDATION: GATE. ACCEPTANCE: every documented case yields expected method & disclosure; all decisions traceable. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 30
TITLE: Multi-Source Synthesis Engine (threads, alignment, insights)
============================================================
OBJECTIVE
Compose SynthesisBundle: narrative threads, sentiment–fact alignment, cross-source insights.

READ FIRST: STD-READ (PRD §33, §40–41; Blueprint §8). Depends P27–P29, P14.

REQUIREMENTS
1. `synthesis/sentiment_fact.py`: direction comparison with configured neutral band; divergence → Insight linked to evidence.
2. `synthesis/narrative.py`: thread building (chronological/thematic), thesis grounded in cited evidence (LLM constrained; every sentence has evidence IDs), ≥2 source types else labelled single-source, counter-evidence section.
3. Derived-analysis hooks: request calculations from calculation_engine (growth, margins) and attach CalcRecords; count original calculations for AD-3.
4. Insight generation rules (non-obvious cross-source implications, e.g., revenue growth vs customer-loss news; guidance vs risk factors), each labelled INTERPRETATION with premises listed.
5. Replace the P25 pass-through synthesizer node with the real engine; update TECHNICAL_DEBT.

TESTS: alignment cases; thread evidence-ID coverage 100%; insight premises resolvable; integration test synthesizing a recorded MSFT/AAPL/TSLA evidence set; no uncited sentence.
VALIDATION: GATE. ACCEPTANCE: bundle for fixture yields ≥5 cross-source instances and ≥1 alignment insight; every sentence traceable. DOCS: `docs/synthesis.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 31
TITLE: Fact Verification Pipeline
============================================================
OBJECTIVE
Full 11-stage verification with correction/removal.

READ FIRST: STD-READ (PRD §43, §55; Blueprint §10). Depends P16, P17, P30.

REQUIREMENTS
1. `verification/` modules: claims (structured + sweep extraction), classify, source mapping, numeric (unit/period/tolerance, recompute derived via calculation_engine), citations (exists in run; URL/accession actually retrieved; snippet supports; optional cached HEAD check), temporal, entity (SEC tables, cross-company contamination), contradiction (pairwise in-report and vs evidence; research-principles rules e.g., "strong growth" requires comparison to industry median — ARCH-004 [OPT]), confidence assignment, correction/removal, final assembly; `verification/policy.py` blocks investment recommendations/price predictions.
2. Correction loop max 2; unresolved failures removed; verification appendix data for report.
3. Replace the P25 pass-through verifier node.
4. Determinism first; LLM entailment second and never overrides a deterministic numeric mismatch.

TESTS: seeded-error suite (in tests): wrong number, wrong period, wrong entity, invented citation, unit slip, contradiction, recommendation language, single-source numeric — each must be caught; clean draft passes untouched; loop bound; policy block.
VALIDATION: GATE. ACCEPTANCE: 100% of seeded errors caught (report per-class rates); no numeric claim survives without evidence/calc ID. DOCS: `docs/verification.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 32
TITLE: Error Handling Framework (classification and dispatch)
============================================================
OBJECTIVE
Central error classifier and recovery dispatcher.

READ FIRST: STD-READ (PRD §46; Blueprint §9). Depends P04, P05.

REQUIREMENTS
1. `agent/error_handler.py`: map exceptions/status codes/validation failures → `ErrorClass` (transient, quota, permanent-auth, malformed, stale, missing, contradictory, reasoning) → recovery action; `ErrorRecord` creation with recovered flag (feeds AB-2).
2. Detection rules table in `config/error_policy.yaml` (status → class, retry eligibility, confidence penalty).
3. Integration into registry pipeline replacing hooks (retry/breaker/fallback hooks call the next prompts' implementations).

TESTS: exhaustive mapping table tests; unknown error defaults safe; ErrorRecord completeness.
VALIDATION: GATE. ACCEPTANCE: every row of Blueprint §9 matrix has a classification test. DOCS: `docs/error_handling.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 33
TITLE: Retry, Exponential Backoff and Jitter
============================================================
OBJECTIVE
Concrete retry policy per source A4.3.

READ FIRST: STD-READ (PRD §47–50; ERROR_LOG.md).

REQUIREMENTS
1. tenacity-based (or equivalent) async retry: initial delay 1s, ×2 growth, max 5 retries, additive jitter uniform 0–500 ms, `Retry-After` honoured, cap configurable, retry only transient classes, per-tool overrides in config, injectable clock/RNG/sleep.
2. Timeouts per tool (connect/read) and global deadline awareness (do not retry past task deadline).
3. Attempt records (n, delay, jitter, outcome) to trace; attempt budget separate from logical-call budget (ADR-007).
4. Replace placeholder retry in LLM adapters (P02 debt).

TESTS: exact delay sequence with fake clock/RNG (1,2,4,8,16 + jitter bounds); Retry-After precedence; non-transient no-retry; deadline cutoff; LLM adapter uses same policy.
VALIDATION: GATE. ACCEPTANCE: measured sleep schedule matches spec; zero real sleeps in tests. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 34
TITLE: Fallback Chains
============================================================
OBJECTIVE
Config-driven fallback chains with confidence penalties and disclosure.

READ FIRST: STD-READ (PRD §52; Blueprint §6 chains).

REQUIREMENTS
1. `agent/fallback_chains.py` + `config/fallbacks.yaml`: ≥2 fallbacks per primary tool (Blueprint §6 lists); chain executes on classified failures/BudgetExceeded/open circuit; result normalization to same output model; `confidence_penalty` and `tier` adjustments; `ToolResult.status=fallback` with `served_by`.
2. Transparent logging of every fallback and reduced confidence (source A4.3) + DegradationNote when quality materially lower (e.g., 8-K release instead of transcript).
3. AB-2 accounting: error "recovered" iff a fallback or retry yielded acceptable data.
4. Chain exhaustion → step-level degradation (no fabricated data).

TESTS: each tool's chain traversed via injected faults; penalty application; exhaustion path; disclosure rendered in report data; property: ordering respected.
VALIDATION: GATE. ACCEPTANCE: all 12 tools have chain config validated by test (≥2 fallbacks where meaningful; pure local tools justified in ADR). DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 35
TITLE: Circuit Breaker
============================================================
OBJECTIVE
Per-tool circuit breaker integrated into the pipeline.

READ FIRST: STD-READ (PRD §53; Blueprint §9).

REQUIREMENTS
1. `agent/circuit_breaker.py`: CLOSED/OPEN/HALF_OPEN; open on N consecutive failures (default 3) or >50% failures in last 10 calls; cooldown default 30s; single-probe half-open; thread/async safe; state in ResearchState + persisted per session; trace events on transitions.
2. Registry integration: open circuit → skip directly to fallback chain without consuming retries; planner receives circuit states.
3. Cross-tool cascade protection: global "many tools failing" signal triggers degraded mode.

TESTS: state machine transitions with fake clock; concurrency; skip-to-fallback behaviour; cascade signal; half-open success/failure paths.
VALIDATION: GATE. ACCEPTANCE: all transitions covered; retries not consumed while open. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 36
TITLE: Graceful Degradation Protocol
============================================================
OBJECTIVE
Transparent partial reports; never fabricate.

READ FIRST: STD-READ (PRD §54; source A4.3 protocol items 1–4).

REQUIREMENTS
1. `agent/degradation.py`: DegradationNote creation (section, cause, tools tried, impact, user suggestion); section completeness flags; confidence downgrades; suggested alternative approaches per gap type (config).
2. Reporter integration: "Data Limitations" section, per-section banners, exec-summary caveat when critical sections incomplete.
3. Ensure the synthesizer/drafter refuses to generate claims for gap sections (prompt + verifier enforcement).

TESTS: total tool failure e2e (scripted) yields disclosed partial report with zero fabricated numbers (verifier confirms); suggestions rendered; exec-summary caveat logic.
VALIDATION: GATE. ACCEPTANCE: seeded all-tools-down run produces valid honest report. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 37
TITLE: Full Report Pipeline Integration
============================================================
OBJECTIVE
End-to-end run: query → final verified report + metrics-ready artifacts.

READ FIRST: STD-READ (all PRD §12–58). Depends P25, P30, P31, P36, P17.

REQUIREMENTS
1. Drafter node: builds ReportDoc from SynthesisBundle + templates with claim-level evidence links; scenario/outlook sections with explicit assumptions labelled INTERPRETATION; no recommendations.
2. Reporter node finalization: citations, bibliography, disclosures, verification appendix, methodology section (tools used, fallbacks, memory hits), data limitations, confidence summary; outputs `results/<run>/report.md`, `trace.jsonl`, `state.json`.
3. Memory write-back: finalize semantic (verified) + episodic episode.
4. Formats: executive_brief, data_table, risk_alert via templates and depth scaling.
5. `scripts/run_challenge.py` generic runner (query, options, seed, replay/live, injection profile, output dir).

TESTS: offline replay E2E for Challenge 1 query (cassettes): all sections present, every claim traced, trace valid; format variants; write-back verified; live E2E marked `@live`.
VALIDATION: GATE; `python scripts/run_challenge.py --challenge 1 --offline-replay`.
ACCEPTANCE: complete report artifacts produced without fabricated content; verification appendix consistent. DOCS: README quick-start real. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 38
TITLE: Evaluation Framework and Metric Specifications
============================================================
OBJECTIVE
Define all 22 metrics + scoring frameworks as data and implement the runner.

READ FIRST: STD-READ (PRD §61–65; Blueprint §11; ERROR_LOG.md — any metric-formula finding governs).

REQUIREMENTS
1. `evaluation/metric_specs.yaml`: for each of the 22 source metrics (FA-1..5, CO-1..4, AD-1..4, CS-1..4, AB-1..5): id, name, category, definition, formula, inputs, calculation method, expected range, target (from source), automated vs judge, limitations, implementation location, test strategy. Where the source's stated formula text disagrees with its own definition or mathematics, follow the verified definition from ERROR_LOG.md and record the correction.
2. `evaluation/scoring.py`: per-challenge 700-point matrix (Accuracy/Completeness/Insight/Architecture per source B3.1), RQB weights (40/35/25), mapping from metrics → dimensions documented and configurable; `evaluation/badges.py` (B3.2 badge rules).
3. Runner: `evaluation/run_eval.py` computing all metrics for a run directory; results JSON + markdown.
4. Edge-case semantics: None with reason instead of silent 0/1.

TESTS: spec completeness test (all 22 present with all fields); scoring arithmetic (matrix sums equal source totals); badges logic on synthetic result sets.
VALIDATION: GATE. ACCEPTANCE: spec loads/validates; runner executes on P37 output producing placeholders only for judge metrics (clearly marked pending P40). DOCS: `docs/evaluation.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 39
TITLE: Automated Metrics Implementation
============================================================
OBJECTIVE
Implement deterministic metrics.

READ FIRST: STD-READ; `evaluation/metric_specs.yaml`.

REQUIREMENTS
1. FA-1 numeric accuracy vs evidence store *and* independent authoritative re-fetch sample; FA-2 citation accuracy (exists in run, retrieved, snippet supports; optional live reachability); FA-3 temporal accuracy (period labels vs evidence); FA-4 entity accuracy (tables); FA-5 hallucination (claims without evidence/calc/trace provenance — count and rate); CO-1 section coverage (template); CO-2 source-type diversity; CO-3 temporal coverage (years spanned by cited data); CO-4 risk-factor coverage (map report risks to 10-K risk-factor chunks via embedding + verified matching, record method limits); AD-2 cross-source instances (threads/insights with ≥2 source types); AD-3 original calculation count (CalcRecords cited); AD-4 forward-looking section count (labelled sections); CS-2 internal consistency (contradiction checker); CS-4 formatting checks (template, headers, tables/charts, length); AB-1 tool efficiency (= useful calls / total calls; useful = result cited in final report); AB-2 error recovery (recovered/total errors); AB-4 memory utilization (= memory hits / total external API calls); AB-5 latency.
2. Each metric returns `MetricResult` with inputs reference for audit.

TESTS: each metric on hand-built runs with known answers (including zero-denominator cases); AB-1/AB-4 direction sanity (more memory hits → higher AB-4); FA-5 detects injected uncited claim.
VALIDATION: GATE. ACCEPTANCE: all automated metrics pass known-answer tests; run on P37 output. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 40
TITLE: LLM-as-Judge Metrics
============================================================
OBJECTIVE
Rubric-based judge for qualitative metrics.

READ FIRST: STD-READ (PRD §65).

REQUIREMENTS
1. `evaluation/judge.py` + `evaluation/rubrics/*.yaml`: rubrics with 1–5 anchors for CS-1 logical flow, CS-3 exec summary quality (compare with body), AD-1 insight density (count non-obvious observations, per page), AB-3 planning quality (plan + revisions), plus judge-assisted parts of FA-3, CO-4, AD-4, CS-4 where specified.
2. Protocol: temperature 0, 3 samples median, structured rationale, judge model from a different family than generator when available; cache judgments; record judge model/version.
3. Calibration: run judge on gold benchmark reports (P41) and record agreement; document bias risks and limitations honestly.
4. Judge never sees system identity; anti-injection wrapper for report text.

TESTS: rubric schema; determinism with recorded judge outputs; median logic; prompt-injection-in-report test; calibration harness on fixtures.
VALIDATION: GATE. ACCEPTANCE: judge metrics computed for P37 output; limitations documented. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 41
TITLE: Benchmark Infrastructure, Dashboard and Evaluation Report Generator
============================================================
OBJECTIVE
Gold benchmark handling + dashboard + reporting.

READ FIRST: STD-READ (PRD §66; source D2 Day 11).

REQUIREMENTS
1. `evaluation/benchmarks/` schema + validator for gold summaries (Microsoft, Apple, Tesla): key facts with accession/URL citations, required themes, risk factor list reference. **Do NOT invent gold content.** Generate `evaluation/benchmarks/README.md` + templates + checklist instructing the user how to author gold summaries from primary filings; implement ingestion/validation; include a user task in PROGRESS "USER ACTION REQUIRED".
2. Benchmark comparison metrics: coverage of gold key facts, numeric agreement, theme overlap, judge pairwise comparison.
3. `evaluation/dashboard.py`: HTML + markdown dashboard across challenges × metrics × versions; `results/evaluation_report.md` generator (strengths/weaknesses analysis placeholders filled from data only).
4. Attribution report (`evaluation/attribution.py`): tool contribution to accuracy (cited evidence share), synthesis strategies producing insights.

TESTS: gold validator rejects uncited facts; comparison math; dashboard renders from synthetic results; attribution correctness.
VALIDATION: GATE. ACCEPTANCE: pipeline runs end-to-end on P37 output with gold template stubs flagged "NOT AUTHORED" (metrics requiring gold show NOT_AVAILABLE). DOCS update. PROGRESS standard (list USER ACTION). STOP.
