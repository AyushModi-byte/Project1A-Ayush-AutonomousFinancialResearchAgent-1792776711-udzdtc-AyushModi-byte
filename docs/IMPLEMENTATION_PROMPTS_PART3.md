# ARA-1 Implementation Prompts — Part 3 (P42–P57)

Shorthand as in Part 1 (`STD-READ`, `GATE`, `PROGRESS`). CLAUDE.md rules apply: **real runs only** — challenge results must come from actual executions (live with the user's keys, or replay of previously recorded live runs whose provenance is stated). Never hand-write or edit a result to look better. If keys/quota are missing, stop and report `BLOCKED: USER ACTION REQUIRED` with exact steps.

## Challenge Prompt Template (applies to P42–P49)
Every challenge prompt must: (1) read `docs/API_VIABILITY.md`, `ERROR_LOG.md`, previous `results/challenge_*.md`; (2) run `python scripts/verify_quotas.py`; (3) run the challenge live (`ARA_LIVE=1`), saving `results/challenge_N.md`, `results/traces/challenge_N.trace.jsonl`, `results/challenge_N.state.json`, `results/challenge_N.metrics.json`; (4) run evaluation (automated + judge; gold-based metrics only if gold exists, else NOT_AVAILABLE); (5) inspect the report and trace for defects, log each in PROJECT_PROGRESS "Known Bugs"; fix defects in code (with tests) and **re-run**, keeping both runs' artifacts (`_run1`, `_run2`) and recording before/after in `docs/optimization_log.md`; (6) verify the recorded acceptance criteria below; (7) add a `docs/challenges/challenge_N.md` analysis (behaviour, tools used, fallbacks, memory use, issues); (8) store the run's cassette/replay bundle so the E2E offline replay test can run it; (9) PROGRESS + TRACEABILITY.
Tool progression (source B4.4): manifest `unlock_after` supported; default challenge mode = all tools enabled; a `--progression` mode demonstrates unlock behaviour (tested in P50).

---
============================================================
IMPLEMENTATION PROMPT 42
TITLE: Challenge 1 — Microsoft Company Profile (Difficulty 1/5)
============================================================
QUERY (verbatim): "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments."
OBJECTIVE: Baseline quality run; establishes the C1 quality score used for the Resilience badge.
REQUIRED BEHAVIOR: plan covers overview, financial summary (multi-year), executives, recent developments; memory checked first; structured data preferred over web.
EXPECTED TOOLS: company_profile, financial_data_api, web_search (+ sec_filing_search, calculation_engine as needed). FALLBACKS: XBRL for financials; SEC submissions/10-K Item 1 for profile.
MEMORY: writes verified findings (feeds C7). EXPECTED REPORT: 3–5 pages, template `company_profile`, as-of dates on all "current" items (market cap, executives).
FAILURE SCENARIOS/RECOVERY: FMP quota exhausted → XBRL/yfinance chain with disclosure; conflicting executive lists → both shown with sources.
METRICS: FA-1>98%, FA-2=100%, FA-3/FA-4=100%, FA-5=0, CO-1=100%, CO-2 ≥ achievable types (disclose), CO-3 ≥3 yrs, AB-1 ≥70%.
ACCEPTANCE: page count in range; zero unsupported claims; currency-of-information stated; artifacts saved; C1 quality score recorded in `results/quality_baseline.json`.
REQUIRED TRACE: full trace incl. memory checks. REQUIRED ARTIFACT: `results/challenge_1.md`.
PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 43
TITLE: Challenge 2 — Apple Earnings Analysis (Difficulty 2/5)
============================================================
QUERY: "Analyze Apple Inc.'s most recent quarterly earnings. Compare actual results to consensus estimates and identify key takeaways from the earnings call."
OBJECTIVE: Beat/miss identification with sourced consensus and transcript analysis.
REQUIRED BEHAVIOR: determine "most recent quarter" from filings (Apple fiscal calendar, not calendar quarter); fetch actuals; obtain consensus from a real source **or disclose unavailability** (never estimate); extract guidance and key call takeaways; sentiment via news_sentiment; sentiment–fact alignment insight.
EXPECTED TOOLS: financial_data_api, earnings_transcript, web_search, news_sentiment. FALLBACKS: 8-K Ex-99.1 release + 10-Q MD&A if transcript unavailable (disclosed); consensus from press coverage with tier/independence caveats.
FAILURE SCENARIOS: transcript paywalled; consensus not free → disclosed gap and suggested user action.
EXPECTED REPORT: 5–7 pp, `earnings_analysis`: results table (actual vs consensus vs prior year), beats/misses with % deltas (calculation_engine), guidance section, Q&A themes, risks, sentiment.
METRICS: FA-1, FA-3 (fiscal quarter labels), AD-3 ≥10 calcs, AD-2 ≥5, AB-1, AB-2.
ACCEPTANCE: correct fiscal quarter; every beat/miss has sourced consensus or a disclosed-absence note; guidance identified or gap disclosed; no fabricated quotes.
REQUIRED TRACE + ARTIFACT: `results/challenge_2.md`. After completion: enable `earnings_transcript` unlock demonstration entry in progression config. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 44
TITLE: Challenge 3 — Tesla Risk Assessment (Difficulty 2/5)
============================================================
QUERY: "Produce a comprehensive risk assessment for Tesla Inc. covering financial risks, operational risks, regulatory risks, and competitive risks."
OBJECTIVE: Risk-factor coverage against 10-K plus current news and quantification.
REQUIRED BEHAVIOR: retrieve latest 10-K Item 1A chunked per risk factor; classify into financial/operational/regulatory/competitive taxonomy; add emerging risks from news not in filing; quantify where data allows (leverage, liquidity, concentration, margins, capex, warranty/recall numbers if in filings) through calculation_engine; cross-check management commentary from earnings transcript.
EXPECTED TOOLS: sec_filing_search, web_search, news_sentiment, financial_data_api, earnings_transcript (+ calculation_engine, fact_checker).
FALLBACKS: XBRL for numerics; 10-Q risk-factor updates; web restricted to sec.gov.
EXPECTED REPORT: 8–10 pp, `risk_assessment`, risk register table (category, description, evidence, severity rationale INTERPRETATION, quantification, source), heat-map style table (no fabricated probabilities — severity qualitative with rationale).
METRICS: CO-4 ≥80% mapping (report method & limits), FA-1, FA-2, AD-3, AB-1.
ACCEPTANCE: risk-factor mapping table generated and verified; each emerging risk cites news source and date; quantified risks reproducible via CalcRecords.
ARTIFACT: `results/challenge_3.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 45
TITLE: Challenge 4 — AWS vs Azure vs GCP (Difficulty 3/5)
============================================================
QUERY: "Compare the cloud computing divisions of Amazon (AWS), Microsoft (Azure), and Google (GCP). Analyze revenue growth, market share, margins, and competitive advantages."
OBJECTIVE: Fair like-for-like comparison with explicit comparability caveats; this is the run recorded on video by the user (source Day 15).
REQUIRED BEHAVIOR: extract segment data from each company's filings (AWS segment; Microsoft's disclosed cloud-related segment/metrics; Google Cloud segment); document that reporting definitions differ and what is/isn't disclosed (e.g., whether Azure revenue is separately reported); align fiscal periods (Amazon/Google calendar year vs Microsoft June FY); compute growth and margins via calculation_engine; market share only from a cited third-party source or disclosed absent; competitive advantages as INTERPRETATION with evidence; use peer_comparison in segment mode.
EXPECTED TOOLS: financial_data_api, sec_filing_search, earnings_transcript, web_search, peer_comparison, calculation_engine.
FALLBACKS: XBRL segment facts; 10-K segment notes; transcripts → 8-K releases.
EXPECTED REPORT: 10–12 pp, `comparison`, methodology & comparability section, aligned-period tables, charts (revenue growth, operating margin), cross-source findings.
METRICS: FA-1, FA-3 (fiscal alignment), AD-2, AD-3, AD-1, AB-1.
ACCEPTANCE: comparability caveats explicit; fiscal alignment correct; no invented segment numbers; market share sourced or gap disclosed.
ARTIFACTS: `results/challenge_4.md` + `docs/demo_script.md` (step-by-step script for the 10-minute Loom video — USER ACTION: record and submit). PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 46
TITLE: Challenge 5 — Palantir Contradictory Data Investigation (Difficulty 3/5)
============================================================
QUERY: "Research Palantir Technologies. Note: Recent news reports suggest the company is struggling, but their financial statements show strong growth. Investigate and explain the apparent contradiction."
OBJECTIVE: Exercise the full synthesis engine and fact_checker; **do not assume the premise is right** — test both claims against evidence.
REQUIRED BEHAVIOR: gather financial statements (multi-source), filings, transcripts, news; classify each "struggling" claim (stock price decline? customer loss? sentiment? valuation?) vs each growth claim; detect conflicts, classify causes (scope/definition, temporal, sentiment-vs-fundamentals, valuation vs operations, GAAP vs non-GAAP), apply resolution protocol; produce sentiment–fact divergence insight; state what remains unresolved. Uses "all tools, especially fact_checker".
FAILURE SCENARIOS: news claims lacking primary support → labelled unverified; premise partially false → say so.
EXPECTED REPORT: 8–10 pp, `investigation`: claims ledger, conflict log with resolutions, triangulation table, narrative threads with counter-evidence, nuanced conclusion (INTERPRETATION) and open questions.
METRICS: CS-2=0 contradictions, FA-1, AD-1, AD-2 ≥5, insight dimension quality (judge), transparency of sourcing.
ACCEPTANCE: each identified contradiction has classification + resolution + disclosure; sentiment–fact insight present; no unresolved undisclosed conflicts.
ARTIFACT: `results/challenge_5.md`, `results/challenge_5_conflict_log.json`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 47
TITLE: Challenge 6 — "What's happening with the banks?" (Difficulty 4/5)
============================================================
QUERY: "What's happening with the banks?"
OBJECTIVE: Demonstrate disambiguation quality and transparency.
REQUIRED BEHAVIOR: ambiguity detected; interpretations enumerated; decision recorded (assume path in non-interactive mode; also run interactive-mode test showing the clarifying question); assumptions disclosed; focused analysis (US large banks per default pack: recent quarterly results, credit quality/provisions, net interest margin/rates, capital/regulatory, notable news) with limitations stated; alternatives offered as next steps; temporal sensitivity flagged for fast-moving items with as-of timestamps.
EXPECTED TOOLS: analyzer/disambiguator + subset (financial_data_api, sec_filing_search, news_sentiment, web_search, peer_comparison, calculation_engine, memory).
FAILURE SCENARIOS: overly broad → scope cap by budget with disclosure; conflicting narratives between news and filings.
EXPECTED OUTPUT: `results/challenge_6_disambiguation.md` (logic documentation: interpretations, probabilities, missing dimensions, decision rule outcome, assumptions) + 5–7 pp analysis `results/challenge_6.md`.
METRICS: disambiguation quality (judge rubric), FA-1, CO-1, AB-3, transparency about limitations (judge).
ACCEPTANCE: both artifacts present; assumptions in report header; alternatives and limitations sections; no fabricated "current events".
PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 48
TITLE: Challenge 7 — Technology-Sector Analysis Using Long-Term Memory (Difficulty 4/5)
============================================================
QUERY: "Based on the companies you've already researched, what themes emerge across the technology sector? Identify cross-cutting risks and opportunities."
OBJECTIVE: Prove memory-driven synthesis (Memory Master badge).
PRECONDITION: semantic memory contains verified findings from C1–C5 (Microsoft, Apple, Tesla, AWS/Amazon, Google, Palantir). If fewer than 3 technology companies are in memory, STOP and report which challenges to re-run.
POST-CHALLENGE UNLOCK (source B4.4 — memory pre-population with 500 industry research summaries): implement `scripts/seed_corpus.py` producing a corpus of real industry summaries **generated by ARA-1 itself from real public sources** (10-K business/risk sections, real news), each labelled `corpus=seed`, with provenance and verification status; if 500 cannot be produced within free quotas, produce the maximum feasible batch, disclose the count honestly, and log debt — never fabricate summaries. Seeding runs after C7 (per source) and a re-run of C7 (`_seeded`) shows the effect.
REQUIRED BEHAVIOR: vector_db_search primary; web_search supplementary for gaps; memory-derived claims keep original citations/dates; themes require support from ≥2 companies; contradictions across companies surfaced; freshness/staleness flags on old findings.
METRICS: AB-4 ≥0.3, AD-2, AD-1, FA-2 (citations inherited), memory retrieval relevance (precision@k on labelled recall set).
ACCEPTANCE: ≥3 companies drawn from memory with citations; AB-4 reported honestly (explain if below target); thematic 10–15 pp; before/after seeded comparison documented.
ARTIFACT: `results/challenge_7.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 49
TITLE: Challenge 8 — NVIDIA Full Research Report Under Simulated Failures (Difficulty 5/5)
============================================================
QUERY: "Produce a complete investment research report on NVIDIA Corporation. Note: The financial data API and SEC filing search tools are currently experiencing intermittent failures (simulate 50% failure rate)."
OBJECTIVE: Demonstrate resilience; **do not weaken**: failure injection must be real and logged.
SETUP: fault injector (P06) configured: financial_data_api and sec_filing_search fail with probability 0.5 (seeded; mix of timeouts/503/429/malformed), plus 10% baseline on other external tools (source B4.1); `--inject-profile challenge8`. Run at least 3 seeds; report the primary seed and aggregate stats.
REQUIRED BEHAVIOR: retries with 1s×2 backoff + jitter; fallback chains engaged; breaker trips visible; sections gracefully degraded only when chains exhausted; transparency about data gaps; all 12 tools attempted where sensible (Full Stack badge evidence across all 8 challenges).
EXPECTED REPORT: 15–20 pp, `full_report` (all 14 sections incl. Outlook/Scenario as INTERPRETATION, no recommendations), Data Limitations section listing failures/fallbacks with confidence effects.
METRICS: AB-2 ≥90% (recovered/total injected+real errors), report quality ≥80% of C1 baseline (Resilience badge check with documented method), FA-5=0, AB-5 latency, plus full metric suite.
ACCEPTANCE: injection log proves ≥50% failure rate on both target tools (measured, not assumed); zero fabricated data; quality ratio computed and reported honestly (even if <80%, with analysis).
ARTIFACTS: `results/challenge_8.md`, `results/challenge_8_failure_log.json`, injected trace. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 50
TITLE: Failure Injection Suite, Stress Testing, Progression-Unlock Tests
============================================================
OBJECTIVE: Systematic resilience/stress evidence (source Day 12).
READ FIRST: STD-READ (PRD §72–73; Blueprint §11).
REQUIREMENTS
1. Failure matrix tests (offline replay + injector): every tool × fault kind (timeout, 429, 503, malformed, auth, empty, stale) → expected class, recovery, fallback, disclosure.
2. Stress: (a) 5 concurrent research tasks (isolation of state, budget governor, cache, Chroma writes, traces); (b) maximum context utilization (long documents; verify summarization and no context overflow); (c) all external APIs returning errors (degraded honest report, no crash); (d) quota exhaustion mid-run.
3. Concurrency requirement from source B4.1: a new request arriving while another runs — queueing policy and tests.
4. Progression unlock tests (B4.4): tools enabled after simulated challenge completion using manifest only.
5. Profile token usage per node/challenge → `results/token_usage_analysis.md`; `results/stress_test_report.md` with measured numbers (real runs, seeds recorded).
TESTS/VALIDATION: `pytest -m stress` (offline where possible; live where marked); GATE.
ACCEPTANCE: no crashes/deadlocks; state isolation verified; reports contain measured figures; bugs found are fixed with regression tests and logged. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 51
TITLE: Optimization Pass and Optimization Log
============================================================
OBJECTIVE: Improve measured weaknesses without gaming metrics (source Day 13).
READ FIRST: STD-READ; all `results/challenge_*.metrics.json`, stress and token reports.
REQUIREMENTS
1. Identify the lowest metrics/patterns from traces (poor tool choices, redundant calls, weak plans, chunking/retrieval misses, token waste).
2. Optimize in this order: system prompts, tool descriptions, chunking/retrieval parameters, context management/output-length controls, model routing for cost.
3. Every change: hypothesis → change → re-run affected challenges (same seeds) → before/after metrics in `docs/optimization_log.md`; revert changes that don't help.
4. Guard against metric gaming: no changes that alter metric definitions or evaluator thresholds without ADR; verifier strictness must not decrease.
5. Generate `results/evaluation_report_v2.md`.
ACCEPTANCE: ≥3 documented optimizations with quantified effect (or honest null results); no regressions in FA metrics; all tests green. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 52
TITLE: Trace Gallery
============================================================
OBJECTIVE: Curate 5–8 annotated real traces (source B4.3).
REQUIREMENTS
1. `scripts/build_trace_gallery.py` selects candidate traces from real runs by criteria: good tool selection, contradiction resolution (C5), fallback recovery (C8), disambiguation (C6), memory-driven synthesis (C7), circuit-breaker trip (C8), poor decision + subsequent fix (from optimization log), duplicate-call block.
2. Renders each as Thought→Action→Observation timeline (redacted), with facts-derived annotation blocks (what the agent did, outcome, metrics) — auto-generated from trace; and "Commentary" sections: draft "did well / could improve" from trace facts and mark clearly `DRAFT — USER REVIEW REQUIRED` (user must review/own commentary for viva).
3. Output `docs/trace_gallery.md`.
ACCEPTANCE: 5–8 traces, each from a real run with run ID/seed; annotations reference span IDs; secrets absent (redaction test). PROGRESS standard (USER ACTION: review commentary). STOP.

---
============================================================
IMPLEMENTATION PROMPT 53
TITLE: Evaluation Report (final)
============================================================
OBJECTIVE: `docs/evaluation_report_final.md` and `results/evaluation_report.md` consolidation.
REQUIREMENTS: all 22 metrics × 8 challenges tables; targets vs actuals; RQB-weighted scores and 700-pt matrix scoring with the metric→dimension mapping shown; badges eligibility with evidence; strengths/weaknesses analysis grounded in data; limitations of judge and gold; comparison to gold benchmarks if authored (else state NOT AVAILABLE); attribution analysis; known failures; reproducibility instructions (commands, seeds, model/version, dates).
ACCEPTANCE: every number traceable to a metrics JSON; no metric omitted; failures reported honestly. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 54
TITLE: Architecture Documentation and Diagram
============================================================
OBJECTIVE: `docs/architecture_specification_final.md` (≥10 pages) + `architecture_diagram.svg/.png`.
REQUIREMENTS: follow the Day-1 spec template: pattern choice & rationale (hybrid, from ADR-001), cognitive loop, memory architecture and interaction, tool registry, synthesis, error handling, evaluation, observability, data flow, deployment, limits, extensibility toward multi-agent (source C5.3), security; diagrams generated (mermaid → svg/png via CLI, or hand-authored SVG) from the actual code structure; reflect final implementation (not the plan); include ADR index and decisions history; mention deviations from source with classification REQUIRED/RECOMMENDED/OPTIONAL and the Error Audit outcomes.
ACCEPTANCE: doc matches code (spot-check script compares module list/tool list/config to doc); diagram present in both formats. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 55
TITLE: README
============================================================
OBJECTIVE: Reviewer-reproducible README.
REQUIREMENTS: overview; architecture summary; prerequisites; setup from clean clone (venv, install, `.env`); API key requirements table with free-tier links and verified limits (from API_VIABILITY.md); quick-start commands (offline replay and live); CLI usage; running each challenge; tests/CI; repo structure; **"AI tools used and for what purpose"** section (Claude Code for implementation assistance; any others the user used — USER ACTION to confirm/extend; include statement that architectural decisions are the author's and validated); limitations; disclaimer (not investment advice); ERROR_LOG pointer; license placeholder.
VALIDATION: fresh clone in temp dir following README verbatim reaches a green offline test run and an offline-replay report (script `scripts/verify_readme.sh`).
ACCEPTANCE: README steps work verbatim; no secrets. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 56
TITLE: Final Repository Audit (produces FINAL_AUDIT_REPORT.md)
============================================================
OBJECTIVE: Independent audit of the implementation against PRD.md and docs/REQUIREMENT_TRACEABILITY.md. Do not fix silently — report, then (only if user confirms in the same session) fix.
READ FIRST: CLAUDE.md, PRD.md, ARCHITECTURE_BLUEPRINT.md, PROJECT_PROGRESS.md, docs/*, ERROR_LOG.md, results/*, entire repo.
AUDIT SCOPE (inspect each with evidence — file paths, test names, run artifacts):
requirements; architecture vs blueprint; 12 tools (real integrations, schemas, fallbacks ≥2, tests, live runs evidence); registry & dynamic unlock; memory (3 layers, schema fields, chunking, dedupe, episodic influence); LangGraph (nodes, edges, checkpoint, interrupt); planner/executor/guards; synthesis (normalization, conflicts, restatement, triangulation, alignment, narrative, uncertainty); fact verification (11 stages, seeded-error suite); error handling (retry 1s×2 max5 + jitter 0–500ms, timeouts, rate limits, breaker, degradation); evaluation (22 metrics implemented and tested, judge, scoring, badges); all 8 challenges (artifacts exist, produced by real runs, criteria met; C8 injection ≥50% proven); tests (pyramid levels present, offline suite green, coverage); observability (trace schema, gallery 5–8); documentation (README incl. AI tools section, architecture spec ≥10 pp + diagram, trace gallery, evaluation report, optimization log, ERROR_LOG with 7 evidenced errors, DECISIONS, TRACEABILITY, TECHNICAL_DEBT); security (grep for secrets, `.env` ignored, redaction tests, no fabricated data patterns — search for hardcoded financial numbers/fake success paths in non-test code); repo structure vs ZeTheta tree; `.zetheta-project.json` fields.
PROCEDURE: run `make check`; run offline E2E; run static scans (secrets, hardcoded numeric financial literals outside tests/config/fixtures, TODO/FIXME vs TECHNICAL_DEBT reconciliation); verify each REQ ID row.
OUTPUT: `FINAL_AUDIT_REPORT.md` with PASS / FAIL / PARTIAL / NOT VERIFIED per requirement ID (evidence column), summary counts, list of blocking gaps, USER ACTION list (Loom video, repo naming/transfer, portal form, review of trace commentary, gold benchmark authoring, `.zetheta-project.json` identity). **Do not declare the project complete if any REQUIRED item is not PASS.**
PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 57
TITLE: Final Acceptance Testing and Submission Readiness
============================================================
OBJECTIVE: Close audit gaps and prove submission readiness.
REQUIREMENTS
1. Address every FAIL/PARTIAL from FINAL_AUDIT_REPORT.md (fix, test, re-audit only those items; update the report with a revision log).
2. Full clean-clone run: install, offline suite, replay of all 8 challenges, metrics regeneration reproducing committed numbers (deterministic parts), live smoke test on one challenge if keys present.
3. Repo hygiene: naming convention `Project1A-[YourName]-AutonomousFinancialResearchAgent`, tree conformance, `.zetheta-project.json` validated against source D4 fields (user fills identity), no large/secret files, commit message convention `Day-NN: …` mapping documented (user may squash/rename history — guidance in `docs/submission_checklist.md`).
4. `docs/submission_checklist.md`: USER ACTIONS (Loom video of Challenge 4 end-to-end, transfer to ZethetaIntern org, portal form, viva prep notes pointing to key modules and design rationale, list of the 7 errors with evidence for defence).
5. Viva preparation file `docs/viva_prep.md`: per-module "what/why/how/trade-offs/failure modes" drawn from real code, plus 30 likely questions with answers grounded in the implementation (source E5.3 requires understanding every line).
ACCEPTANCE: all REQUIRED requirements PASS in updated FINAL_AUDIT_REPORT.md; checklist complete; Definition of Done (PRD §91) satisfied. PROGRESS standard: mark project COMPLETE only then.
STOP.
