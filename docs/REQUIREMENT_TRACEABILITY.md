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
| MEM-002 | Semantic vector memory | REQ | TBD (P03 ledger) | §24, §30 | vector store, embedder | memory/embeddings.py, memory/vector_store.py (P15) | tests/unit/test_embeddings.py (25 tests) | AB-4 | 7 | P02 (Embedder), P15, P19 | IN_PROGRESS | P02: `Embedder` interface plus local sentence-transformers adapter; dimension read from the model at runtime and never hardcoded (PRD §29, ADR-004). Vector store itself pending P15 |
| MEM-003 | Episodic memory | REQ | TBD (P03 ledger) | §25 | episodic | memory/episodic.py | test_episodic | AB-3 | 2–8 | P20 | NOT_STARTED | – |
| MEM-004 | Metadata schema (9 source fields) | REQ | TBD (P03 ledger) | §31 | models | ara/models/memory.py | test_models | – | 7 | P04, P15 | NOT_STARTED | – |
| MEM-005 | Structure-aware chunking | REQ | TBD (P03 ledger) | §28 | chunkers | memory/chunking.py | test_chunking | AB-4 | 3,7 | P15 | NOT_STARTED | – |
| MEM-006 | Post-C7 corpus unlock | REQ | TBD (P03 ledger) | §24 | seed corpus | scripts/seed_corpus.py | test_seed | AB-4 | 7 | P48 | NOT_STARTED | – |
| SYN-001 | Configurable reliability tiers | REQ | A6.2 p.21 (ledger A-39) | §34 | tiers | config/source_tiers.yaml, synthesis/tiers.py (P27) | tests/unit/test_error_audit_guards.py::test_e2_news_outranks_social_media, ::test_e2_tier_numbers_are_contiguous_and_weights_strictly_decrease, ::test_e2_policy_does_not_decide_conflicts_on_tier_alone | AD-2 | 5 | P03 (audited order), P27 (engine) | IN_PROGRESS | P03: source document inverted tiers 4/5 (error E2); corrected order shipped as config with per-tier rationale and guard tests. Engine pending P27 |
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
| EVAL-023 | LLM-as-judge | REQ | TBD (P03 ledger) | §65 | judge, model routing | config/models.yaml (`judge` route), evaluation/judge.py (P40) | tests/unit/test_config.py::test_judge_leads_with_a_different_provider_than_reason, ::test_judge_candidates_are_deterministic | CS,AD | all | P02 (routing), P40 (judge) | IN_PROGRESS | P02: the `judge` task class leads with a different provider family from `reason` at temperature 0, which is Blueprint §11's bias mitigation (R8). Judge logic pending P40 |
| EVAL-024 | Gold benchmark (MSFT/AAPL/TSLA) | REQ | TBD (P03 ledger) | §66 | benchmarks | evaluation/benchmarks/ | test_benchmarks | FA | 1–3 | P41 | NOT_STARTED | – |
| EVAL-025 | Dashboard/report | REQ | TBD (P03 ledger) | §61 | dashboard | evaluation/dashboard.py | test_dashboard | – | all | P41 | NOT_STARTED | – |
| EVAL-026 | RQB weighting + 700-pt matrix | REQ | TBD (P03 ledger) | §61 | scorer | evaluation/scoring.py | test_scoring | – | all | P41 | NOT_STARTED | – |
| EVAL-027 | Badges | REQ | TBD (P03 ledger) | §61 | scorer | evaluation/badges.py | test_badges | – | all | P41 | NOT_STARTED | – |
| TEST-001..007 | Test pyramid levels | REQ | TBD (P03 ledger) | §67–73 | tests/ | tests/ | CI | – | – | P01 (infra), all | IN_PROGRESS | P01: tests/{unit,component,integration,e2e,stress,faults,fixtures}, pytest-socket guard, markers |
| OBS-001 | Trace schema+export | REQ | TBD (P03 ledger) | §60 | tracing | ara/tracing.py | test_trace | – | all | P04 | NOT_STARTED | – |
| OBS-002 | Trace gallery 5–8 | REQ | TBD (P03 ledger) | §87 | gallery script | scripts/build_trace_gallery.py, docs/trace_gallery.md | test_gallery | – | – | P52 | NOT_STARTED | – |
| OBS-003 | Decision logging/confidence/disagreement/attribution | REQ | TBD (P03 ledger) | §58 | tracing+eval | ara/tracing.py, evaluation/attribution.py | test_attribution | – | 5 | P04, P41 | NOT_STARTED | – |
| OBS-004 | Token/latency accounting | REQ | TBD (P03 ledger) | §58 | usage | agent/llm/base.py (`TokenUsage`), ara/usage.py (P04) | tests/unit/test_llm_base.py::test_billed_tokens_falls_back_to_the_sum_including_reasoning, ::test_usage_adds_elementwise, tests/component/test_llm_adapters.py::test_groq_generate_returns_text_usage_and_rate_limit_snapshot | AB-5 | all | P02 (per-call usage), P04 (per-node aggregation) | IN_PROGRESS | P02: every LLM call returns input/output/reasoning/total tokens and latency; Groq reasoning tokens counted separately because they bill against the 8000 TPM free-tier limit |
| DOC-001..009 | Docs & artifacts (§76) | REQ | TBD (P03 ledger) | §76 | docs | docs/, README.md | doc lint | – | – | P01 (stubs), P52–P55 | IN_PROGRESS | P01: README stub, .zetheta-project.json, living docs initialized |
| SEC-001 | Secrets hygiene | REQ | TBD (P03 ledger) | §81 | logging/gitignore, config | ara/config.py, ara/logging.py (P04), .gitignore, .env.example | tests/unit/test_config.py::test_secret_never_appears_in_repr_or_str, ::test_secret_requires_explicit_unwrap, tests/component/test_llm_adapters.py::test_adapter_errors_never_contain_the_api_key, tests/unit/test_verify_quotas.py::test_offline_report_never_contains_a_secret | – | – | P01 (.gitignore), P02 (SecretStr), P04 (log redaction) | IN_PROGRESS | P02: every key is SecretStr, absent from repr/str/JSON and from adapter errors; .env.example has placeholders only. Central log redaction filter still pending P04 |
| SEC-002 | No recommendations/predictions | REQ | TBD (P03 ledger) | §81 | prompts+verifier | agent/prompts.py, verification/policy.py | test_policy | – | all | P37 | NOT_STARTED | – |
| SEC-003 | EDGAR fair-access compliance | REQ | TBD (P03 ledger) | §81 | sec tool, config | ara/config.py (`sec_user_agent`), config/budgets.yaml (`sec: 5 req/s`), tools/sec_edgar.py (P07) | tests/unit/test_config.py::test_sec_user_agent_combines_app_name_and_contact, ::test_sec_user_agent_without_contact_is_a_config_error, ::test_repository_budgets_yaml_is_valid_and_cites_evidence | – | 3,4,8 | P02 (UA + rate budget), P07 (tool) | IN_PROGRESS | P02: SEC's 10 req/s ceiling verified from sec.gov and encoded at 5 req/s; the mandated User-Agent is built from SEC_CONTACT_EMAIL and a missing address is a ConfigError. Evidence docs/API_VIABILITY.md §2 |
| NFR-001..008 | Non-functional | REQ | TBD (P03 ledger) | §10, §82 | various | – | stress | AB-5 | 8 | P50 | NOT_STARTED | – |

