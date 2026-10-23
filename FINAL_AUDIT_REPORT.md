# Final audit report

Audit of ARA-1 against `PRD.md` and `docs/REQUIREMENT_TRACEABILITY.md`, run by `python -m scripts.audit_repo` on 2026-10-23 11:56 UTC at commit `caa0dbe`. The audit changed nothing in the repository except this file. Verdicts: PASS, FAIL, PARTIAL (present but short of the requirement, gap named) and NOT VERIFIED (could not be observed).

## 1. Verdict

**The project is not complete.** The PRD requires every REQUIRED item to be PASS, and the items in section 5 are not. The system itself is built and runs end to end: 12 tools, three memory layers, a 19-node graph, an 11-stage verifier, 22 metrics, eight live challenge runs, and a green offline suite. What is short is mainly engineering hygiene (file sizes, suite time), the acceptance of Challenge 8 and parts of Challenges 2, 3, 4 and 6, stale traceability rows, and items that are the author's to do.

| | PASS | PARTIAL | FAIL | NOT VERIFIED |
|---|---|---|---|---|
| Audit areas (21) | 10 | 9 | 2 | 0 |
| Traceability rows (390) | 380 | 8 | 2 | 0 |

## 2. Audit areas

| id | area | verdict | evidence | gap |
|---|---|---|---|---|
| A02 | Architecture against the blueprint and the specification | **PARTIAL** | docs/architecture_specification_final.md (about 9,600 words, 18 sections) is held to the code by scripts/check_architecture.py: architecture specification matches the repository; diagrams generated from graph/build.py; layering enforced by import-linter (2 contracts kept). The specification, not the blueprint, describes the built system (the blueprint still draws the evaluator as a graph stage). | evaluator graph node is a placeholder (TD-137); ARCH-003 multi-agent extensibility is a node contract only; blueprint file names differ (area A18). |
| A03 | The 12 tools: real integrations, schemas, fallbacks of at least 2, tests, live evidence | **PARTIAL** | 12 tools in tools/manifest.yaml; sec_filing_search: 2 fallback step(s) (efts_full_text, web_search_sec_gov declared, not built), 273 test references, recorded provider responses: yes / web_search: 2 fallback step(s) (brave_serpapi declared, not built), 500 test references, recorded provider responses: yes / news_sentiment: 2 fallback step(s) (gdelt_tone declared, not built), 136 test references, recorded provider responses: no / financial_data_api: 4 fallback step(s), 400 test references, recorded provider responses: yes / earnings_transcript: 3 fallback step(s), 126 test references, recorded provider responses: yes / company_profile: 2 fallback step(s) (yfinance_info, web declared, not built), 208 test references, recorded provider responses: yes / peer_comparison: 3 fallback step(s), 54 test references, recorded provider responses: yes / vector_db_search: 2 fallback step(s), 36 test references, recorded provider responses: no / vector_db_store: 2 fallback step(s), 7 test references, recorded provider responses: no / calculation_engine: 0 fallback step(s), 61 test references, recorded provider responses: no / report_generator: 2 fallback step(s), 55 test references, recorded provider responses: yes / fact_checker: 2 fallback step(s), 45 test references, recorded provider responses: no. Live executor evidence (ok/partial/fallback spans in the eight challenge traces): company_profile 4, earnings_transcript 2, financial_data_api 19, news_sentiment 9, peer_comparison 4, sec_filing_search 16, vector_db_search 24, web_search 15 | calculation_engine has 0 fallback step(s); no executor tool_call span shows data from: vector_db_store, calculation_engine, report_generator, fact_checker (used by pipeline stages; TD-236). Memory counts as a fallback step for 7 tools; the blueprint's first step is unbuilt for sec_filing_search, web_search, news_sentiment, company_profile (TD-034, TD-044, TD-056, TD-061, TD-185). |
| A04 | Registry and dynamic unlock without a code change | **PASS** | tools/manifest.yaml carries three unlock rules (earnings_transcript 2, peer_comparison 4, calculation_engine 6); tests/stress/test_progression.py (18 tests) and tests/unit/test_tool_registry.py prove that editing the manifest alone unlocks a tool; --progression --completed N on the CLI. | - |
| A05 | Memory: three layers, schema fields, chunking, dedupe, episodic influence | **PASS** | short-term memory/context_manager.py; semantic memory/semantic.py + vector_store.py (Chroma) with write queue; episodic memory/episodic.py (SQLite). Tests: test_context_manager, test_semantic_memory (a near-duplicate updates the existing record), test_long_term_memory (identical evidence is deduplicated), test_memory_chunking, tests/integration/test_episodic_planner.py (episodic hints reach the planner). Challenge 7: AB-4 14.5 (unseeded) and 66 (seeded) against a target of 0.3. | Challenge 6 and 8 AB-4 are 0; the unseeded Challenge 7 store had 602 records, so its memory-driven themes are keyword matches over verbatim passages (TD-227). |
| A06 | LangGraph: nodes, edges, checkpoint, interrupt | **PARTIAL** | graph/build.py compiles 19 nodes with the edge tables in graph/build.py (docs/architecture_graph.svg is generated from them); SQLite checkpointer (graph/checkpoint.py); the clarify node is the only interrupt (test_the_only_interrupt_in_the_package_is_the_clarify_node, test_an_ambiguous_interactive_request_pauses_at_clarify_and_resumes); resume after a crash (test_a_run_resumes_from_its_sqlite_checkpoint_after_a_crash). | The evaluator node is still a placeholder (graph/placeholders.py, TD-137): state['metrics'] stays empty after a run and scoring happens in scripts/evaluate_run.py. |
| A07 | Planner, executor, guards | **PASS** | agent/planner.py + plan_validator.py (model plan, validator, template fallback), agent/core.py (ReAct loop, one tool per step), agent/guards.py (CallGuard: duplicate calls; BudgetGuard; FinishGuard: premature finish); tests: test_planner, test_plan_validator, test_executor, test_executor_plan, test_guards, test_replan. Guard evidence in real runs: duplicate_call spans in the Challenge 5 and 6 traces. | The model-written plan often fails validation and falls back to the template plan (TD-218). |
| A08 | Synthesis: normalization, conflicts, restatement, triangulation, alignment, narrative, uncertainty | **PASS** | synthesis/normalize/ (unit, entity, metric, spans), conflict_{values,groups,causes,stance,resolver}, temporal.py (restatement and fiscal checks), triangulation.py + independence.py, sentiment_fact.py, narrative.py, confidence.py; tests: test_normalizer, test_conflict_engine, test_conflict_stance, test_triangulation, test_sentiment_fact, test_narrative, test_confidence; conflict detection evaluated on a labelled set (results/conflict_detection_eval_2026-10-14.json); Challenge 5 conflict log results/challenge_5_conflict_log.json. | - |
| A09 | Fact verification: 11 stages and the seeded-error suite | **PASS** | verification/ (claims, figures, classify, mapping, numeric, citations, temporal, entity, contradiction, principles, policy, support, pipeline, correct); docs/verification.md describes eleven stages; tests/unit/verify_seeded_cases.py holds 48 seeded cases run by test_verification_seeded.py; correction loop bounded at two rounds; Challenge runs show FA-5 = 0 for all eight. | - |
| A10 | Error handling: retry 1 s x2 max 5 + jitter 0-500 ms, timeouts, rate limits, breaker, degradation | **PASS** | config/retry.yaml: initial 1.0 s, multiplier 2.0, max retries 5, jitter 0-500 ms, cap 30.0 s; per-tool timeouts in tools/manifest.yaml; token buckets in ara/ratelimit.py; breaker config/breaker.yaml; degradation config/degradation.yaml; tests present: test_retry, test_circuit_breaker, test_degradation, test_fallback_chains, test_error_policy. The challenge-8 trace shows the schedule: delays 1437, 2493, 4135, 8138, 16009 ms (+ jitter). | - |
| A11 | Evaluation: 22 metrics implemented and tested, judge, scoring, badges | **PARTIAL** | evaluation/metric_specs.yaml has 22 metrics; engines in evaluation/metrics_{fa,co,ad_cs,ab}.py with tests test_eval_metrics_*; judge (median of three, cache, injection-hardened) in evaluation/judge*.py; scoring.yaml carries the 700-point matrix and RQB weights; docs/evaluation_report_final.md reports all 22 for the 8 challenges. | run_eval never evaluates the badges, so metrics.json files carry none (they are evaluated in the final report; TD-236); Resilience and Insight Generator are not evaluable on provisional scores; Full Stack is not awarded under the executor-span rule; Memory Master not awarded (AD-2 = 0). |
| A12 | All eight challenges: artifacts exist, real runs, criteria met | **FAIL** | C1 PASS: live run ses_6a1b3664e674 on 2026-10-20, 19 claims, 41.3/50 points. FA-1 1.0, FA-4 1.0, CO-1 1.0, formatting 1.0 (3-5 pp); as-of dates stated. Not met: CO-2, AD-1/2, AB-1, AB-4, AB-5 (813 s). docs/challenges/challenge_1.md. // C2 PARTIAL: live run ses_594667700121 on 2026-10-20, 18 claims, 50.3/70 points. guidance and a beat/miss table exist, but consensus is quoted from tier-4 press and never parsed, so no numeric beat or miss is computed (TD-220, TD-222); CO-3 2 years, AB-5 554 s. // C3 PARTIAL: live run ses_a703497570a8 on 2026-10-23, 58 claims, 59.8/75 points. CO-4 1.0 (risk factors mapped), AD-3 35, AD-4 2; formatting 0.833 (length outside 8-10 pp), FA-2 0.89, AB-5 1,494 s. // C4 PARTIAL: live run ses_395fec93feec on 2026-10-21, 55 claims, 77.6/100 points. methodology note and segment table delivered; about 4,500 words against 10-12 pp (TD-224); market share rests on tier-5 pages; the demo recording the PRD asks for is not made (USER ACTION). // C5 PASS: live run ses_2fecb7bb9e96 on 2026-10-23, 52 claims, 80.5/100 points. conflict log results/challenge_5_conflict_log.json with classification and resolution; sentiment-fact divergence shown; formatting 1.0; no undisclosed unresolved conflict. Not met: AD-2, FA-2 0.84, AB-2 0. // C6 PARTIAL: live run ses_45f434706e55 on 2026-10-22, 30 claims, 62.2/85 points. disambiguation document and assumptions delivered; the themed analysis is thin (TD-226: one bank has an annual table, one has no figures); CO-2 2, AB-4 0. // C7 PASS: live run ses_0154c45a8a43 on 2026-10-22, 55 claims, 78.2/110 points. 6 (unseeded) and 8 (seeded) companies retrieved from memory, AB-4 14.5 and 66, memory-derived claims keep original citations; seeded report 10.6 pp. Not met: AD-1/2/3 (themes are keyword matches, TD-227), AB-5 1,850 s (TD-228). // C8 FAIL: live run ses_60d7c90916b0 on 2026-10-23, 33 claims, 78.8/110 points. AB-2 0.80 (pooled 0.56) against the required 90%; report about 8.5 pp against 15-20 pp; the measured failure rate on the two target tools is 66.7% on 9 attempts each (interval 35-88%), the injector calibrates to 50.2% and 49.1% over 2,000 draws; gaps are disclosed and the injection was not weakened; quality 0.99 of Challenge 1 in the first scoring, 0.96 after the judge filled its gaps (both provisional). | Challenge 8 acceptance is not met; Challenges 2, 3, 4 and 6 are met with gaps the runs disclose. |
| A14 | Tests: pyramid levels, offline suite, coverage | **PARTIAL** | test files by level: {'unit': 211, 'component': 29, 'integration': 5, 'e2e': 4, 'stress': 7, 'faults': 1}; fixtures/cassettes: 91 files; last full run (P53): 7562 passed, 63 skipped, 0 failed in 26 min 7 s; pytest-socket blocks the network by default, live tests need ARA_LIVE=1; coverage: 93% line and branch coverage over the whole package set (pytest --cov); that run: 2 failed, 7560 passed, 63 skipped in 1964.20s (0:32:44); failures: tests/unit/test_architecture_doc.py::test_the_specification_matches_the_repository, tests/unit/test_memory_components.py::test_migration_re_embeds_every_record_under_the_new_model_and_keeps_a_backup (test_memory_components: a Windows file lock on a Chroma folder, passes alone; test_architecture_doc: the audit scripts were added while the run was under way, fixed by regenerating the module index). | NFR-006 asks for a deterministic offline suite under 5 minutes; the full suite takes about 26 minutes on this machine (the stress and component suites dominate). |
| A15 | Observability: trace schema and the gallery of 5-8 traces | **PARTIAL** | ara/tracing.py Span (trace_id, span_id, parent_id, kind, component, name, attrs, tokens, latency, error) written as JSONL; 79% of the spans in the eight traces carry a parent_id; docs/trace_gallery.md shows 6 traces with span IDs and a redaction test (tests/unit/test_trace_gallery.py, 14). | Graph-node, plan and analysis spans are roots (no run-level parent span); no recorded run tripped the circuit breaker, so the gallery has no breaker trace (TD-229, TD-234); the commentary is a draft awaiting the author. |
| A16 | Documentation set | **PARTIAL** | all present: 14 of 14 listed documents; README has an AI-tools section: True; specification 9,477 words (about 18 pages at 500 words a page); 141 ADRs; ERROR_LOG.md has 7 errors each with evidence; trace gallery 6 traces; evaluation report final and v2; optimization log with the P51 pass. | diagrams are at docs/architecture_diagram.{svg,png}, the PRD names the repository root; README license section is a placeholder and the AI-tools table needs the author's confirmation; the ten-minute Challenge 4 video does not exist (docs/demo_script.md is the script). |
| A17 | Security: secrets, .env, redaction tests, no fabricated data patterns | **PASS** | key-pattern matches in tracked non-test files: 0; .env ignored: True, tracked: False; real key values from .env found in any commit (git log --all -S, 4 values checked): 0; redaction/secret/mask tests: 30; production modules importing random: agent/fault_injection.py, ara/retry.py (fault injection and retry jitter only); numeric financial literals assigned in production code: 1 (a docstring example only). config/reference_facts.yaml holds dated public facts, each with a source URL and verification date (disambiguation hook), not financial data. | - |
| A18 | Repository structure against the required ZeTheta tree and blueprint section 13 | **PARTIAL** | required directories present: agent, tools, memory, synthesis, evaluation, results, docs, tests, ara, graph, verification, config, scripts; root files present: README.md, .zetheta-project.json, .env.example, requirements.txt, pyproject.toml, setup.py, Makefile, ERROR_LOG.md, CLAUDE.md, PRD.md, ARCHITECTURE_BLUEPRINT.md, PROJECT_PROGRESS.md | blueprint paths not present: tests/test_tools.py, tests/test_memory.py, tests/test_agent.py, tests/test_synthesis.py, scripts/inject_failures.py, tools/schemas, architecture_diagram.png, architecture_diagram.svg, FINAL_AUDIT_REPORT.md (the diagrams are at docs/architecture_diagram.{svg,png}; the tests that the four named files would hold are spread over tests/unit, component and integration; OpenAI/Anthropic schema adapters are in tools/adapters.py). Stray tracked file: p.out, results/_c3run6.out (p.out is a 173 KB binary profiler dump committed in P08). |
| A18b | Engineering rule: no file over 400 lines (hard stop 600) | **FAIL** | 86 Python files exceed 400 lines (31 outside tests); 17 exceed the hard stop of 600: agent/plan_validator.py (678), tests/component/test_fin_tool.py (709), tests/component/test_sec_tool.py (803), tests/unit/test_calc_formulas.py (618), tests/unit/test_context_manager.py (672), tests/unit/test_episodic_memory.py (834) ... | NFR-008 and CLAUDE.md section 2. Production files over 600: agent/plan_validator.py (678). |
| A19 | .zetheta-project.json fields | **PARTIAL** | all of 11 fields present; project_code 1A, submission_type github, github_repo_url https://github.com/ZethetaIntern/Project1A-Ayush-AutonomousFinancialResearchAgent | fields still placeholders: intern_identifier, intern_name, intern_email, submission_date; tech_stack lists 'OpenAI/Anthropic API' and 'Pinecone/Weaviate/Chroma' while the system uses Gemini and Groq with Chroma (USER ACTION: identity, date, and whether to name the real stack). |
| A20 | make check (lint, types, import contracts, tests) and the project's own checks | **PASS** | ruff check: ok (All checks passed!); ruff format --check: ok (753 files already formatted); mypy: ok (Success: no issues found in 742 source files); lint-imports: ok (Contracts: 2 kept, 0 broken.); export_schemas --check: ok (All 62 schemas and the summary are current.); check_ledger: ok (RESULT: OK); check_architecture: ok (architecture specification matches the repository); build_final_report --check: ok (final evaluation report is current); build_trace_gallery --check: ok (trace gallery is current). Full test run before this audit: 7562 passed, 63 skipped in 1567.62s (0:26:07). | - |
| A21 | Offline end-to-end run | **PASS** | `ara research ... --offline-replay` exit 0; report.md 2585 words, Data Limitations section present, FACT/CALCULATION tags present. The live report test (tests/component/test_report_live.py, RPT-012), run with ARA_LIVE=1: as written: 1 failed in 480.06s (0:08:00); with --force-enable-socket: 1 passed in 385.02s (0:06:25). The socket guard in addopts blocks it; the test needs an exemption. | - |
| A22 | TODO/FIXME in code against the technical-debt register | **PASS** | 236 register entries (TD-001 to TD-236); TODO/FIXME/XXX/HACK markers in non-test Python: 0. Unbuilt chain steps and placeholders are registered instead (TD-034, TD-044, TD-056, TD-061, TD-137, TD-185). | - |

