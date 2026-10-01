# Requirement Traceability

Maintained continuously by Claude Code. Imported by P01 on 2026-10-01: all 56 rows of the PRD Traceability Matrix (grouped rows such as TOOL-001..012 kept grouped as in the PRD). "Source ref" is filled once P03 builds the claims ledger. Each later prompt updates its rows.

Chain: Project document → PRD section → Requirement → Component → Files → Tests → Evaluation metric → Challenge → Status.

| REQ | Name | Class | Source ref (project doc) | PRD § | Component | Files | Tests | Metric | Challenge | Impl. prompt | Status (NOT_STARTED/IN_PROGRESS/DONE/VERIFIED) | Evidence |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| FR-001 | Autonomous query planning | REQ | TBD (P03 ledger) | §16 | planner | agent/planner.py (via graph/) | tests/test_agent.py::planner | AB-3 | all | P23 | NOT_STARTED | – |
| FR-002 | Query analysis/classification | REQ | TBD (P03 ledger) | §14 | query_analyzer | agent/query_analyzer.py | test_query_analyzer | AB-3 | 6 | P21 | NOT_STARTED | – |
| FR-003 | Disambiguation + assumptions | REQ | TBD (P03 ledger) | §15 | disambiguation | agent/disambiguation.py | test_disambiguation | AB-3,CS-1 | 6 | P22 | NOT_STARTED | – |
| FR-004 | Hybrid ReAct/P&E loop | REQ | TBD (P03 ledger) | §17 | executor | agent/core.py | test_agent | AB-1 | all | P24 | NOT_STARTED | – |
| FR-005 | Replanning | REQ | TBD (P03 ledger) | §12, §16 | graph router | graph/routing.py | test_routing | AB-3 | 4,5,8 | P26 | NOT_STARTED | – |
| FR-006 | Templated professional report | REQ | TBD (P03 ledger) | §44 | reporter | tools/report_gen.py | test_report | CS-4,CO-1 | all | P17, P37 | NOT_STARTED | – |
| FR-007 | Urgency/format adaptation | REQ | TBD (P03 ledger) | §7 | intake | agent/intake.py | test_intake | AB-5 | – | P21 | NOT_STARTED | – |
| FR-008 | Dynamic tool unlock | REQ | TBD (P03 ledger) | §18 | registry manifest | tools/tool_registry.py, tools/manifest.yaml | test_registry_unlock | – | 2,4,6,7 | P05, P50 | NOT_STARTED | – |
| FR-009 | Private/IPO/thin-history handling | REQ | TBD (P03 ledger) | §15 | edge-case policy | agent/disambiguation.py | test_edge_cases | FA-5 | 6 | P22 | NOT_STARTED | – |
| FR-010 | Rate-of-change flag | REQ | TBD (P03 ledger) | §14, §36 | temporal monitor | agent/query_analyzer.py | test_temporal_flag | FA-3 | 6 | P21 | NOT_STARTED | – |
| FR-011 | Multi-fiscal-year dates | REQ | TBD (P03 ledger) | §36 | fiscal calendar | synthesis/temporal.py | test_fiscal | FA-3 | 1–8 | P27 | NOT_STARTED | – |
| FR-012 | Tool-call budget/iteration caps | REQ | TBD (P03 ledger) | §83 | budget | ara/budget.py | test_budget | AB-1 | 8 | P05 | NOT_STARTED | – |
| FR-020 | Fact verification pipeline | REQ | TBD (P03 ledger) | §43 | verifier | verification/ | test_verification | FA-1,FA-5 | all | P31 | NOT_STARTED | – |
| FR-021 | Citation verification | REQ | TBD (P03 ledger) | §45 | citation verifier | verification/citations.py | test_citations | FA-2 | all | P31 | NOT_STARTED | – |
| ARCH-001 | LangGraph StateGraph | REQ | TBD (P03 ledger) | §12 | graph | graph/build.py | test_graph_paths | – | all | P25 | NOT_STARTED | – |
| ARCH-002 | Checkpointing | REQ | TBD (P03 ledger) | §12 | checkpointer | graph/checkpoint.py | test_resume | – | 8 | P25 | NOT_STARTED | – |
| ARCH-003 | Multi-agent extensibility | REQ | TBD (P03 ledger) | §11 | interfaces | ARCHITECTURE §2 | test_interfaces | – | – | P25 | NOT_STARTED | – |
| ARCH-004 | Explicit research-principles validators | OPT | TBD (P03 ledger) | §43 | principle engine | verification/principles.py | test_principles | CS-2 | 5 | P31 | NOT_STARTED | – |
| TOOL-001..012 | The 12 tools | REQ | TBD (P03 ledger) | §19 | tools | tools/*.py | test_tools | AB-1,AB-2 | see §75 | P07–P17 | NOT_STARTED | – |
| TOOL-013 | Registry+validation+dispatch | REQ | TBD (P03 ledger) | §18, §21 | registry | tools/tool_registry.py | test_registry | – | all | P05 | NOT_STARTED | – |
| TOOL-014 | OpenAI/Anthropic schema adapters | REQ | TBD (P03 ledger) | §18 | schemas | tools/schemas/ | test_schemas | – | – | P05 | NOT_STARTED | – |
| MEM-001 | Short-term/context manager | REQ | TBD (P03 ledger) | §23 | context mgr | memory/context_manager.py | test_memory | AB-3 | 8 | P18 | NOT_STARTED | – |
| MEM-002 | Semantic vector memory | REQ | TBD (P03 ledger) | §24, §30 | vector store | memory/vector_store.py | test_memory | AB-4 | 7 | P15, P19 | NOT_STARTED | – |
| MEM-003 | Episodic memory | REQ | TBD (P03 ledger) | §25 | episodic | memory/episodic.py | test_episodic | AB-3 | 2–8 | P20 | NOT_STARTED | – |
| MEM-004 | Metadata schema (9 source fields) | REQ | TBD (P03 ledger) | §31 | models | ara/models/memory.py | test_models | – | 7 | P04, P15 | NOT_STARTED | – |
| MEM-005 | Structure-aware chunking | REQ | TBD (P03 ledger) | §28 | chunkers | memory/chunking.py | test_chunking | AB-4 | 3,7 | P15 | NOT_STARTED | – |
| MEM-006 | Post-C7 corpus unlock | REQ | TBD (P03 ledger) | §24 | seed corpus | scripts/seed_corpus.py | test_seed | AB-4 | 7 | P48 | NOT_STARTED | – |
| SYN-001 | Configurable reliability tiers | REQ | TBD (P03 ledger) | §34 | tiers | synthesis/tiers.py, config/source_tiers.yaml | test_tiers | AD-2 | 5 | P27 | NOT_STARTED | – |
| SYN-002 | 6-step conflict protocol | REQ | TBD (P03 ledger) | §38 | resolver | synthesis/conflict_resolver.py | test_conflicts | CS-2,FA-1 | 5 | P29 | NOT_STARTED | – |
| SYN-003 | Narrative threading | REQ | TBD (P03 ledger) | §41 | narrative | synthesis/narrative.py | test_narrative | AD-1,AD-2 | 5,7 | P30 | NOT_STARTED | – |
| SYN-004 | Quantitative triangulation | REQ | TBD (P03 ledger) | §39 | engine | synthesis/engine.py | test_triangulation | FA-1 | 4,5 | P30 | NOT_STARTED | – |
| SYN-005 | Sentiment–fact alignment | REQ | TBD (P03 ledger) | §40 | engine | synthesis/sentiment_fact.py | test_alignment | AD-1 | 5 | P30 | NOT_STARTED | – |
| SYN-006 | Entity/temporal/unit/metric normalization | REQ | TBD (P03 ledger) | §33 | normalizers | synthesis/normalize/ | test_normalize | FA-3,FA-4 | all | P27 | NOT_STARTED | – |
| SYN-007 | Uncertainty propagation | REQ | TBD (P03 ledger) | §33 | confidence | synthesis/confidence.py | test_confidence | – | 8 | P30, P36 | NOT_STARTED | – |
| ERR-001 | Retry+backoff(1s×2,max5)+jitter(0–500ms) | REQ | TBD (P03 ledger) | §47–49 | retry | agent/error_handler.py | test_retry | AB-2 | 8 | P33 | NOT_STARTED | – |
| ERR-002 | ≥2 fallbacks per tool | REQ | TBD (P03 ledger) | §52 | fallback chains | agent/fallback_chains.py | test_fallbacks | AB-2 | 8 | P34 | NOT_STARTED | – |
| ERR-003 | Circuit breaker | REQ | TBD (P03 ledger) | §53 | breaker | agent/circuit_breaker.py | test_breaker | AB-2 | 8 | P35 | NOT_STARTED | – |
| ERR-004 | Graceful degradation | REQ | TBD (P03 ledger) | §54 | degrader | agent/degradation.py | test_degradation | CO-1 | 8 | P36 | NOT_STARTED | – |
| ERR-005 | Hallucination/circular/premature guards | REQ | TBD (P03 ledger) | §55–57 | guards | agent/guards.py | test_guards | FA-5,AB-1 | all | P24 | NOT_STARTED | – |
| ERR-006 | Failure injection (10%/50%) | REQ | TBD (P03 ledger) | §73 | injector | tests/faults/, scripts/inject.py | test_injection | AB-2 | 8 | P06, P50 | NOT_STARTED | – |
| EVAL-001..022 | 22 source metrics | REQ | TBD (P03 ledger) | §62, §63 | metrics | evaluation/metrics.py | test_metrics | self | all | P38, P39 | NOT_STARTED | – |
| EVAL-023 | LLM-as-judge | REQ | TBD (P03 ledger) | §65 | judge | evaluation/judge.py | test_judge | CS,AD | all | P40 | NOT_STARTED | – |
| EVAL-024 | Gold benchmark (MSFT/AAPL/TSLA) | REQ | TBD (P03 ledger) | §66 | benchmarks | evaluation/benchmarks/ | test_benchmarks | FA | 1–3 | P41 | NOT_STARTED | – |
| EVAL-025 | Dashboard/report | REQ | TBD (P03 ledger) | §61 | dashboard | evaluation/dashboard.py | test_dashboard | – | all | P41 | NOT_STARTED | – |
| EVAL-026 | RQB weighting + 700-pt matrix | REQ | TBD (P03 ledger) | §61 | scorer | evaluation/scoring.py | test_scoring | – | all | P41 | NOT_STARTED | – |
| EVAL-027 | Badges | REQ | TBD (P03 ledger) | §61 | scorer | evaluation/badges.py | test_badges | – | all | P41 | NOT_STARTED | – |
| TEST-001..007 | Test pyramid levels | REQ | TBD (P03 ledger) | §67–73 | tests/ | tests/ | CI | – | – | P01 (infra), all | IN_PROGRESS | P01: tests/{unit,component,integration,e2e,stress,faults,fixtures}, pytest-socket guard, markers |
| OBS-001 | Trace schema+export | REQ | TBD (P03 ledger) | §60 | tracing | ara/tracing.py | test_trace | – | all | P04 | NOT_STARTED | – |
| OBS-002 | Trace gallery 5–8 | REQ | TBD (P03 ledger) | §87 | gallery script | scripts/build_trace_gallery.py, docs/trace_gallery.md | test_gallery | – | – | P52 | NOT_STARTED | – |
| OBS-003 | Decision logging/confidence/disagreement/attribution | REQ | TBD (P03 ledger) | §58 | tracing+eval | ara/tracing.py, evaluation/attribution.py | test_attribution | – | 5 | P04, P41 | NOT_STARTED | – |
| OBS-004 | Token/latency accounting | REQ | TBD (P03 ledger) | §58 | usage | ara/usage.py | test_usage | AB-5 | all | P04 | NOT_STARTED | – |
| DOC-001..009 | Docs & artifacts (§76) | REQ | TBD (P03 ledger) | §76 | docs | docs/, README.md | doc lint | – | – | P01 (stubs), P52–P55 | IN_PROGRESS | P01: README stub, .zetheta-project.json, living docs initialized |
| SEC-001 | Secrets hygiene | REQ | TBD (P03 ledger) | §81 | logging/gitignore | ara/logging.py | test_redaction | – | – | P01 (.gitignore), P04 | IN_PROGRESS | P01: .gitignore excludes .env; redaction pending P04 |
| SEC-002 | No recommendations/predictions | REQ | TBD (P03 ledger) | §81 | prompts+verifier | agent/prompts.py, verification/policy.py | test_policy | – | all | P37 | NOT_STARTED | – |
| SEC-003 | EDGAR fair-access compliance | REQ | TBD (P03 ledger) | §81 | sec tool | tools/sec_edgar.py | test_sec_headers | – | 3,4,8 | P07 | NOT_STARTED | – |
| NFR-001..008 | Non-functional | REQ | TBD (P03 ledger) | §10, §82 | various | – | stress | AB-5 | 8 | P50 | NOT_STARTED | – |

Status meanings: DONE = implemented + tests pass; VERIFIED = confirmed by FINAL_AUDIT_REPORT.md (PASS).