Status meanings: DONE = implemented + tests pass; VERIFIED = confirmed by FINAL_AUDIT_REPORT.md (PASS).

## P02 additions (capabilities with no dedicated PRD matrix row)

| REQ | Name | Class | PRD § | Component | Files | Tests | Impl. prompt | Status | Evidence |
|---|---|---|---|---|---|---|---|---|---|
| CFG-001 | Typed configuration and secrets | REQ | §78 | config | ara/config.py, .env.example | tests/unit/test_config.py (48 tests) | P02 | DONE | pydantic-settings; SecretStr keys; YAML policy files validated by Pydantic with `extra="forbid"`; actionable `ConfigError` naming the env var |
| CFG-002 | Policy in version-controlled YAML | REQ | §78, §83 | config | config/models.yaml, config/budgets.yaml, config/ttl.yaml | tests/unit/test_config.py::test_repository_*_yaml_is_valid* | P02 | DONE | Every budget cites a section of docs/API_VIABILITY.md; an unbudgeted provider is a ConfigError so no external call can go unmetered |
| LLM-001 | Provider-agnostic LLM interface | REQ | §80, §93 (ADR-002) | agent/llm | agent/llm/base.py, agent/llm/http_client.py | tests/unit/test_llm_base.py (23 tests) | P02 | DONE | `LLMClient` protocol with `generate` and `generate_model[T]`, token accounting, timeout, injected `RetryPolicy` |
| LLM-002 | Two free-tier adapters behind one interface | REQ | §79, §93 (ADR-002) | agent/llm | agent/llm/gemini.py, agent/llm/groq.py | tests/component/test_llm_adapters.py (28 tests) | P02 | DONE | respx cassettes replay the real 2026-10-01 response shapes, including Gemini 404/503 and Groq's additionalProperties rejection |
| LLM-003 | Model routing by task class | REQ | §83 | agent/llm | agent/llm/router.py, config/models.yaml | tests/unit/test_llm_router.py (15 tests) | P02 | DONE | classify/extract/reason/judge; skips unconfigured providers; falls through on transient, permanent and schema failures; raises the first error with the full attempt trail |
| LLM-004 | Structured-output reliability evidence | REQ | §94 (OQ1) | scripts | scripts/llm_reliability.py, results/llm_reliability_2026-10-01.json | tests/unit/test_llm_reliability.py (28 tests) | P02 | DONE | Live measurement with real recorded outcomes; ADR-002 model ordering follows it |
| API-001 | Verified free-tier facts per dependency | REQ | §79 | docs | docs/API_VIABILITY.md | reviewed, not code-tested | P02 | DONE | Every dependency carries a URL, a retrieval date, an evidence type (DOC or LIVE) and a verdict; four PRD §79 claims corrected or qualified |
| API-002 | Runtime quota verification | REQ | §83, Blueprint §15 R10 | scripts | scripts/verify_quotas.py | tests/unit/test_verify_quotas.py (24 tests) | P02 | DONE | Offline key presence opens no socket; `ARA_LIVE=1` reads real remaining quota from Groq headers, Tavily `/usage` and OpenRouter `/api/v1/key` |
| EMB-001 | Embedder interface, runtime dimension | REQ | §29 (ADR-004) | memory | memory/embeddings.py | tests/unit/test_embeddings.py (25 tests) | P02 | DONE | Dimension from `get_sentence_embedding_dimension()`; a model reporting none is an error rather than a guess; lazy load keeps the offline suite offline |

