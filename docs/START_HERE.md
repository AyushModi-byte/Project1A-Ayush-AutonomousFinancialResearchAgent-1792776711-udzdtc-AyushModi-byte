# START HERE — ARA-1 Build Kit

## What is in this kit
| File | Purpose |
|---|---|
| `PRD.md` | Full product requirements (94 sections + traceability matrix) |
| `ARCHITECTURE_BLUEPRINT.md` | Architecture, state, tools, memory, synthesis, errors, evaluation, testing, observability, repo tree, dependency graph, risks |
| `CLAUDE.md` | Standing rules Claude Code auto-reads every session (put in repo root) |
| `IMPLEMENTATION_PROMPTS_PART1.md` | P01–P20 |
| `IMPLEMENTATION_PROMPTS_PART2.md` | P21–P41 |
| `IMPLEMENTATION_PROMPTS_PART3.md` | P42–P57 (challenges, stress, docs, final audit) |
| `PROJECT_PROGRESS.md`, `docs/DECISIONS.md`, `docs/REQUIREMENT_TRACEABILITY.md`, `docs/TECHNICAL_DEBT.md`, `ERROR_LOG.md` | Living-document templates |

## Setup
1. Create the repo folder `Project1A-[YourName]-AutonomousFinancialResearchAgent`.
2. Copy every file from this kit into it (keep `docs/` layout). Put the original project PDF at `docs/source/project_document.pdf`.
3. Open Claude Code in that folder. Get free keys ready: one free LLM provider (P02 will verify which are currently free), FMP, Tavily; and a contact email for the SEC User-Agent.
4. Paste the STARTING PROMPT below. After it finishes, paste P02 from Part 1, and so on **one at a time**.

## Build order
| Prompt | Title | Depends on | Primary files | Acceptance (short) |
|---|---|---|---|---|
| P01 | Repository foundation & standards | – | repo tree, pyproject, Makefile, living docs | clean-venv install; make check green; docs initialized |
| P02 | Config, env, free-tier verification, LLM layer | P01 | ara/config.py, agent/llm/, docs/API_VIABILITY.md | 2 free LLM adapters; viability doc with evidence |
| P03 | Error audit scaffold & claims ledger | P01 | docs/ERROR_AUDIT_LEDGER.md, ERROR_LOG.md | 7 evidenced errors + guards |
| P04 | Domain models, logging, tracing | P01 | ara/models/, ara/logging.py, ara/tracing.py | all state fields; secrets redacted; trace schema valid |
| P05 | Tool abstraction, registry, cache, budget | P02,P04 | tools/tool_registry.py, ara/cache.py, ara/budget.py | full pipeline via test tool; manifest unlock |
| P06 | Cassette infra & fault injector | P05 | tests/fixtures, agent/fault_injection.py | deterministic seeded injection |
| P07 | T01 sec_filing_search | P05,P06 | tools/sec_edgar.py | sectioned 10-K with provenance; UA/rate compliance |
| P08 | T04 financial_data_api | P05,P06,P07 | tools/financial_api.py | canonical statements from ≥2 providers |
| P09 | T02 web_search | P05,P06 | tools/web_search.py | deduped, tiered, robots-respecting |
| P10 | T03 earnings_transcript | P05,P06,P07 | tools/earnings.py | Q&A chunking; honest fallback |
| P11 | T05 news_sentiment | P05,P09 | tools/news_sentiment.py | deterministic sentiment + aggregation |
| P12 | T08 company_profile | P07,P08 | tools/company_profile.py | cross-verified profile with as_of |
| P13 | T09 peer_comparison | P08,P12 | tools/peer_comparison.py | aligned matrix + segment mode |
| P14 | T12 calculation_engine | P05 | tools/calculator.py, tools/formulas.yaml | tested verified formulas |
| P15 | Vector DB, chunkers, T06/T07 | P02,P04,P05 | memory/vector_store.py, memory/chunking.py | store→search round trip; dedupe |
| P16 | T11 fact_checker | P14,P15 | tools/fact_checker.py | catches wrong claims; independence logic |
| P17 | T10 report_generator & Report AST | P14 | tools/report_gen.py, templates | cited, tagged, degradation-aware rendering |
| P18 | Short-term memory | P15 | memory/context_manager.py | budget kept; pinned facts intact |
| P19 | Semantic memory service | P15 | memory/recall.py | cross-session recall; substitution counters |
| P20 | Episodic memory | P15 | memory/episodic.py | hints change plan order |
| P21 | Query analyzer | P02,P04 | agent/query_analyzer.py, agent/intake.py | 8 challenge queries classified |
| P22 | Query disambiguation & edge cases | P21 | agent/disambiguation.py | ask/assume; private/IPO handling |
| P23 | Planner | P18-P22 | agent/planner.py | validated, memory-aware plans |
| P24 | ReAct executor & guards | P05,P23 | agent/core.py, agent/guards.py | duplicate/premature guards; decision logs |
| P25 | LangGraph assembly + CLI | P24 | graph/build.py, graph/nodes.py | skeleton E2E; checkpoint resume |
| P26 | Routing, replanning, gap checker | P25 | graph/routing.py | all branches tested; bounded loops |
| P27 | Evidence normalization | P07,P08,P14 | synthesis/normalize/, synthesis/temporal.py | fiscal-correct normalized evidence |
| P28 | Conflict detection | P27 | synthesis/engine.py | labelled-fixture precision/recall |
| P29 | Conflict resolution | P28 | synthesis/conflict_resolver.py, confidence.py | protocol traceable; no averaging |
| P30 | Synthesis engine (threads, alignment) | P29,P14 | synthesis/narrative.py, sentiment_fact.py | ≥5 cross-source instances; all sentences cited |
| P31 | Fact verification pipeline | P16,P17,P30 | verification/ | 100% seeded errors caught |
| P32 | Error handling framework | P05 | agent/error_handler.py | classification matrix tested |
| P33 | Retry/backoff/jitter | P32 | agent/error_handler.py (retry) | 1,2,4,8,16s + 0–500ms jitter verified |
| P34 | Fallback chains | P32,P33 | agent/fallback_chains.py, config/fallbacks.yaml | ≥2 fallbacks per tool; disclosed |
| P35 | Circuit breaker | P32 | agent/circuit_breaker.py | state machine tests; skip-to-fallback |
| P36 | Graceful degradation | P34,P35 | agent/degradation.py | honest partial report, no fabrication |
| P37 | Full report pipeline | P25,P30,P31,P36,P17 | graph/, scripts/run_challenge.py | E2E replay C1; artifacts valid |
| P38 | Evaluation framework & specs | P37 | evaluation/metric_specs.yaml, scoring.py | 22 metrics specified; scoring sums = 700 |
| P39 | Automated metrics | P38 | evaluation/metrics.py | known-answer tests pass |
| P40 | LLM-as-judge | P38 | evaluation/judge.py, rubrics/ | calibrated, injection-safe judge |
| P41 | Benchmark infra & dashboard | P39,P40 | evaluation/benchmarks/, dashboard.py | gold validator; dashboard renders |
| P42 | Challenge 1 — Microsoft profile | P37,P41 | results/challenge_1.md | criteria in prompt met |
| P43 | Challenge 2 — Apple earnings | P42 | results/challenge_2.md | sourced consensus or disclosed gap |
| P44 | Challenge 3 — Tesla risk | P43 | results/challenge_3.md | CO-4 mapping verified |
| P45 | Challenge 4 — Cloud comparison | P44 | results/challenge_4.md, docs/demo_script.md | comparability explicit |
| P46 | Challenge 5 — Palantir contradiction | P45 | results/challenge_5.md | conflict log complete |
| P47 | Challenge 6 — Banks (ambiguous) | P46 | results/challenge_6*.md | disambiguation doc + analysis |
| P48 | Challenge 7 — Sector via memory | P47 | results/challenge_7.md, scripts/seed_corpus.py | ≥3 companies from memory; AB-4 reported |
| P49 | Challenge 8 — NVIDIA under failures | P48 | results/challenge_8.md | ≥50% injected failures proven |
| P50 | Failure injection, stress, unlock tests | P49 | results/stress_test_report.md | no crashes; measured numbers |
| P51 | Optimization pass | P50 | docs/optimization_log.md | ≥3 quantified optimizations |
| P52 | Trace gallery | P51 | docs/trace_gallery.md | 5–8 real annotated traces |
| P53 | Evaluation report (final) | P51 | docs/evaluation_report_final.md | all metrics × challenges traceable |
| P54 | Architecture docs & diagram | P51 | docs/architecture_specification_final.md | ≥10 pp; matches code |
| P55 | README | P54 | README.md | clean-clone reproducible |
| P56 | Final repository audit | P52-P55 | FINAL_AUDIT_REPORT.md | PASS/FAIL/PARTIAL/NOT VERIFIED per REQ |
| P57 | Final acceptance & submission readiness | P56 | docs/submission_checklist.md, docs/viva_prep.md | all REQUIRED PASS |