## 3. Requirement rows that are not PASS

Every row of the matrix was checked mechanically (status text, every named file exists, every named test file exists); section 7 lists all of them. Rows below are the ones that are not PASS, with the audit's own judgement where the status was never updated.

| id | requirement | class | verdict | evidence |
|---|---|---|---|---|
| ARCH-003 | Multi-agent extensibility | REQ | PARTIAL | row status: PARTIAL (P25) |
| TOOL-001..012 | The 12 tools | REQ | PARTIAL | see area A03: all 12 tools are built, registered, schema-validated and tested; the short-fall is fallback depth and live-span evidence for 4 pipeline-used tools. |
| DOC-001..009 | Docs & artifacts (§76) | REQ | PARTIAL | see area A16: all documents exist; the diagrams are in docs/ not the root; license, AI-tools confirmation and the video are the author's. |
| NFR-001..008 | Non-functional | REQ | FAIL | NFR-001 latency under 5 min: met in 1 of 8 challenges (AB-5, Challenge 6: 239 s); NFR-002 tool efficiency 70%: 5 of 8; NFR-003 hallucination 0: met 8 of 8; NFR-004 free-tier budgets: met (governor, no |
| RPT-012 | Live E2E marked `@live` | - | PARTIAL | run live in this audit (ARA_LIVE=1): as written it FAILS, because pytest's addopts `--allow-hosts=127.0.0.1,::1` blocks the real connection (tests/conftest.py exempts live tests only from the credenti |
| CHAL-002 | Challenge 2 Apple earnings run (P43) | - | PARTIAL | guidance and a beat/miss table exist, but consensus is quoted from tier-4 press and never parsed, so no numeric beat or miss is computed (TD-220, TD-222); CO-3 2 years, AB-5 554 s. |
| CHAL-003 | Challenge 3 Tesla risk assessment run (P44) | - | PARTIAL | CO-4 1.0 (risk factors mapped), AD-3 35, AD-4 2; formatting 0.833 (length outside 8-10 pp), FA-2 0.89, AB-5 1,494 s. |
| CHAL-004 | Challenge 4 AWS vs Azure vs GCP run (P45) | - | PARTIAL | methodology note and segment table delivered; about 4,500 words against 10-12 pp (TD-224); market share rests on tier-5 pages; the demo recording the PRD asks for is not made (USER ACTION). |
| CHAL-006 | Challenge 6 banks disambiguation run (P47) | - | PARTIAL | disambiguation document and assumptions delivered; the themed analysis is thin (TD-226: one bank has an annual table, one has no figures); CO-2 2, AB-4 0. |
| CHAL-008 | Challenge 8 NVIDIA under simulated failures (P49) | - | FAIL | AB-2 0.80 (pooled 0.56) against the required 90%; report about 8.5 pp against 15-20 pp; the measured failure rate on the two target tools is 66.7% on 9 attempts each (interval 35-88%), the injector ca |

## 4. Reading the verdicts

A PASS on a traceability row means the row's status says done, every file and test file it names exists, and the offline suite that contains those tests is green. It does not mean the requirement's wording was re-derived: that was done for the areas in section 2. Live-run claims rest on the committed run artefacts, not on a rerun.

## 5. Blocking gaps (REQUIRED items not PASS)

1. **NFR-008 / CLAUDE.md: file size.** 86 Python files exceed 400 lines (31 outside tests) and 17 exceed the hard stop of 600, among them `agent/plan_validator.py` (678).
2. **NFR-006: offline suite under 5 minutes.** The full offline suite takes about 26 minutes. No fast subset is defined.
3. **NFR-001: latency under 5 minutes.** Met in 1 of 8 live runs; the rest are 319 to 1,850 s, mostly provider and rate-limit waits.
4. **Challenge 8 acceptance.** AB-2 0.80 (required 0.9; pooled 0.56 over three seeds), report 8.5 pages (required 15-20), and the 50% failure rate on the two target tools is shown on nine attempts each, not proven statistically.
5. **Challenges 2, 3, 4, 6 are met with gaps** (consensus never parsed; report length outside range; no demo recording; thin bank analysis).
6. **Traceability matrix is stale**: 9 grouped rows still say NOT_STARTED or IN_PROGRESS for work that is done, and ERR-006 names a script that does not exist.
7. **Blueprint-named files absent**: `tests/test_tools.py`, `test_memory.py`, `test_agent.py`, `test_synthesis.py`, `scripts/inject_failures.py`, `tools/schemas/`, and the diagrams at the repository root.
8. **The graph's `evaluator` node is a placeholder** (TD-137): a run's `state['metrics']` is empty and metrics are produced afterwards by `scripts/evaluate_run.py`; badges are never attached to a run (TD-236).
9. **`.zetheta-project.json`** still has placeholder identity and date, and a stack list that does not match what is built.
10. **Repository hygiene**: `p.out`, a 173 KB binary profiler dump committed in P08.

Not blocking but worth knowing: Memory Master, Resilience, Insight Generator and Full Stack are not awarded or not evaluable (section 2, A11); AD-1 and AD-2 miss their targets in every challenge; the judge is not deterministic (Challenge 3's AB-3 moved from 3 to 4 on a re-score); live concurrency was not tested (TD-230).

## 6. USER ACTION list

1. Record the ten-minute Challenge 4 video from `docs/demo_script.md` (the PRD asks for it; the audit cannot).
2. Review the DRAFT commentary in `docs/trace_gallery.md`; it is yours to defend.
3. Confirm or extend the README AI-tools table (section 12) and choose a license (section 15).
4. Fill `.zetheta-project.json`: `intern_identifier`, `submission_date`, and decide whether `tech_stack` should name the real stack (Gemini, Groq, Chroma, LangGraph).
5. Decide the repository name and any transfer to the ZeTheta organisation, and submit the portal form.
6. Confirm that the three gold summaries (AAPL, MSFT, TSLA) are your own work; `check_gold` accepts them as authored.
7. Decide whether the Full Stack badge should count the four tools the pipeline uses itself (TD-236).
8. Tell me which of the fixes below to make.

## 7. Proposed fixes (not made; each needs your confirmation)

| fix | covers | effort |
|---|---|---|
| Update the 9 stale matrix rows and ERR-006's path; delete `p.out` | gap 6, 10 | small |
| Add the four blueprint test entry points as thin re-exports or markers, `tools/schemas/` alias, copy diagrams to the root | gap 7 | small |
| Define a `fast` marker and a `make test-fast` that runs the offline suite in under 5 minutes; keep the full suite as is | gap 2 | small |
| Split `agent/plan_validator.py` (and the other production files over 400, 31 in all) | gap 1 | large; the 600-line hard stop alone is 1 production file and 16 test files |
| Run the evaluator as the graph's last node and attach badges, so a run carries its metrics | gap 8 | medium; needs live quota to validate |
| Re-run Challenge 8 longer (more target-tool calls per seed) to measure the injection rate and AB-2 properly | gap 4 | medium; free-tier quota |
| Fill `.zetheta-project.json` | gap 9 | yours |

## 8. Every traceability row

| id | requirement | class | verdict | evidence |
|---|---|---|---|---|
| FR-001 | Autonomous query planning | REQ | PASS | 5 test file(s) named and present; status DONE (P23) |
| FR-002 | Query analysis/classification | REQ | PASS | 9 test file(s) named and present; status DONE (P21) |
| FR-003 | Disambiguation + assumptions | REQ | PASS | 3 test file(s) named and present; status DONE (P22) |
| FR-004 | Hybrid ReAct/P&E loop | REQ | PASS | 5 test file(s) named and present; status DONE (P24, wired P25) |
| FR-005 | Replanning | REQ | PASS | 5 test file(s) named and present; status DONE (P26) |
| FR-006 | Templated professional report | REQ | PASS | 5 test file(s) named and present; status DONE (P37) |
| FR-007 | Urgency/format adaptation | REQ | PASS | 1 test file(s) named and present; status DONE (P21) |
| FR-008 | Dynamic tool unlock | REQ | PASS | 1 test file(s) named and present; status DONE |
| FR-009 | Private/IPO/thin-history handling | REQ | PASS | 2 test file(s) named and present; status DONE (P22) |
| FR-010 | Rate-of-change flag | REQ | PASS | 2 test file(s) named and present; status DONE (P21) |
| FR-011 | Multi-fiscal-year dates | REQ | PASS | 2 test file(s) named and present; status DONE (P27) |
| FR-012 | Tool-call budget/iteration caps | REQ | PASS | ara/budget.py (TaskBudget: call, attempt and deadline caps) and tests/unit/test_budget.py; the executor refuses past the cap (BudgetExhaustedError); row status was never updated. |
| FR-020 | Fact verification pipeline | REQ | PASS | 2 test file(s) named and present; status DONE (P31) |
| FR-021 | Citation verification | REQ | PASS | 2 test file(s) named and present; status DONE (P31) |
| ARCH-001 | LangGraph StateGraph | REQ | PASS | 2 test file(s) named and present; status DONE (P25) |
| ARCH-002 | Checkpointing | REQ | PASS | 2 test file(s) named and present; status DONE (P25) |
| ARCH-004 | Explicit research-principles validators | OPT | PASS | 1 test file(s) named and present; status DONE (P31) |
| TOOL-013 | Registry+validation+dispatch | REQ | PASS | 7 test file(s) named and present; status DONE |
| TOOL-014 | OpenAI/Anthropic schema adapters | REQ | PASS | 2 test file(s) named and present; status DONE |
| MEM-001 | Short-term/context manager | REQ | PASS | 2 test file(s) named and present; status DONE (P18) |
| MEM-002 | Semantic vector memory | REQ | PASS | 3 test file(s) named and present; status DONE (P15, P19) |
| MEM-003 | Episodic memory | REQ | PASS | 2 test file(s) named and present; status DONE (P20) |
| MEM-004 | Metadata schema (9 source fields) | REQ | PASS | 1 test file(s) named and present; status DONE (P15) |
| MEM-005 | Structure-aware chunking | REQ | PASS | 1 test file(s) named and present; status DONE (P15) |
| MEM-006 | Post-C7 corpus unlock | REQ | PASS | scripts/seed_corpus.py + config/seed_corpus.yaml; results/seed_corpus_report.md (1,652 records, 35 companies); Challenge 7 run before and after. Row status was never updated. |
| SYN-001 | Configurable reliability tiers | REQ | PASS | 1 test file(s) named and present; status DONE (P27) |
| SYN-002 | 6-step conflict protocol | REQ | PASS | status DONE; no test file named (document or run artefact) |
| SYN-003 | Narrative threading | REQ | PASS | status DONE; no test file named (document or run artefact) |
| SYN-004 | Quantitative triangulation | REQ | PASS | status DONE; no test file named (document or run artefact) |
| SYN-005 | Sentiment–fact alignment | REQ | PASS | status DONE; no test file named (document or run artefact) |
| SYN-006 | Entity/temporal/unit/metric normalization | REQ | PASS | 3 test file(s) named and present; status DONE (P27) |
| SYN-007 | Uncertainty propagation | REQ | PASS | synthesis/confidence.py, agent/degradation.py; tests/unit/test_confidence.py and test_gap_confidence.py; every section carries a confidence and its reductions are disclosed. Row status was never updat |
| ERR-001 | Retry+backoff(1s×2,max5)+jitter(0–500ms) | REQ | PASS | 2 test file(s) named and present; status DONE (P33) |
| ERR-002 | ≥2 fallbacks per tool | REQ | PASS | 6 test file(s) named and present; status DONE |
| ERR-003 | Circuit breaker | REQ | PASS | 3 test file(s) named and present; status DONE |
| ERR-004 | Graceful degradation | REQ | PASS | 3 test file(s) named and present; status DONE |
| ERR-005 | Hallucination/circular/premature guards | REQ | PASS | status DONE (P24; gap check P26); no test file named (document or run artefact) |
| ERR-006 | Failure injection (10%/50%) | REQ | PASS | agent/fault_injection.py, tools/fault_gate.py, config/faults.yaml (profiles 10% and challenge_8 50%), tests/stress/test_failure_matrix.py (254 tests), tests/faults/; run via `run_challenge --inject-fa |
| EVAL-001..022 | 22 source metrics | REQ | PASS | 3 test file(s) named and present; status DONE (specified P38; 18 automa |
| EVAL-023 | LLM-as-judge | REQ | PASS | 2 test file(s) named and present; status DONE (P40); calibration on gol |
| EVAL-024 | Gold benchmark (MSFT/AAPL/TSLA) | REQ | PASS | gold summaries are authored for AAPL, MSFT and TSLA (5 cited facts each; `python -m scripts.check_gold` prints OK) and benchmarks ran on Challenges 1-4 and 7; the row text still says NOT AUTHORED. |
| EVAL-025 | Dashboard/report | REQ | PASS | 2 test file(s) named and present; status DONE (P41) |
| EVAL-026 | RQB weighting + 700-pt matrix | REQ | PASS | 1 test file(s) named and present; status DONE (P38) |
| EVAL-027 | Badges | REQ | PASS | 1 test file(s) named and present; status DONE (P38) |
| TEST-001..007 | Test pyramid levels | REQ | PASS | tests/{unit,component,integration,e2e,stress,faults,fixtures}/ all populated; pytest-socket blocks the network; live tests marked and skipped without ARA_LIVE=1. Row status was never updated. |
| OBS-001 | Trace schema+export | REQ | PASS | 1 test file(s) named and present; status DONE |
| OBS-002 | Trace gallery 5–8 | REQ | PASS | 1 test file(s) named and present; status DONE |
| OBS-003 | Decision logging/confidence/disagreement/attribution | REQ | PASS | ToolCallRecord.reason and alternatives_rejected in every state.json; conflicts and resolutions as spans; evaluation/attribution.py; tests/unit/test_tracing.py, test_models.py. Row status was never upd |
| OBS-004 | Token/latency accounting | REQ | PASS | 3 test file(s) named and present; status DONE |
| SEC-001 | Secrets hygiene | REQ | PASS | 3 test file(s) named and present; status DONE |
| SEC-002 | No recommendations/predictions | REQ | PASS | 3 test file(s) named and present; status DONE (P37) |
| SEC-003 | EDGAR fair-access compliance | REQ | PASS | 3 test file(s) named and present; status DONE (P07) |
| CFG-001 | Typed configuration and secrets | REQ | PASS | 1 test file(s) named and present; status DONE |
| CFG-002 | Policy in version-controlled YAML | REQ | PASS | 1 test file(s) named and present; status DONE |
| LLM-001 | Provider-agnostic LLM interface | REQ | PASS | 1 test file(s) named and present; status DONE |
| LLM-002 | Two free-tier adapters behind one interface | REQ | PASS | 1 test file(s) named and present; status DONE |
| LLM-003 | Model routing by task class | REQ | PASS | 1 test file(s) named and present; status DONE |
| LLM-004 | Structured-output reliability evidence | REQ | PASS | 1 test file(s) named and present; status DONE |
| API-001 | Verified free-tier facts per dependency | REQ | PASS | status DONE; no test file named (document or run artefact) |
| API-002 | Runtime quota verification | REQ | PASS | 1 test file(s) named and present; status DONE |
| EMB-001 | Embedder interface, runtime dimension | REQ | PASS | 1 test file(s) named and present; status DONE |
| AUD-001 | Claims ledger covering every checkable claim | REQ | PASS | 1 test file(s) named and present; status DONE |
| AUD-002 | Seven confirmed errors, fully evidenced | REQ | PASS | status DONE; no test file named (document or run artefact) |
| AUD-003 | A guard per confirmed error | REQ | PASS | 1 test file(s) named and present; status DONE |
| AUD-004 | Residual candidates recorded, count not forced | REQ | PASS | status DONE; no test file named (document or run artefact) |
| AUD-005 | Ledger completeness check | REQ | PASS | 1 test file(s) named and present; status DONE |
| AUD-006 | Code samples in the source audited by execution | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MOD-001 | All shared Pydantic models | REQ | PASS | 1 test file(s) named and present; status DONE |
| MOD-002 | ResearchState with reducers | REQ | PASS | 1 test file(s) named and present; status DONE |
| MOD-003 | Error taxonomy | REQ | PASS | 1 test file(s) named and present; status DONE |
| OBS-005 | Structured JSON logging | REQ | PASS | 1 test file(s) named and present; status DONE |
| OBS-006 | Injectable clock, ids and fingerprints | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-010 | Generated schema export and data dictionary | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-015 | Tool contract checked at class definition | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-016 | One JSON Schema source for publication and validation | REQ | PASS | 2 test file(s) named and present; status DONE |
| CACHE-001 | SQLite TTL cache keyed on (tool, canonical args) | REQ | PASS | 1 test file(s) named and present; status DONE |
| CACHE-002 | stale-if-error, always flagged and penalised | REQ | PASS | 2 test file(s) named and present; status DONE |
| BUDG-001 | Persisted per-provider quotas, UTC windows | REQ | PASS | 2 test file(s) named and present; status DONE |
| BUDG-002 | Per-task call, attempt, token and deadline budget | REQ | PASS | 2 test file(s) named and present; status DONE |
| BUDG-003 | Token-bucket rate limiter per provider | REQ | PASS | 1 test file(s) named and present; status DONE |
| NET-001 | One HTTP client factory with mandated identification | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-011 | Tool registry documentation | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TEST-001 | Recorded-fixture (cassette) replay | REQ | PASS | 1 test file(s) named and present; status DONE |
| TEST-002 | Cassette secret scrubbing | REQ | PASS | 1 test file(s) named and present; status DONE |
| TEST-003 | Deterministic test fixtures | REQ | PASS | status DONE; no test file named (document or run artefact) |
| ERR-006 | Failure-injection harness | REQ | PASS | agent/fault_injection.py, tools/fault_gate.py, config/faults.yaml (profiles 10% and challenge_8 50%), tests/stress/test_failure_matrix.py (254 tests), tests/faults/; run via `run_challenge --inject-fa |
| ERR-007 | Injected faults distinguishable from real ones | REQ | PASS | status DONE; no test file named (document or run artefact) |
| ERR-008 | Reproducible fault sequence | REQ | PASS | status DONE; no test file named (document or run artefact) |
| SEC-002 | Module-scope loggers honour late configuration | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-012 | Testing strategy documentation | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-001 (T01) | sec_filing_search tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-001a | Filing section parser (Items, risk factors, segment note) | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-001b | XBRL multi-filed extraction (restatement signal) | REQ | PASS | 2 test file(s) named and present; status DONE |
| TEST-003 | Cassette recording verified offline | REQ | PASS | 1 test file(s) named and present; status DONE |
| TEST-004 | SEC fixtures carry no operator address | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-013 | Tool spec: sec_filing_search | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-004 (T04) | financial_data_api tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-004a | Provider adapters with tier metadata | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-004b | Unit/scale/currency/fiscal-period normaliser | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-004c | Cross-provider reconciliation | REQ | PASS | 2 test file(s) named and present; status DONE |
| TEST-005 | Financial-data cassettes carry no key or address | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-014 | Tool spec: financial_data_api | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-002 (T02) | web_search tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-002a | Provider adapters and fallback chain | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-002b | Result normalisation: canonical URL, dedupe, dates, snippets | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-002c | Publisher to tier mapping | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-002d | `fetch_page`: robots.txt, size/time caps, text extraction | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-002e | Quota discipline: per-adapter metering in credits; 24 h cache | REQ | PASS | 2 test file(s) named and present; status DONE |
| ERR-009 | Empty search is broadened once, then reported | REQ | PASS | 2 test file(s) named and present; status DONE |
| TEST-006 | Search cassettes carry no key or address | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-015 | Tool spec: web_search | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-003 (T03) | earnings_transcript tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-003a | Transcript parser: speakers, prepared remarks vs Q&A, Q&A pair chunkin | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-003b | Guidance extractor: rules + LLM with span citations | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-003c | Fiscal-quarter mapping (never calendar quarters) | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-003d | Fallbacks (a) SEC 8-K Ex-99.1 + 10-Q MD&A, (b) permitted page fetch, ( | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-003e | Copyright hygiene: store and quote only what is permitted | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-005 (T05) | news_sentiment tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-005a | Article sources, dedupe of syndicated copies, language filter, low-sam | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-005b | Local sentiment: FinBERT (lazy) with VADER fallback; per-article {labe | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-005c | Aggregation: mean, dispersion, source mix, trend over lookback | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-005d | Article summaries: extractive lead + LLM two-sentence summary with spa | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-008 (T08) | company_profile tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-008a | Sources: FMP profile, SEC submissions (name, SIC, exchange, fiscal yea | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-008b | Executive list from the 10-K table / DEF 14A, one record per person pe | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-008c | Conflict flags where sources disagree (executives); both returned with | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-008d | Entity guard (ticker vs SEC table), new-IPO detection (first filing da | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-008e | Market cap with as_of and share-count source, cross-checked against th | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-009 (T09) | peer_comparison tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-009a | Peer selection: SIC + market-cap proximity + validated LLM suggestions | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-009b | Metric matrix via T04, period-aligned with flags; rankings with tie ha | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-009c | Segment-level comparison with mapping config and comparability caveats | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-009d | Calculation engine for derived metrics when available; declare depende | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-012 (T12) | calculation_engine tool | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-012a | Decimal math: growth (YoY/QoQ/CAGR), margins, ROE/ROA/ROIC, FCF, lever | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-012b | Schema `calculation_type, inputs{}` -> `CalcRecord` with result, unit, | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-012c | Validation: unit consistency, period alignment, zero/negative guards,  | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-012d | Formula registry with definitions and citations; every formula has a p | REQ | PASS | 2 test file(s) named and present; status DONE |
| DOC-017 | Tool spec: calculation_engine | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-006 (T06) | vector_db_search tool | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-007 (T07) | vector_db_store tool | REQ | PASS | 2 test file(s) named and present; status DONE |
| MEM-002a | Chroma persistent adapter; embedder name + dimension in collection met | REQ | PASS | 1 test file(s) named and present; status DONE |
| MEM-005a | Chunkers per source with golden tests; statements as structured JSON,  | REQ | PASS | 2 test file(s) named and present; status DONE |
| MEM-007 | Write policy: hash + cosine>0.95 dedupe, supersede, TTL, verified sema | REQ | PASS | 1 test file(s) named and present; status DONE |
| MEM-008 | Recall: filter -> vector -> re-rank 0.5/0.25/0.25, staleness, optional | REQ | PASS | 3 test file(s) named and present; status DONE |
| MEM-009 | Embedder benchmark on recorded financial text; default chosen; ADR-004 | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-018 | Docs: semantic memory, vector_db_search, vector_db_store | REQ | PASS | status DONE; no test file named (document or run artefact) |
| ERR-010 | No fabricated transcript | REQ | PASS | 2 test file(s) named and present; status DONE |
| TEST-007 | Transcript cassettes carry no key, address or transcript | REQ | PASS | status DONE; no test file named (document or run artefact) |
| DOC-016 | Tool spec: earnings_transcript | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-011 (T11) | fact_checker tool: `{claim, sources?}` -> `{verdict, evidence[], confi | REQ | PASS | 3 test file(s) named and present; status DONE |
| TOOL-011a | Claim -> structured numeric assertion by model + deterministic validat | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-011b | Deterministic comparison first: unit/scale/sign/period/currency, 1 % t | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-011c | Independence accounting by origin; mirrors count once | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-011d | Single source -> `unverifiable_single_source` with capped confidence;  | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-011e | Qualitative claims: entailment only, with a verbatim quote or the judg | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-019 | Docs: fact_checker | REQ | PASS | status DONE; no test file named (document or run artefact) |
| TOOL-010 (T10) | report_generator tool: `{template, sections, sources}` -> markdown + c | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-010a | Report AST: sections -> blocks (paragraph/table/chart/callout) -> stat | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-010b | Eleven templates; required sections drive CO-1 | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-010c | Markdown renderer: inline `[E#]`, bibliography, tables, charts, tag le | REQ | PASS | 2 test file(s) named and present; status DONE |
| TOOL-010d | Missing required section -> `Not completed: <reason>` from the Degrada | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-010e | Length control by page target; only low-priority blocks dropped, discl | REQ | PASS | 1 test file(s) named and present; status DONE |
| TOOL-010f | No uncited factual statement can render; no recommendation / price pre | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-020 | Docs: report_generator, report templates | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-001a | Prompt from (query, assumptions, plan, rolling summaries, evidence dig | REQ | PASS | 2 test file(s) named and present; status DONE |
| MEM-001b | Progressive summarisation that keeps pinned numbers with their evidenc | REQ | PASS | 2 test file(s) named and present; status DONE |
| MEM-001c | Large tool output -> evidence store + digest; chunking; source-diversi | REQ | PASS | 1 test file(s) named and present; status DONE |
| MEM-001d | Session lifecycle: create, snapshot, restore, discard; write-back hook | REQ | PASS | 1 test file(s) named and present; status DONE |
| DOC-021 | Docs: short-term memory | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-002b | Recall for a plan: per company x topic x period, ticker-filtered, hits | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-002c | Recall before a call: fresh substitutable evidence or None; freshness  | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-002d | Write API: incremental (verified=false, confidence-tagged, session-sta | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-002e | Substitution accounting for AB-4 (calls avoided / external calls made) | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-002f | Cross-company contamination filter: mandatory entity tag on write, tic | REQ | PASS | status DONE; no test file named (document or run artefact) |
| DOC-022 | Docs: long-term memory service | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-003a | Episodic SQLite store of `Episode`; query-signature (embedding + exact | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-003b | Rule-based lessons from trace facts with support count and episode ids | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-003c | `strategy_hints(profile)`: ranked by support, similarity, recency; pla | REQ | PASS | status DONE; no test file named (document or run artefact) |
| MEM-003d | Compaction into derived rules after N episodes | REQ | PASS | status DONE; no test file named (document or run artefact) |
| DOC-023 | Docs: episodic memory | REQ | PASS | status DONE; no test file named (document or run artefact) |
| QA-001 | `Request` from stakeholder, urgency (SLA 4 h / 1 h / 30 min), format,  | REQ | PASS | 1 test file(s) named and present; status DONE |
| QA-002 | Budgets by urgency and format (depth scaling) | REQ | PASS | 1 test file(s) named and present; status DONE |
| QA-003 | LLM structured output -> `QueryProfile` (type, complexity, entities, t | REQ | PASS | 4 test file(s) named and present; status DONE |
| QA-004 | Entity resolution by the SEC ticker table; the model proposes, the tab | REQ | PASS | 3 test file(s) named and present; status DONE |
| QA-005 | Temporal-sensitivity detector with an as-of requirement | REQ | PASS | 1 test file(s) named and present; status DONE |
| QA-006 | Prompts as versioned constants | REQ | PASS | 1 test file(s) named and present; status DONE |
| QA-007 | >= 30 table-driven queries incl. the 8 challenges verbatim; all 8 clas | REQ | PASS | 1 test file(s) named and present; status DONE |
| QA-008 | Fiscal-convention hint for named periods | REQ | PASS | 1 test file(s) named and present; status DONE |
| DIS-001 | Enumerate interpretations with probabilities, missing dimensions, plan | REQ | PASS | 1 test file(s) named and present; status DONE |
| DIS-002 | Assumption objects with alternatives, rendered into Scope & Assumption | REQ | PASS | 2 test file(s) named and present; status DONE |
| DIS-003 | Policy handlers: private company, recent IPO (CO-3 exemption), insuffi | REQ | PASS | 2 test file(s) named and present; status DONE |
| DIS-004 | Default pack for "the banks" (PRD §15) in YAML; Amazon-style bare name | REQ | PASS | 2 test file(s) named and present; status DONE |
| DIS-005 | Historical-context hook over verified facts only, each with a source U | REQ | PASS | 1 test file(s) named and present; status DONE |
| DIS-006 | Challenge 6 disambiguation-logic document generated from decision reco | REQ | PASS | 1 test file(s) named and present; status DONE |
| PLN-001 | LLM planner producing a `ResearchPlan` from profile, assumptions, memo | REQ | PASS | 1 test file(s) named and present; status DONE |
| PLN-002 | Plan validator: DAG, tool existence and enabled state, budget fit (ADR | REQ | PASS | 1 test file(s) named and present; status DONE |
| PLN-003 | PRD §20 tool-selection heuristics in the prompt and as validator lint | REQ | PASS | 2 test file(s) named and present; status DONE |
| PLN-004 | `replan(state, reason)` -> `PlanRevision` preserving completed steps | REQ | PASS | 1 test file(s) named and present; status DONE |
| PLN-005 | Plan-quality self-check feeding the AB-3 rubric | REQ | PASS | 1 test file(s) named and present; status DONE |
| PLN-006 | Invalid plan -> up to 2 repair passes with validator feedback -> deter | REQ | PASS | 2 test file(s) named and present; status DONE |
| PLN-007 | Eight challenge queries yield plans covering the source-expected tools | REQ | PASS | 2 test file(s) named and present; status DONE |
| EXE-001 | Bounded ReAct loop: <=3 Thought-Action-Observation iterations per step | REQ | PASS | 1 test file(s) named and present; status DONE |
| EXE-002 | Strict intent parser: malformed -> repair once -> fail the step with e | REQ | PASS | 2 test file(s) named and present; status DONE |
| EXE-003 | Memory-first `recall_before_call` before every external call; substitu | REQ | PASS | 1 test file(s) named and present; status DONE |
| EXE-004 | Circular-reasoning guard: fingerprint, cached duplicate, replan after  | REQ | PASS | 2 test file(s) named and present; status DONE |
| EXE-005 | Premature-termination guard and coverage checklist | REQ | PASS | 2 test file(s) named and present; status DONE |
| EXE-006 | Iteration, step and logical-call caps from the run budget | REQ | PASS | 2 test file(s) named and present; status DONE |
| EXE-007 | Observation summarisation to the context manager; evidence hand-off in | REQ | PASS | 2 test file(s) named and present; status DONE |
| EXE-008 | System prompt with registry injection (enabled tools only) and A7.1 co | REQ | PASS | 1 test file(s) named and present; status DONE |
| GRF-001 | StateGraph with every Blueprint §2 node and conditional edge; node con | REQ | PASS | 2 test file(s) named and present; status DONE |
| GRF-002 | Nodes are thin wrappers; behaviour lives in the called package | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-003 | Placeholders return an explicit `not_yet_implemented` note and no resu | REQ | PASS | 2 test file(s) named and present; status DONE |
| GRF-004 | SQLite checkpointer, `thread_id = session_id`, resume after a simulate | REQ | PASS | 2 test file(s) named and present; status DONE |
| GRF-005 | Interrupt at clarification only; resume with the answer; non-interacti | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-006 | Every cycle bounded; the run always reaches the end | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-007 | Spans per node, state deltas logged (keys and sizes only), latency, to | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-008 | `ara research` / `ara resume` with urgency, format, non-interactive, l | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-009 | Offline replay on cassettes producing a trace (P25 validation) | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-010 | Replan keeps finished steps and never leaves an invalid plan; progress | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-011 | Conditional routing after the gap check: continue / replan / refresh / | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-012 | Change signals (restatement, segment change, new entity) from real too | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-013 | Gap checker maps evidence to template sections, finds missing and low- | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-014 | Temporal-sensitivity re-check near the end of a flagged run: refresh v | REQ | PASS | 3 test file(s) named and present; status DONE |
| GRF-015 | Self-reflection pass (source A7.2): model proposes, rules dispose, onc | REQ | PASS | 2 test file(s) named and present; status DONE |
| NRM-001 | Every tool output becomes `Evidence` with entity, period, unit, metric | - | PASS | 2 test file(s) named and present; status DONE |
| NRM-002 | Normalisation is idempotent: the same call twice or a replay in one pr | - | PASS | 3 test file(s) named and present; status DONE |
| NRM-003 | Statement evidence carries the correct fiscal labels for Microsoft, NV | - | PASS | 2 test file(s) named and present; status DONE |
| NRM-004 | Text extraction always carries a verifiable snippet: `document[start:e | - | PASS | 2 test file(s) named and present; status DONE |
| NRM-005 | Scale ambiguity (thousands / millions / billions) is settled from a st | - | PASS | 1 test file(s) named and present; status DONE |
| NRM-006 | Canonical metric registry with aliases and GAAP/non-GAAP flag; ambiguo | - | PASS | 1 test file(s) named and present; status DONE |
| NRM-007 | Entity normalisation from the SEC table plus aliases and products; exe | - | PASS | 2 test file(s) named and present; status DONE |
| NRM-008 | A restated figure is a record that supersedes the earlier one (from th | - | PASS | 1 test file(s) named and present; status DONE |
| NRM-009 | New evidence is written to long-term memory incrementally, unverified; | - | PASS | 1 test file(s) named and present; status DONE |
| NRM-010 | Model-proposed figures are accepted only if the source bears them out | - | PASS | 2 test file(s) named and present; status DONE (scripted) |
| NRM-011 | The graph publishes the evidence and discloses a step whose calls prod | - | PASS | 3 test file(s) named and present; status DONE |
| CFD-001 | Group by (entity, metric, period); tolerance 1% and a 5% flag, both co | - | PASS | 1 test file(s) named and present; status DONE |
| CFD-002 | Comparability (scope, basis, unit, currency, period convention) before | - | PASS | 1 test file(s) named and present; status DONE |
| CFD-003 | Rounding below tolerance is agreement (printed or stored precision) | - | PASS | 2 test file(s) named and present; status DONE |
| CFD-004 | Restatement signal from multiple filing dates / accessions and `supers | - | PASS | 2 test file(s) named and present; status DONE |
| CFD-005 | `Conflict` records with cause_candidates and evidence ids; idempotent  | - | PASS | 2 test file(s) named and present; status DONE |
| CFD-006 | Stance (qualitative) conflicts: sentiment by sign, text by a model con | - | PASS | 1 test file(s) named and present; status DONE (scripted) |
| CFD-007 | Precision / recall on a labelled set against documented thresholds, nu | - | PASS | 1 test file(s) named and present; status DONE |
| CFD-008 | The synthesizer node publishes conflicts and findings and discloses wh | - | PASS | 1 test file(s) named and present; status DONE |
| CFR-001 | Ordered rules: units, temporal, restatement, definition, tier (primary | - | PASS | 2 test file(s) named and present; status DONE |
| CFR-002 | Every documented case yields the expected method and disclosure | - | PASS | 1 test file(s) named and present; status DONE |
| CFR-003 | Confidence = tier x extraction x corroboration - penalties; calculatio | - | PASS | 1 test file(s) named and present; status DONE |
| CFR-004 | Triangulation by independence group; outcomes HIGH / RANGE / SINGLE_SO | - | PASS | 1 test file(s) named and present; status DONE |
| CFR-005 | Every resolution appended to state and trace with its rationale | - | PASS | 1 test file(s) named and present; status DONE |
| CFR-006 | Real recorded evidence resolved (Palantir restatement, FMP vs Yahoo ra | - | PASS | 1 test file(s) named and present; status DONE |
| CSY-001 | Derived calculations requested from the calculation engine for settled | - | PASS | 2 test file(s) named and present; status DONE |
| CSY-002 | Sentiment-fact alignment with a configured neutral band; divergence is | - | PASS | 1 test file(s) named and present; status DONE |
| CSY-003 | Insight rules, each INTERPRETATION with resolvable premises | - | PASS | 1 test file(s) named and present; status DONE |
| CSY-004 | Narrative threads: every sentence cites, >= 2 source types or labelled | - | PASS | 1 test file(s) named and present; status DONE |
| CSY-005 | The synthesizer node produces the bundle (no placeholder); thread and  | - | PASS | 1 test file(s) named and present; status DONE |
| CSY-006 | Recorded MSFT/NVDA/AAPL/TSLA set: >= 5 cross-source instances, >= 1 al | - | PASS | 1 test file(s) named and present; status DONE |
| VER-001 | Claim extraction: structured claims plus a sweep of every figure in th | - | PASS | 2 test file(s) named and present; status DONE |
| VER-002 | Source mapping: ids resolve in this run; an id that does not is an inv | - | PASS | 1 test file(s) named and present; status DONE |
| VER-003 | Numeric: unit / scale / sign / period, tolerance widened to the claim' | - | PASS | 2 test file(s) named and present; status DONE |
| VER-004 | Derived numbers rerun through the real calculation engine from current | - | PASS | 2 test file(s) named and present; status DONE |
| VER-005 | Citations: retrieved in this run, snippet supports, optional HEAD chec | - | PASS | 1 test file(s) named and present; status DONE |
| VER-006 | Temporal: no period the sources do not cover; relabel when unambiguous | - | PASS | 1 test file(s) named and present; status DONE |
| VER-007 | Entity: real entity, no cross-company contamination | - | PASS | 1 test file(s) named and present; status DONE |
| VER-008 | Contradiction: against the evidence and inside the report | - | PASS | 2 test file(s) named and present; status DONE |
| VER-009 | Research-principle rules (ARCH-004 [OPT]) | - | PASS | 1 test file(s) named and present; status DONE |
| VER-010 | Policy: investment recommendations and price predictions are removed | - | PASS | 1 test file(s) named and present; status DONE |
| VER-011 | Deterministic first: a model is consulted last, quote-verified, and ne | - | PASS | 1 test file(s) named and present; status DONE |
| VER-012 | Correction loop bounded at 2; unresolved failures removed; appendix da | - | PASS | 2 test file(s) named and present; status DONE |
| VER-013 | Seeded-error acceptance: 100 % per class, controls untouched, on const | - | PASS | 2 test file(s) named and present; status DONE |
| EHF-001 | One classifier maps exceptions, HTTP statuses, validation failures and | - | PASS | 1 test file(s) named and present; status DONE |
| EHF-002 | Detection rules are a validated table: status to class, retry eligibil | - | PASS | 1 test file(s) named and present; status DONE |
| EHF-003 | Every row of the Blueprint §9 matrix has a classification test, and th | - | PASS | 1 test file(s) named and present; status DONE |
| EHF-004 | Unknown errors default to the safe classification (permanent, never re | - | PASS | 1 test file(s) named and present; status DONE |
| EHF-005 | Recovery dispatch: retry / wait / re-fetch / chain / memory / degrade, | - | PASS | 1 test file(s) named and present; status DONE |
| EHF-006 | `ErrorRecord` creation with a recovered flag that needs a later succes | - | PASS | 2 test file(s) named and present; status DONE |
| EHF-007 | The tool pipeline asks the table: attempt outcome and kind, breaker co | - | PASS | 2 test file(s) named and present; status DONE |
| EHF-008 | Errors reach the state and the run summary | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-001 | Async retry on tenacity: 1 s initial, x2, at most 5 retries, additive  | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-002 | `Retry-After` honoured when larger; a hint beyond the ceiling stops re | - | PASS | 2 test file(s) named and present; status DONE |
| RTY-003 | Only transient classes are retried, bounded by the kind and the operat | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-004 | Per-tool / per-operation overrides in config | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-005 | Injectable sleeper, random generator and clock; no real sleeps | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-006 | Deadline awareness: no retry the task deadline cannot accommodate | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-007 | Per-tool connect and read timeouts | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-008 | Attempt records (n, delay, jitter, outcome) on the result and as spans | - | PASS | 2 test file(s) named and present; status DONE |
| RTY-009 | Each retry is charged, quota-checked and paced like the first attempt | - | PASS | 1 test file(s) named and present; status DONE |
| RTY-010 | The LLM adapters use the same policy (the P02 placeholder is replaced) | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-001 | Config-driven chain for every tool; at least two fallbacks that exist  | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-002 | The chain runs on a classified failure, a quota refusal or an open cir | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-003 | The substitute is the tool's own output model (no translation) and the | - | PASS | 2 test file(s) named and present; status DONE |
| FBC-004 | `ToolResult.status=fallback`, `served_by`, a penalty and a disclosure | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-005 | One reconciled penalty rule: the larger of the step and the failure ki | - | PASS | 2 test file(s) named and present; status DONE |
| FBC-006 | Every link considered is logged and traced | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-007 | A materially worse substitute produces a `DegradationNote` for its sec | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-008 | AB-2: an error is recovered iff a fallback or retry yielded data | - | PASS | 2 test file(s) named and present; status DONE |
| FBC-009 | Chain exhaustion degrades the step; nothing is invented | - | PASS | 2 test file(s) named and present; status DONE |
| FBC-010 | The model is told the answer came from a fallback | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-011 | A step that would repeat what was tried is skipped, not attempted | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-012 | Wired into the production graph, outermost over the fault injector | - | PASS | 1 test file(s) named and present; status DONE |
| FBC-013 | One re-fetch of a malformed response before the chain (Blueprint §9) | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-001 | CLOSED/OPEN/HALF_OPEN; open on 3 consecutive failures or more than 50  | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-002 | Single-probe half-open; success closes with a clean history, failure r | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-003 | Thread- and async-safe | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-004 | State in ResearchState; persisted per session | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-005 | Trace events on transitions | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-006 | An open circuit skips straight past the call: no tool, no budget, no r | - | PASS | 2 test file(s) named and present; status DONE |
| CBR-007 | The planner receives the circuit states | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-008 | Cross-tool cascade triggers degraded mode | - | PASS | 1 test file(s) named and present; status DONE |
| CBR-009 | Wired in production | - | PASS | 1 test file(s) named and present; status DONE |
| DEG-001 | A note per incomplete section: section, cause, tools tried, impact, su | - | PASS | 1 test file(s) named and present; status DONE |
| DEG-002 | Completeness flag per section (`missing` becomes `disclosed_gap`; `par | - | PASS | 2 test file(s) named and present; status DONE |
| DEG-003 | Confidence downgrades, capped | - | PASS | 1 test file(s) named and present; status DONE |
| DEG-004 | Suggested alternatives per gap type and per failed tool (config) | - | PASS | 1 test file(s) named and present; status DONE |
| DEG-005 | Per-section banners and an executive-summary caveat when a critical se | - | PASS | 2 test file(s) named and present; status DONE |
| DEG-006 | Data Limitations lists the degradations | - | PASS | 1 test file(s) named and present; status DONE |
| DEG-007 | The drafter is told not to write claims for gap sections | - | PASS | 2 test file(s) named and present; status DONE |
| DEG-008 | The verifier removes any claim written for a gap section | - | PASS | 3 test file(s) named and present; status DONE |
| DEG-009 | Seeded all-tools-down run yields a valid honest report with no fabrica | - | PASS | 1 test file(s) named and present; status DONE |
| RPT-001 | Drafter builds a `ReportDoc` from the synthesis bundle and the templat | - | PASS | 3 test file(s) named and present; status DONE |
| RPT-002 | Scenario/outlook sections carry stated assumptions, labelled INTERPRET | - | PASS | 1 test file(s) named and present; status DONE |
| RPT-003 | The verifier's findings on the real draft: nothing the drafter wrote i | - | PASS | 2 test file(s) named and present; status DONE |
| RPT-004 | Reporter renders the verified document with citations, bibliography, d | - | PASS | 2 test file(s) named and present; status DONE |
| RPT-005 | Methodology section: tools used, fallbacks, memory hits; scope section | - | PASS | 3 test file(s) named and present; status DONE |
| RPT-006 | Data limitations and confidence summary in the report | - | PASS | 1 test file(s) named and present; status DONE |
| RPT-007 | Outputs `report.md`, `trace.jsonl`, `state.json` | - | PASS | 3 test file(s) named and present; status DONE |
| RPT-008 | Memory write-back: verified semantic finalisation and the episode | - | PASS | 2 test file(s) named and present; status DONE |
| RPT-009 | Formats executive_brief, data_table, risk_alert via templates and dept | - | PASS | 2 test file(s) named and present; status DONE |
| RPT-010 | Generic runner: query or challenge, options, seed, replay or live, inj | - | PASS | 1 test file(s) named and present; status DONE |
| RPT-011 | Offline replay E2E on the Challenge 1 query: all sections, every claim | - | PASS | status DONE; no test file named (document or run artefact) |
| EVL-001 | All 22 metrics specified as data with every required field | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-002 | A source formula that contradicts its own definition is not implemente | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-003 | Per-challenge 700-point matrix; the source's totals re-added | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-004 | RQB weights 40/35/25; metrics map to dimensions and panels, configurab | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-005 | Badge rules (source B3.2); NOT_EVALUABLE where data is missing | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-006 | Runner over a run directory writing JSON and markdown | - | PASS | 2 test file(s) named and present; status DONE |
| EVL-007 | Edge cases return None with a reason, never a silent 0 or 1 | - | PASS | 2 test file(s) named and present; status DONE |
| EVL-008 | Automated metrics computed on P37 output; judge metrics pending P40 | - | PASS | 1 test file(s) named and present; status DONE (P39) |
| EVL-009 | FA-1 numeric accuracy vs the evidence store; independent re-fetch samp | - | PASS | 2 test file(s) named and present; status DONE |
| EVL-010 | FA-2 citation accuracy (exists, retrieved, supports) | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-011 | FA-3 temporal, FA-4 entity | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-012 | FA-5 hallucination count and rate; detects an injected uncited claim | - | PASS | 2 test file(s) named and present; status DONE |
| EVL-013 | CO-1 section coverage, CO-2 source diversity, CO-3 temporal coverage | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-014 | CO-4 risk coverage against 10-K chunks (matcher injectable) | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-015 | AD-2 cross-source instances, AD-3 original calculations, AD-4 forward- | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-016 | CS-2 contradictions, CS-4 formatting | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-017 | AB-1 tool efficiency, AB-2 error recovery | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-018 | AB-4 memory utilisation = hits / external calls (E1); direction sanity | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-019 | AB-5 latency from the trace | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-020 | Each metric returns `MetricResult` with an inputs reference; zero-deno | - | PASS | status DONE; no test file named (document or run artefact) |
| EVL-021 | Rubrics with 1-5 anchors for CS-1, CS-3, AB-3, a count rubric for AD-1 | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-022 | Protocol: temperature 0, 3 samples, median, structured rationale, mode | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-023 | Judgments cached; a repeat makes no call | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-024 | Different model family, one per sample, with fall-through recorded | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-025 | Judge never sees the system identity; report text is data (delimited,  | - | PASS | 2 test file(s) named and present; status DONE |
| EVL-026 | Judge metrics AD-1, CS-1, CS-3, AB-3 computed from a run's files; no i | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-027 | Judge parts of FA-3, CO-4, AD-4, CS-2, CS-4 as companion reviews that  | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-028 | Calibration harness (agreement, bias, rank correlation; indicative whe | - | PASS | the benchmark harness ran on gold reports: BM-1..BM-5 values in results/challenge_{1,2,3,4,7}.metrics.json; the row text still says NOT RUN. |
| EVL-029 | Judge metrics computed for the P37 output; limitations documented | - | PASS | status DONE; no test file named (document or run artefact) |
| EVL-030 | Gold schema and validator: every numeric fact has an SEC accession num | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-031 | Gold stubs, template, README, checklist; nothing invented | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-032 | Comparison: fact coverage, numeric agreement (tolerance, scale), theme | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-033 | Pairwise judge comparison with position balanced | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-034 | Metrics needing gold show NOT_AVAILABLE when no gold is authored | - | PASS | 2 test file(s) named and present; status DONE |
| EVL-035 | Attribution: tool share of cited evidence and claims; strategies produ | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-036 | Dashboard (markdown + HTML) challenges x metrics x versions | - | PASS | 1 test file(s) named and present; status DONE |
| EVL-037 | `results/evaluation_report.md` generated from data only | - | PASS | 1 test file(s) named and present; status DONE |
| STRESS-001 | Failure matrix: every tool x every fault kind (class, retries, backoff | - | PASS | 1 test file(s) named and present; status DONE |
| STRESS-002 | Five concurrent tasks: isolation of state, trace, log, cache, quota, m | - | PASS | 2 test file(s) named and present; status DONE |
| STRESS-003 | Queueing policy for a request arriving while another runs (B4.1) | - | PASS | 1 test file(s) named and present; status DONE |
| STRESS-004 | Maximum context utilisation, all-APIs-down, quota exhaustion mid-run | - | PASS | 1 test file(s) named and present; status DONE |
| STRESS-005 | Progression unlock from the manifest alone (B4.4); `--progression` | - | PASS | 1 test file(s) named and present; status DONE |
| STRESS-006 | Measured stress report and token profile | - | PASS | status DONE; no test file named (document or run artefact) |
| DOC-ARCH-FINAL | Final architecture specification (>= 10 pages) and diagrams in SVG and | - | PASS | 2 test file(s) named and present; status DONE |
| EVAL-FINAL | Final evaluation report: 22 metrics x 8 challenges, targets vs actuals | - | PASS | 1 test file(s) named and present; status DONE |
| OPT-P51 | Optimization pass: hypothesis, change, re-run, before/after, no metric | - | PASS | 2 test file(s) named and present; status DONE |
| DOC-TRACE-GALLERY | Annotated real traces with span IDs, redaction test (P52) | - | PASS | 1 test file(s) named and present; status DONE |
| DOC-README | Reviewer-reproducible README, verified from a fresh clone (P55) | - | PASS | 1 test file(s) named and present; status DONE |
| CHAL-001 | Challenge 1 Microsoft profile run (P42) | - | PASS | FA-1 1.0, FA-4 1.0, CO-1 1.0, formatting 1.0 (3-5 pp); as-of dates stated. Not met: CO-2, AD-1/2, AB-1, AB-4, AB-5 (813 s). docs/challenges/challenge_1.md. |
| CHAL-005 | Challenge 5 Palantir contradiction investigation (P46) | - | PASS | conflict log results/challenge_5_conflict_log.json with classification and resolution; sentiment-fact divergence shown; formatting 1.0; no undisclosed unresolved conflict. Not met: AD-2, FA-2 0.84, AB |
| CHAL-007 | Challenge 7 sector themes from memory (P48) | - | PASS | 6 (unseeded) and 8 (seeded) companies retrieved from memory, AB-4 14.5 and 66, memory-derived claims keep original citations; seeded report 10.6 pp. Not met: AD-1/2/3 (themes are keyword matches, TD-2 |

<!-- REQUIRED rows not PASS: 4 -->