## P03 additions (Error Audit)

The audit's own deliverables, plus the "Source ref" column the ledger exists to populate. Claim IDs
refer to `docs/ERROR_AUDIT_LEDGER.md`.

| REQ | Name | Class | Source ref | Component | Files | Tests | Impl. prompt | Status | Evidence |
|---|---|---|---|---|---|---|---|---|---|
| AUD-001 | Claims ledger covering every checkable claim | REQ | Parts A-F + appendix | docs | docs/ERROR_AUDIT_LEDGER.md | tests/unit/test_check_ledger.py (35), ::test_ledger_covers_every_part_of_the_source_document | P03 | DONE | 150 rows, 130 requiring verification, 0 unresolved; status tally machine-checked against the rows |
| AUD-002 | Seven confirmed errors, fully evidenced | REQ | A-36, A-39, A-47/48, B-06/07, C-16, E-07, E-17 | docs | ERROR_LOG.md | ::test_every_logged_error_has_all_nine_required_fields, ::test_logged_errors_are_all_resolved | P03 | DONE | Nine ERROR rows → seven distinct errors; each carries all nine PRD §86 fields |
| AUD-003 | A guard per confirmed error | REQ | see AUD-002 | config, code, spec | config/source_tiers.yaml, config/error_audit_corrections.yaml, memory/embeddings.py, PRD.md §62 | tests/unit/test_error_audit_guards.py (42) | P03 | DONE | Guard kinds: config ×5, code ×1, spec ×1; the E5 guard has a self-test proving it is not vacuous |
| AUD-004 | Residual candidates recorded, count not forced | REQ | R1-R10 | docs | ERROR_LOG.md, config/error_audit_corrections.yaml | ::test_residual_candidates_are_recorded_with_confidence, ::test_error_log_reports_residual_uncertainty_honestly | P03 | DONE | Ten candidates with confidence and evidence-quality ratings; TD-017 carries the residual uncertainty |
| AUD-005 | Ledger completeness check | REQ | PRD §86 | scripts | scripts/check_ledger.py | tests/unit/test_check_ledger.py | P03 | DONE | `make ledger` prints unresolved = 0; fails if ledger, log and registry drift apart |
| AUD-006 | Code samples in the source audited by execution | REQ | E-04 (ledger) | scripts | docs/ERROR_AUDIT_LEDGER.md E-04, residual R6 | executed against LangGraph 1.2.12 during the audit | P03 | DONE | The sample's boolean path-map keys are valid; it never calls `.compile()`, so it cannot run as written. Closes the ADR-010 action to revalidate `add_conditional_edges` |