**Parallel-safe groups** (separate sessions/branches): P07–P12 + P14 after P06 · P18–P20 · P21–P22 · P32–P36 alongside P27–P30. Everything else is sequential.

## STARTING PROMPT (paste this into Claude Code first)
```
You are implementing ARA-1 (Autonomous Financial Research Agent). Work strictly by the rules in CLAUDE.md.

Do these steps, in order, and nothing beyond them:
1. Inspect the repository: git status, file tree, existing files. Report the baseline.
2. Read PRD.md, ARCHITECTURE_BLUEPRINT.md, PROJECT_PROGRESS.md, docs/DECISIONS.md, docs/REQUIREMENT_TRACEABILITY.md, docs/TECHNICAL_DEBT.md, CLAUDE.md.
3. Confirm PROJECT_PROGRESS.md, docs/DECISIONS.md, docs/REQUIREMENT_TRACEABILITY.md, docs/TECHNICAL_DEBT.md and ERROR_LOG.md exist and are initialized (initialize any that are missing from the templates).
4. Establish the baseline (run whatever checks exist; record results).
5. Implement ONLY IMPLEMENTATION PROMPT 01 (Repository Foundation and Engineering Standards) exactly as written in IMPLEMENTATION_PROMPTS_PART1.md.
6. Test it (make check, clean-venv install) and validate every acceptance criterion of P01.
7. Update README stub, docs/DECISIONS.md (incl. ADR-010), docs/REQUIREMENT_TRACEABILITY.md (import all PRD matrix rows), docs/TECHNICAL_DEBT.md, and PROJECT_PROGRESS.md (mark P01 COMPLETED only if every criterion holds; set Next Recommended Task = P02).
8. Stop. Report: what you did, validation results, decisions, debt logged. Do NOT start P02.
```

## Notes
- The project spec contains seven deliberate errors; P03 audits them independently. Ask me for a verification of any specific suspicion whenever you want.
- Results (challenge reports, metrics) must come from real runs; nothing in this kit contains fabricated outputs.
- Free-tier facts (quotas, which endpoints are free, which models are free) change often — P02 verifies them before code depends on them.
