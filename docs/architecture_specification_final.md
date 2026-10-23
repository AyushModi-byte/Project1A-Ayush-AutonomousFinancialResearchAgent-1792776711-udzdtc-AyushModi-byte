# ARA-1 Architecture Specification (final)

Autonomous Financial Research Agent with Multi-Source Synthesis. This document describes the system **as built**, at the state of the repository after Prompt 54 (2026-10-23). It follows the order of the Day-1 specification template: pattern, cognitive loop, memory, tools, synthesis, error handling, evaluation, observability, data flow, deployment, limits, extensibility and security. It replaces the planning-time description in `ARCHITECTURE_BLUEPRINT.md` wherever the two differ, and it says so where the built system differs from the plan.

Two diagrams accompany it, both generated from the code by `python -m scripts.build_architecture` (never drawn by hand), each in three forms: Mermaid source (`.mmd`), `.svg` and `.png`:

- `docs/architecture_diagram.{mmd,svg,png}`: the layers of the system.
- `docs/architecture_graph.{mmd,svg,png}`: the research graph, every node and edge of `graph/build.py`.

![Layers of the system](architecture_diagram.png)

**How this document is kept true.** `scripts/check_architecture.py` compares it with the repository: every module of every package, every tool in the manifest, every graph node, every configuration file and every decision record must appear in it; both diagrams must exist as SVG and PNG and must match what the generator would produce now; and the document must be at least ten pages (5,000 words at 500 words a page). The appendices at the end (decision index, configuration index, module index) are generated between markers by the same script. `tests/unit/test_architecture_doc.py` runs the check in the test suite, so a new module, tool, node, configuration file or decision that is not described here fails the build.

## 1. Purpose, scope and constraints

ARA-1 answers research questions about companies, sectors and events and returns a report in which every statement is tagged **FACT, CALCULATION, INTERPRETATION or UNCERTAINTY**, is cited to a record the run holds, and has been checked by a verifier. Its stakeholders are portfolio managers, risk officers and client-relationship managers, and the evaluators who score it on the Research Quality Board (accuracy 40%, insight 35%, systems 25%).

What it must do (PRD): plan and execute multi-step research over twelve tools; synthesise several sources and resolve conflicts between them without averaging; keep short-term, long-term and episodic memory; recover from tool failures and say what could not be found; run eight defined challenge scenarios; and measure itself on 22 metrics.

What it must not do: give investment recommendations or price predictions (scenario analysis is labelled INTERPRETATION with stated assumptions); fabricate a citation, a figure or a recovery; use paid services; or log a secret.

The non-negotiable engineering constraints that shape the architecture:

1. **Nothing is invented.** Mocks and fixtures exist only under `tests/`. When a source is unavailable the report says so (Data Limitations) and the metric or section is a disclosed gap, never a plausible number.
2. **Free tiers only.** Every external call goes through a budget governor and a cache. The binding limits are Groq's 8,000 tokens a minute and 200,000 tokens a day, Gemini's daily quota, Tavily's 1,000 credits a month and FMP's 250 requests a day (`docs/API_VIABILITY.md`).
3. **Deterministic first.** A language model may propose (a query reading, a plan, a classification, one verified sentence); rules and validators dispose. The drafter, the verifier's numeric checks, the conflict engine and the metric engines are deterministic.
4. **Reproducible.** Clocks, RNG, HTTP, model clients and stores are injected; tests are offline and seeded; every challenge run records its seed.

## 2. Pattern choice and rationale (ADR-001)

The source allows ReAct, Plan-and-Execute or a hybrid. ARA-1 is a **hybrid: Plan-and-Execute with a bounded ReAct micro-loop per step**.

| Option | Strength | Weakness for this project |
|---|---|---|
| Pure ReAct | Adapts to every tool result | No guarantee of coverage; wasteful calls; hard to meet the tool-efficiency metric (AB-1) and the planning metric (AB-3) |
| Pure Plan-and-Execute | Coverage and tool economy from an up-front plan | Rigid: a failed step or a surprising result (Challenges 5 and 8) cannot change the plan |
| **Hybrid (chosen)** | Coverage and economy from the plan; adaptivity and failure handling from the micro-loop; a replan node removes the rigidity of plain plan-and-execute (source A1.4) | More components than either pure pattern: planner, validator, step executor, replan router, gap checker |

Where each part lives:

- **Plan.** `agent/planner.py` asks the model for a plan; `agent/plan_validator.py` and deterministic adjustments (`agent/plan_adjust.py`, `agent/plan_quality.py`) dispose. The model proposes, the validator decides (ADR-076). A plan over budget is pruned by priority and the loss is declared (ADR-077). When the model's plan fails validation twice the run falls back to a template plan and says so in Data Limitations (TD-218).
- **Execute.** `agent/core.py` (`StepExecutor`) runs one step as a bounded ReAct loop: think, choose a tool, observe, stop. Guards run before memory, the budget and the tools (ADR-079); a repeat of a failed call is blocked and traced as a `guard` span, not a tool call (ADR-080, ADR-081).
- **Replan.** After each step the **gap checker** decides whether to continue, replan, re-check volatile data or go on to synthesis (`graph/gap*.py`, ADR-088). Loops are bounded in `config/graph.yaml`.

The architecture is **graph-shaped, not agent-shaped**: one LangGraph `StateGraph` of stateless nodes over a typed state, with services injected through one `GraphRuntime` object. This is what makes the system testable with scripted models and recorded HTTP, and what keeps the path open to specialist agents (section 15).

## 3. System overview

The system has eight layers (diagram above). A request enters through the `ara` command line or the challenge runner; the **run scheduler** (`agent/run_queue.py`, ADR-137) admits it (five run at once, ten may wait, most urgent first; a full line is refused with a retryable error); the **graph** (`graph/`) drives the run; the **agent services** (`agent/`) plan, execute and draft; the **tool layer** (`tools/`) reaches the world through one pipeline; **memory** (`memory/`) holds working context, verified findings and lessons; **synthesis and verification** (`synthesis/`, `verification/`) turn raw results into checked claims; **evaluation** (`evaluation/`) scores a finished run; and **observability** (`ara/`) records it. `config/` holds every tunable policy as YAML, and `ara/` holds the shared domain models, errors, clocks, tracing, caching, retry and budget primitives that every other package depends on.

The package dependency rule is enforced by `lint-imports` (two contracts, Blueprint section 13): the stack is `scripts > graph > agent > domain packages > ara`, and `agent` depends only on `ara`, `tools`, `memory` and `synthesis`. A violation fails the build; one was caught and fixed in P48 (`synthesis` importing `memory`).

| Package | Role |
|---|---|
| `ara/` | Domain models (Pydantic v2), the error hierarchy and policy, config loading, clocks, ids, tracing, structured logging with redaction, cache, quota store, rate limiter, retry, budget |
| `agent/` | Query analysis, disambiguation, planning, the step executor, fallback chains, circuit breakers, error handling, graceful degradation, fault injection, drafters, the LLM router |
| `graph/` | The LangGraph topology, nodes, routing, gap checking, checkpointing, wiring of every service, run summary |
| `tools/` | The twelve tools, the registry and manifest, the execution pipeline, the fault gate |
| `memory/` | Context manager (short-term), semantic memory (Chroma and SQLite), episodic memory, recall policy, write queue |
| `synthesis/` | Evidence normalisation, conflict detection and resolution, confidence, triangulation, the composer |
| `verification/` | The eleven-stage fact-verification pipeline and the correction loop |
| `evaluation/` | Metric engines, the LLM judge, benchmarks, scoring, badges, dashboard |
| `scripts/` | Command line, run drivers, offline replay, recorders, evaluators, stress and architecture tooling |

## 4. The cognitive loop

![The research graph](architecture_graph.png)

The graph has 19 nodes. Every node is a thin wrapper: it reads the state, calls one function on one injected service, and returns a state delta; nothing in a node builds a client, opens a file or reads the clock (`graph/runtime.py`). Each node is wrapped (`graph/instrument.py`) with a trace span, a delta log and budget bookkeeping.

| Node | Responsibility | Node module / service |
|---|---|---|
| `intake` | Validate and normalise the request; start the budget and the trace | `graph/nodes_front.py` |
| `query_analyzer` | Classify the request into a `QueryProfile` (type, entities, time frame, depth): the model proposes a reading, rules and the SEC company table dispose (ADR-070) | `graph/nodes_front.py` / `agent/query_analyzer.py` |
| `disambiguator` | Decide whether the request is ambiguous; ask only when no reading is a sensible default, else assume and disclose the assumptions (ADR-073, ADR-074) | `graph/nodes_front.py` / `agent/disambiguation.py` |
| `clarify` | The single human pause (a LangGraph interrupt); never reached in non-interactive mode | `graph/nodes_front.py` |
| `memory_recall` | Recall verified findings for the plan, per company, topic and period | `graph/nodes_front.py` / `memory/service.py` |
| `planner` / `plan_validator` | Propose and validate the plan; bounded repair loop | `graph/nodes_front.py` / `agent/planner.py`, `agent/plan_validator.py` |
| `step_selector` | Pick the next runnable step | `graph/nodes_run.py` |
| `executor` | Run one step as a bounded ReAct micro-loop | `graph/nodes_run.py` / `agent/core.py` |
| `evidence_normalizer` | Turn every tool result into tiered, dated, cited `Evidence` | `graph/nodes_run.py` / `synthesis/normalize/` |
| `gap_checker` | Measure section coverage and signals of change; route: next step, replan, re-check, or synthesise | `graph/nodes_gap.py` / `graph/gap.py` |
| `temporal_recheck` | Repeat volatile calls once through the executor and stamp what was done (ADR-091) | `graph/nodes_gap.py` / `graph/gap_temporal.py` |
| `synthesizer` | Detect and resolve conflicts, score confidence, triangulate, compose derived calculations, insights and threads | `graph/nodes_synth.py` / `synthesis/` |
| `drafter` | Write the report document and registers every sentence as a claim | `graph/nodes_report.py` / `agent/drafter.py` |
| `verifier` / `corrector` | Verify claims; repair or remove those that fail; bounded loop | `graph/nodes_verify.py` / `verification/pipeline.py` |
| `reporter` | Render only the verified document, with auto-generated limitation, source and verification sections | `graph/nodes_report.py` / `tools/report_generator.py` |
| `evaluator` | Computes the automated metrics of the run in the run (P57); the judged metrics stay with `scripts/evaluate_run.py` | `graph/nodes_eval.py` |
| `memory_writer` | Store verified findings and write the episode | `graph/nodes_back.py` |

**Edges and loops.** The edge tables are data (`EDGES` and `CONDITIONAL_EDGES` in `graph/build.py`); the builder reads them and a test asserts they equal the compiled graph's edges. Five routers decide the conditional edges: `after_disambiguation`, `after_plan_validation`, `after_step_selection`, `after_gap_check` and `after_verification`. There are exactly three cycles, each bounded by `config/graph.yaml`: planner and validator (repair), gap checker back to the planner or step selector (replanning), and verifier and corrector (correction). Replanning is capped, and a run that reaches its cap synthesises what it has and discloses the gap.

**State.** `ResearchState` is a typed dictionary of Pydantic models with reducers that de-duplicate by id (ADR-017, ADR-082). It carries the request, analysis, assumptions, plan and plan history, step runs and tool calls, errors, evidence, conflicts, resolutions, calculations, claims, verification results, the draft and final report, the degradation record, the circuit state, the budgets and per-node token usage.

**Checkpointing and resume.** Every superstep is saved to SQLite (`graph/checkpoint.py`, ADR-005, ADR-084). A paused or interrupted run resumes with `ara resume`; the codec is an allow-list so a checkpoint cannot deserialise arbitrary types.

**Budgets.** A run has a `TaskBudget` (for the challenge runs: 40 logical calls, 80 attempts, 30 steps, 120,000 tokens, and a deadline from the urgency SLA of 4 h, 1 h or 30 min). Logical calls and physical attempts are counted separately (ADR-007): a retry spends attempts and provider quota but not the research budget. When a budget is spent the run degrades; it does not crash.

## 5. Memory architecture and interaction

Memory has three layers with three different jobs.

**Short-term: the context manager** (`memory/context_manager.py`, ADR-064 to ADR-066). It builds the prompt for each model call from the query, the assumptions, the plan, pinned findings, a progress section and a digest of evidence. The budget is the per-call token budget (12,000 by default, `config/context.yaml`), split 40% primary data, 30% supporting evidence, 20% prompt and tools, 10% generation. When the history passes 60% of the budget it is summarised down to 40%; the most recent two steps stay verbatim; every summary is checked so that no figure is lost, and the only permitted loss is a recorded eviction. Large tool outputs are chunked into the evidence store and the prompt carries a one-line digest. Token counts are a disclosed characters-per-token heuristic, not a tokenizer (ADR-064). Stress test: forty 60,000-character filings through a 12,000-token window reached 0.877 of the input budget with no overflow (`results/stress_test_report.md`).

**Long-term: semantic memory** (`memory/semantic.py` and the `service`, `recall` and `write_policy` modules; ADR-003, ADR-056, ADR-057, ADR-067). Prose findings live in a persistent Chroma collection with the metadata the source requires (ticker, date, source type, confidence, verified, accession, source URL, fiscal label, chunk type and key); financial statements live in SQLite as structured records and are retrieved by metadata, never embedded. Embeddings, the cross-encoder re-ranker and the sentiment model all run locally (ADR-004), so memory costs no quota. Writes follow one policy: exact content hash, then supersede (the same chunk key from a newer filing, or an explicit id), then near-duplicate update, then create; verification is monotone; a failed write is retried once and then queued in a write-ahead JSONL log that is replayed later. Writes are serialised one at a time because the duplicate check and the insert straddle awaits (ADR-137). Recall applies a hard ticker filter, relaxes only non-identity filters, falls back to BM25, and then discloses an empty result; each step costs confidence (`config/fallbacks.yaml`).

**Episodic memory** (`memory/episodic*.py`, ADR-069): one episode per run, stored in SQLite with the query type, plan, outcome and quality. Lessons are rules over the trace, recomputed from stored episodes, and the planner reads them as hints.

**How the layers interact.** `memory_recall` runs before planning: recalled passages become evidence that keeps its original source, date and tier (`synthesis/normalize/extract_memory.py`) and are never written back (the `from_memory` guard). During execution a memory hit can replace an external call when its effective confidence (stored confidence decayed by age) clears the floor; each replaced call is counted by the substitution ledger, which is metric AB-4 (memory hits that answered a plan step over external calls made; ERROR_LOG E1 corrected the source's product to a ratio). After verification, `memory_writer` stores only what survived. For sector questions, the companies memory holds are scoped by SEC SIC code, not by name (ADR-135), and a seed corpus of 1,652 verbatim 10-K extracts for 35 companies gives Challenge 7 something to recall.

## 6. Tool registry and the execution pipeline

**Registry and manifest.** The registry holds 12 tools. `tools/tool_registry.py` holds the registered tools; `tools/manifest.yaml` carries the operational metadata as data (enabled, provider, cache class, timeout, cost, fallbacks, `unlock_after`). A tool's metadata is resolved from class defaults overlaid by the manifest (ADR-023). By default every enabled tool is available so each challenge is satisfiable as specified; `--progression --completed N` enforces the unlock ladder (ADR-012, ERROR_LOG E7; three audited rules exist: `earnings_transcript` after challenge 2, `peer_comparison` after 4, `calculation_engine` after 6).

| # | Tool | Provider / source | Notes |
|---|---|---|---|
| T01 | `sec_filing_search` | SEC EDGAR | Filings parsed with the standard library; sections paged, not truncated (ADR-027..030) |
| T02 | `web_search` | Tavily, DuckDuckGo (GDELT disabled) | An empty search is a typed error (ADR-040) |
| T03 | `earnings_transcript` | FMP (paid, HTTP 402), issuer page, SEC 8-K and 10-Q | Fallback chain; no transcript is committed (ADR-043) |
| T04 | `financial_data_api` | FMP, SEC XBRL, Yahoo, Alpha Vantage | One canonical form; reconciliation is a classified report (ADR-034, ADR-035) |
| T05 | `news_sentiment` | Retrieval through `web_search`; local FinBERT, VADER floor | One model per call (ADR-046) |
| T06 | `vector_db_search` | Local Chroma | Metadata filter, cosine, re-rank 0.5 similarity + 0.25 tier + 0.25 recency |
| T07 | `vector_db_store` | Local Chroma and SQLite | Write policy above |
| T08 | `company_profile` | SEC plus FMP, cross-checked | Disagreements are reported, never settled (ADR-048) |
| T09 | `peer_comparison` | Composes T08, T04, T01 | Peers scored on SEC SIC and market cap (ADR-050) |
| T10 | `report_generator` | Local | Report AST; grounding enforced at render (ADR-061..063) |
| T11 | `fact_checker` | Local models and tools | Two independent origins to verify (ADR-058, ADR-059) |
| T12 | `calculation_engine` | Local | Decimal in a trapped context; 29 documented formulas (ADR-053..055) |

**The pipeline** (`tools/executor.py`, ADR-021). One method runs every call, in the order fixed by cost of refusal: validate arguments, cache lookup, circuit check, budget and quota check, rate-limit acquire, the timeout-wrapped call (with retry), output validation, then a `ToolResult` with provenance and a trace span. The cache comes before the breaker so an open circuit can still answer from cache. A failing tool returns an error result, never a plausible payload; a successful result with no provenance is rejected. Provider quota is billed when an attempt starts, in the same step as the check, so concurrent callers cannot share one allowance (ADR-137). The **fault gate** (`tools/fault_gate.py`) sits inside each attempt so that injected failures are retried, counted by the breaker and walked by the fallback chain exactly like real ones (ADR-136).

**Budgeting and caching.** `config/budgets.yaml` holds the verified free-tier limits per provider; `ara/quota.py` persists the counters in SQLite; the governor refuses a call that would pass a published allowance, and a null limit means "unmeasurable", not unlimited. Cache lifetimes are per class in `config/ttl.yaml` (long for filings, 24 hours for market data, short for news).

**LLM access.** `agent/llm/` is a provider-agnostic wrapper over Groq and Gemini called over plain HTTP (ADR-002, ADR-014). `config/models.yaml` routes four task classes (classify, extract, reason, judge) to an ordered list of models with per-route notes from a measured comparison; the judge route leads with a different family from the generator to limit self-preference. On 2026-10-23 Gemini's 3.5 Flash-Lite reached its free-tier limit and `gemini-3.1-flash-lite` became the first Gemini choice.

## 7. Multi-source synthesis

Synthesis converts tool output into claims in five steps (`synthesis/`).

1. **Normalisation** (ADR-092..096). Each tool result becomes tiered, dated `Evidence` in one canonical quantity form (base units, ratios as fractions, periods by end date and label). A figure in prose is numeric evidence only when its sentence ties it to one metric, the whole company and one period. The normaliser is the single citable source.
2. **Conflict detection** (ADR-097..099). Comparability is checked first (period, convention, definition, scale); what fails it is a finding, not a conflict. Two thresholds with a tolerance that widens to the figures' own rounding decide a real conflict; each carries cause candidates from evidence signals, and a stance needs a verbatim quote.
3. **Resolution** (ADR-100..102). Six ordered steps, positive evidence before an unstated definition, source tier from `config/source_tiers.yaml` (the corrected order of ERROR_LOG E2: major news outlets above social media), and **never averaging**; resolution may select, range or flag, but never produces a new number. Confidence is tier, extraction and corroboration with penalties over independent origins (`config/source_origins.yaml`); triangulation outcomes are derived from the counts, and HIGH needs two agreeing independent origins.
4. **Derived analysis** (ADR-103). Growth, margins and ratios are requested from the calculation engine, only from settled values; no language model does arithmetic.
5. **Insights and threads** (ADR-104, ADR-105). Insights are rule-generated interpretations with listed premises; narrative threads cite every sentence; a model may only propose one sentence, which is verified.

The **drafters** (`agent/draft*.py`, ADR-121 to ADR-123 and the per-challenge ADRs) are deterministic: every sentence quotes or restates a record and is registered as a claim. There are drafters for the standard report, earnings analysis, risk registers, segment comparison, sector themes and contradiction investigation. Sections about the run itself (scope, methodology, failures, data limitations) are written by the renderer from recorded state and are not claims.

## 8. Fact verification

The verifier is deterministic first (ADR-008, ADR-106..110) and has eleven stages (`verification/`, `docs/verification.md`): policy (removes investment recommendations and price predictions, whatever they cite); claim extraction with a sweep for unregistered sentences and figures; classification; source mapping (an id not in the run is an invented citation); numerical comparison (family, sign, scale, 1% tolerance widened to the figure's rounding but never beyond 5%, calculations re-run through the engine); citation checks (the URL or accession was retrieved in this run and the snippet states the claimed figure); temporal; entity; contradiction (direction against the evidence and inside the report); confidence (never above the weakest source); correct-or-remove; and final assembly. A single-source figure is downgraded, not removed; a claim is corrected only when the evidence leaves no choice.

A bounded loop (`verifier` and `corrector`) applies repairs and re-verifies. The reporter renders only the verified document; anything else becomes the disclosed-gap report (ADR-123). The suite includes a seeded-error set at 100% per error class.

## 9. Error handling and resilience

**Taxonomy** (ADR-111..113). `config/error_policy.yaml` is one table of 21 error kinds, each with its class (transient, quota, permanent, quality, reasoning), the attempt outcome it records, whether it may be retried or re-fetched, the recovery action, whether it counts toward the breaker, its confidence penalty and how it is disclosed. A failed tool call is an error record; "recovered" needs a later success and a named method, which is metric AB-2.

**Retry** (ADR-114..116, `ara/retry.py`, `config/retry.yaml`). Exponential backoff 1 s x 2 with 0 to 500 ms of jitter, up to five retries, honouring `Retry-After`, deadline and budget; eligibility comes from the error policy. A retry is another request: it is charged, paced and budgeted like the first.

**Fallback chains** (ADR-117, ADR-118, `agent/fallback_chains.py`, `config/fallbacks.yaml`). When a whole call fails the walker tries same-tool variants (another provider, a lighter document) in the chain order, validates the substitute against the tool's own output model, and returns a result marked `fallback` with the step that served it, a confidence penalty (the larger of the step's and the failure's), and a disclosure. A step is skipped when it would repeat what was tried. Cross-tool and memory links are declared in the chain and answered by the executor's memory gate.

**Circuit breaker** (ADR-119, `agent/circuit_breaker.py`, `config/breaker.yaml`). One breaker per tool, judged per logical call; three consecutive failures of a kind that counts (timeouts and 503s) open it; a single probe closes it; three open circuits degrade the whole run.

**Graceful degradation** (ADR-087, ADR-120, `agent/degradation.py`). The degradation report is built from what the run recorded: ten gap types, banners on incomplete sections, a caveat in the summary, a capped confidence deduction, and a suggested action for the reader. The verifier removes any claim written for a gap section. A seeded all-tools-down run produces an honest partial report with no figure in it.

**Fault injection** (ADR-024..026, ADR-136, `agent/fault_injection.py`, `config/faults.yaml`). Seven fault kinds (timeout, 429, 503, malformed JSON, auth error, empty result, stale data), all failures and none a wrong value; seeded profiles (a 10% baseline, 50% on `financial_data_api` and `sec_filing_search` for Challenge 8, and all-down); every injected fault is a distinct span kind. The failure matrix in `tests/stress/` sends every tool through every kind.

**Admission control** (ADR-137, `agent/run_queue.py`). A bounded priority queue in front of the graph; typed, retryable `QueueFullError` and `QueueTimeoutError`; slots always returned on failure or cancellation.

## 10. Evaluation

`evaluation/` is data plus a runner with injected engines (ADR-124). There are 22 metrics in five groups: factual accuracy FA-1..FA-5, completeness CO-1..CO-4, analytical depth AD-1..AD-4, communication CS-1..CS-4 and agent behaviour AB-1..AB-5 (`evaluation/metric_specs.yaml`). Eighteen are computed from the run's own files by deterministic engines (ADR-125); AD-1, CS-1, CS-3, AB-3 and companion reviews of FA-3, CO-4, AD-4, CS-2 and CS-4 are scored by an LLM judge (ADR-126): the median of three judgments across model families, cached, with an anti-injection wrapper, every score tagged with its judging model; a review never changes an automated value. Gold benchmark summaries are written and validated by a person, and the system never fills them (ADR-127); comparison metrics BM-1..BM-5 use them.

Scoring (`evaluation/scoring.yaml`) maps each metric to a dimension (accuracy, completeness, insight, architecture), applies the 700-point challenge matrix, and combines dimensions into the Research Quality Board score (accuracy 40%, insight and completeness 35%, architecture 25%). Five badges have measurable rules with their basis stated: Zero Hallucination, Memory Master, Resilience (Challenge 8 quality above 80% of Challenge 1), Insight Generator and Full Stack. A metric that cannot be computed is a gap, never a number.

**What is and is not in the graph.** Since P57 the `evaluator` node computes the automated metrics inside the run (`graph/nodes_eval.py`), so `state['metrics']` holds them and the episode stores them. Before P57 it was a placeholder and this paragraph described that deviation from the Blueprint. Evaluation is run on a finished run by `scripts/evaluate_run.py`, which reads the run directory and writes `metrics.json` and `metrics.md`; the dashboard and the evaluation report are built from those files (`scripts/build_dashboard.py`). The judged metrics (a model call per sample) and the benchmark are still computed afterwards by `scripts/evaluate_run.py`, and the episode's quality score is still unset, so the planner's hints treat quality as unknown.

## 11. Observability

**Tracing** (ADR-018, `ara/tracing.py`). Every run writes a JSONL trace, one file per trace id, with parent linkage through context variables. There are 22 span kinds: `query`, `analysis`, `disambiguation`, `plan`, `plan_revision`, `step`, `thought`, `tool_call`, `attempt`, `injected_fault`, `fallback`, `breaker`, `guard`, `node`, `memory_read`, `memory_write`, `evidence`, `conflict`, `resolution`, `verification`, `report` and `metric`. A `tool_call` span carries the pipeline's observable facts (cache hit, breaker state, quota, attempts); an `attempt` span is one physical try; an `injected_fault` span makes an injected failure distinguishable from a real one. Metrics such as AB-2 are counted from these spans.

**Logging** (`ara/logging.py`, ADR-019, ADR-026). Structured JSON lines with trace and span ids, written to the run's own `run.log` (routed per task so overlapping runs stay apart, ADR-137). A central processor redacts by key tokens and by registered secret values, including inside nested objects, models, exceptions and cycles.

**Run artefacts.** Each run writes `report.md`, `trace.jsonl`, `state.json`, `run_summary.md` (the audit record), `run.log`, `traces/` and a checkpoint database. Derived artefacts include the failure log (`evaluation/failure_log.py`), the conflict log, the disambiguation document, the token profile (`scripts/token_usage.py`) and the stress report (`scripts/run_stress.py`).

## 12. Data flow of one run

1. The command line builds `RunOptions` (mode live or offline replay, urgency, format, fault profile, seed, progression) and the scheduler admits the request.
2. `graph/wiring.py` assembles the services: settings, quota store, cache, rate limiter, governor, HTTP client, tool registry, fault gate, executor and chain walker, breaker registry, memory, the model router, the synthesis and verification services, and the tracer.
3. `intake` to `disambiguator`: the request becomes a `QueryProfile` with entities, periods and assumptions. If it is ambiguous and interactive, `clarify` pauses for one answer.
4. `memory_recall` retrieves prior findings; `planner` and `plan_validator` produce a validated plan with a token estimate fitted to the allowance.
5. The step loop: `step_selector` picks a step; `executor` runs the ReAct micro-loop, each tool call going through the pipeline (cache, breaker, quota, limiter, retry, validation) and the chain walker on failure; `evidence_normalizer` converts results to evidence; `gap_checker` routes.
6. `synthesizer` detects and resolves conflicts, scores confidence and composes derived calculations and threads; `drafter` writes the document and registers every claim.
7. `verifier` and `corrector` loop until the claims pass or are removed; `reporter` renders `report.md` with the limitations, sources and verification sections.
8. `memory_writer` stores verified findings and the episode; the run summary, state and trace are written.
9. After the run, `scripts/evaluate_run.py` scores it and the dashboard and report are rebuilt.

## 13. Deployment and operations

ARA-1 is a local, single-process Python 3.11+ application (the venv here runs 3.13) installed with `pip install -e ".[dev]"`; the `ara` command is its entry point (`scripts.cli:main`). There is no server. State lives in files: SQLite for checkpoints, quotas, the cache and episodes; a Chroma persistent directory for vectors; JSONL for traces and the write-ahead queue. Configuration is `.env` (secrets, gitignored, placeholders in `.env.example`) plus the YAML under `config/`.

Two modes. **Live** (`--live`) calls real providers and needs a model key; **offline replay** (`--offline-replay`) answers every HTTP call from recorded cassettes, needs no key and no network, labels its report as replayed on every copy, and shows that the pipeline works rather than what a company earned today. Tests run offline with sockets blocked by `pytest-socket`; live tests carry a marker and are skipped unless `ARA_LIVE=1`.

Quality gate before every commit: `ruff check`, `ruff format --check`, `mypy` (strict, including tests), `lint-imports` (2 contracts), the schema export check (62 JSON Schemas), the Error Audit ledger check, and the full test suite (7,500+ tests, about 25 minutes). File length is capped at 400 lines with a hard stop at 600.

Scaling beyond one machine is possible by design but not built: the checkpointer is an interface (SQLite to Postgres), the vector store is an interface, tools are manifest-driven, and nodes are stateless. The stress runs show that five concurrent runs on one machine stay isolated but gain only about 1.09 times over sequential throughput, with the cause not profiled (TD-230).

## 14. Security

- **Secrets.** `.env` is gitignored; `.env.example` holds placeholders only; keys are `SecretStr` in settings and registered with the redaction filter so they cannot reach a log even inside an exception message (canary tests assert this for nested payloads, models, tuples and cycles). Offline replay overrides every key with a placeholder so it cannot spend a quota even if interception failed.
- **Network.** Tests cannot open a socket. The SEC contact address required by EDGAR's access policy is read from settings.
- **Untrusted text.** The LLM judge wraps inputs against prompt injection; filings and web pages are parsed with the standard library, not executed; a language model's proposal (a query reading, a plan) is validated before use; the checkpoint codec is an allow-list.
- **Content.** The verifier's first stage removes investment recommendations and price predictions. Copyright hygiene is data: issuer pages are allowlisted, and no transcript is committed (ADR-043).
- **Honesty as a security property.** Fabricated data is treated as a defect class: guards exist against invented citations, hardcoded dimensions (ERROR_LOG E5) and silent substitution; every degradation is disclosed.

## 15. Extensibility toward multi-agent (source C5.3)

The full multi-agent system is out of scope; the design leaves a path. Nodes are stateless functions over a typed state with injected services, so a node can be replaced by a call to another agent without changing the graph's contract. The plan's steps already name an objective, candidate tools and success criteria, which map to the specialist agents the source lists: a **financial-statement agent** (T04, T01, T12), a **sentiment agent** (T05, T02), a **competitive-intelligence agent** (T09, T08), a **risk agent** (risk-factor reading and the register drafter) and a **synthesis agent** (the synthesizer and drafter). A supervisor would be a graph node that dispatches steps by tool family and merges the returned evidence through the existing normaliser, which is already the single citable source. The registry and manifest let a specialist be given only its tools; the budget governor and the shared quota store already coordinate concurrent runs (ADR-137); and the scheduler is the admission point a supervisor would use. What does not yet exist: an inter-agent message contract, per-agent budgets, and a trace schema that links a supervisor span to a child run (spans are linked inside one trace only).

## 16. Limits and known gaps

These are open and recorded in `docs/TECHNICAL_DEBT.md`; none is hidden by the architecture.

- The `evaluator` graph node runs only the automated metric engines; the judged metrics, the benchmark and the badges are computed by `scripts/evaluate_run.py` and the final report (ADR-142).
- Progression mode gates the tools an agent can choose; the synthesis stage still calls the calculation engine directly (TD-233).
- Free-tier model quotas bound live work: the judge metrics were unavailable in several challenge runs, and stress tests are offline (TD-230).
- Several challenge acceptance targets are not met and are reported with their numbers (TD-216..229): source diversity, analytical-depth metrics AD-1 and AD-2 on keyword-based drafters, report length on some challenges, and pooled error recovery of 0.56 under 50% injected failure.
- Policy numbers (confidence penalties, queue sizes, tolerances, token estimates) are reviewed defaults, not measurements, and each file says so.
- `tools/executor.py` is 597 lines of a 600-line hard stop and must be split before further change (TD-231).
- The Blueprint's pre-implementation estimates of latency and cost are superseded by measured values in `results/`.

## 17. Deviations from the source, and the Error Audit

The PRD classifies every item as **[REQ]** required by the project, **[REC]** recommended implementation or **[OPT]** optional improvement, and no requirement is changed silently. The deviations below are all choices about recommended implementation, not about required behaviour; each has a decision record.

| Source item | Class | What was built | ADR |
|---|---|---|---|
| Twelve tools, eight challenges, 22 metrics, 700-point matrix, memory kinds | REQ | Built as specified; where the source contradicts itself the audit decided (below) | many |
| GDELT for news | REC / replaceable | Tavily plus DuckDuckGo; GDELT disabled (throttled from the development host) | ADR-015 |
| Consensus and transcripts from one free provider | REC | Consensus from FMP; transcripts from the issuer page and SEC filings because FMP's transcript endpoint is paid | ADR-016, E6 |
| Provider SDKs | REC | Plain HTTP with httpx; Yahoo via its raw endpoint, not a package | ADR-014, ADR-032 |
| One provider envelope | REC | Four published envelopes, because the source's "one spec" claim is false | ADR-022 |
| Cassettes with a recording library | REC | respx-based cassettes under `tests/` only | ADR-024 |
| Token counting by tokenizer | REC | A disclosed characters-per-token heuristic, calibrated by provider counts | ADR-064 |
| Tool unlock by challenge | REQ (conflicting) | Configuration, default all enabled, `--progression` for the ladder | ADR-012 |
| Pattern: ReAct, plan-and-execute or hybrid | REC | Hybrid | ADR-001 |
| Embedding model | REC | `e5-small-v2` run locally, chosen by benchmark | ADR-004 |

**The seven deliberate errors** the source warns about (ERROR_LOG.md, ledger of 127 rows in `docs/ERROR_AUDIT_LEDGER.md`), each with a decisive source or an internal contradiction and a guard that fails the build if the error is reintroduced:

| # | Error in the source | Correct form (as built) | Guard |
|---|---|---|---|
| E1 | Memory-utilisation metric AB-4 multiplies where it must divide | `AB-4 = memory_hits / total_external_api_calls`, target at least 0.3 | spec and test: the product form is rejected |
| E2 | Social media ranked above professional journalism | Tier 4 major news (weight 0.50), tier 5 social media (0.20, never a sole source for a figure) | `config/source_tiers.yaml` and test |
| E3 | SCAP dated 2007 and attributed to Dodd-Frank | SCAP was 2009, not under Dodd-Frank (enacted 21 July 2010; DFAST and CCAR followed) | `config/error_audit_corrections.yaml` and test |
| E4 | Indian annual returns said to use SEC Form 20-F | MCA Form MGT-7 (returns) and AOC-4 (statements); 20-F is for foreign private issuers filing with the SEC | data and test |
| E5 | `text-embedding-3-large` given as 1024 dimensions | 3072; no dimension literal exists in code, the dimension is read from the loaded model | code and test that greps for literals |
| E6 | FMP free tier said to cover earnings-call transcripts | Transcripts are a paid endpoint (HTTP 402); T03 uses SEC 8-K Ex-99.1, 10-Q MD&A and issuer pages | data, docs and test |
| E7 | Challenges require tools unlocked only after them | Availability is configuration; both modes tested | ADR-012 and test |

The audit also recorded ten residual candidates of weaker evidence in `config/error_audit_corrections.yaml`; the count of seven was not forced.

## 18. Decision history

The project keeps 143 architecture decision records in `docs/DECISIONS.md`, one per non-obvious choice, each with context, options, selection, trade-offs, consequences and a date. They fall into phases that mirror the build. ADR-001 to ADR-013 set the foundation (pattern, providers, stores, governor, verification approach, source tiers, packaging). ADR-014 to ADR-026 cover the tool layer's mechanics (HTTP, state, tracing, redaction, the pipeline's order, provider envelopes, cassettes and fault injection). ADR-027 to ADR-055 describe the twelve tools one by one. ADR-056 to ADR-069 cover memory. ADR-070 to ADR-091 cover query analysis, planning, execution and the graph with its gap checker. ADR-092 to ADR-110 cover normalisation, conflict handling, synthesis and verification. ADR-111 to ADR-120 cover error handling, retry, fallback, the breaker and degradation. ADR-121 to ADR-127 cover the report pipeline and the evaluation framework. ADR-128 to ADR-136 record what each of the eight challenge runs forced to change. ADR-137 records the stress and admission work, ADR-138 how this document is kept true, ADR-139 how the trace gallery is chosen , ADR-140 the optimization pass, ADR-141 the final evaluation report, ADR-142 the closing of the audit's gaps and ADR-143 the submission with accepted limitations. Technical debt is tracked separately (`docs/TECHNICAL_DEBT.md`, TD-001 onward) with the prompt that opened it and the one expected to close it.

### 18.1 Decision index

<!-- ADR-INDEX:START -->
- **ADR-001** - Agent pattern: hybrid Plan-and-Execute + bounded ReAct
- **ADR-002** - LLM: provider-agnostic wrapper over Gemini and Groq, routed by task class
- **ADR-003** - Vector DB: Chroma persistent local
- **ADR-004** - Embeddings, re-ranker, sentiment run locally
- **ADR-005** - SQLite for checkpoints, budgets, cache, episodic store
- **ADR-006** - Free-tier budget governor with persisted quotas
- **ADR-007** - Tool-call budgeting: logical calls vs attempts
- **ADR-008** - Deterministic-first verification
- **ADR-009** - Source-tier order and weights are configuration
- **ADR-010** - Dependency versions and LangGraph/LangChain API surface
- **ADR-013** - Packaging and repository layout details (resolves OQ6)
- **ADR-011** - Error Audit corrections applied to design
- **ADR-012** - Tool unlock progression vs challenge tool lists
- **ADR-014** - Providers are called over plain HTTP (httpx), not through provider SDKs
- **ADR-015** - News source: Tavily, not GDELT (PRD §79 deviation)
- **ADR-016** - Consensus estimates come from FMP; transcripts do not (resolves OQ2)
- **ADR-017** - ResearchState is a TypedDict of Pydantic models, with dedupe-by-id reducers
- **ADR-018** - Tracing uses contextvars for parent linkage, with one JSONL file per trace
- **ADR-019** - Redaction matches key *tokens*, not raw substrings
- **ADR-020** - One definition of TokenUsage, in `ara`
- **ADR-021** - The tool pipeline is ordered by cost of refusal, and the cache sits ahead of the breaker
- **ADR-022** - Four provider envelopes are published, because the source's "one spec" claim is false
- **ADR-023** - Operational metadata is resolved from class defaults + manifest, and nothing reads the class
- **ADR-024** - Cassettes are respx-based and live under `tests/`, not vcrpy and not in production
- **ADR-025** - An injected fault is a distinct span kind, and is always a failure
- **ADR-026** - `get_logger` returns a lazy proxy, so module-scope loggers honour later configuration
- **ADR-027** - Filings are parsed with the standard library, by formatting, with the evidence deciding
- **ADR-028** - T01 is a small family of modules, not one file
- **ADR-029** - "year" means the period's year for 10-K/10-Q and the filing year otherwise
- **ADR-030** - Sections are paged by chunk, not truncated
- **ADR-031** - Recording captures at the httpx transport; cassettes are composed
- **ADR-032** - Yahoo Finance via its raw endpoint, not the yfinance package
- **ADR-033** - T04 meters each provider inside its adapter, not at the executor
- **ADR-034** - One canonical form: base units, spend-is-positive, ratios as fractions, periods by end date
- **ADR-035** - Reconciliation is a classified report on audited thresholds
- **ADR-036** - A tool may choose its cache class per call (closes TD-021)
- **ADR-037** - The provider chain is an argument; failures are isolated, not recovered
- **ADR-038** - Publisher tiers are data, matched by domain suffix, and an unlisted domain says it is a default
- **ADR-039** - DuckDuckGo through its HTML endpoint and the stdlib; page text through `html.parser`; fetches metered as `webfetch`
- **ADR-040** - An empty search is a typed error, not an empty success; the shared metering moves to `provider_http.py`
- **ADR-041** - The default chain tries a verbatim web page before the SEC substitute; fallbacks cost configured confidence
- **ADR-042** - Fiscal-calendar logic lives in `ara/fiscal.py`; `synthesis/temporal.py` is the stub interface
- **ADR-043** - Copyright hygiene is data, issuer pages are allowlisted, and no transcript is committed
- **ADR-044** - An LLM may annotate or add guidance only with a verbatim quote it cannot fake; the wire schema is flat
- **ADR-045** - `news_sentiment` retrieves through `web_search` and declares no executor-level provider
- **ADR-046** - One sentiment model per call: FinBERT (lazy) with VADER as the whole-batch floor
- **ADR-047** - What `news_sentiment` removes, it counts and says; what it cannot judge, it flags
- **ADR-048** - `company_profile` cross-checks SEC against FMP, dates every value, and never settles a disagreement
- **ADR-049** - Listing status comes from SEC's filing index; a ticker SEC does not list is not found
- **ADR-050** - `peer_comparison` composes T08, T04 and T01, and scores peers on SEC's SIC; it does not enumerate by SIC
- **ADR-051** - Fiscal misalignment is flagged with its gap in days and never adjusted; derived metrics wait for the calculation engine
- **ADR-052** - Segment comparison is configured, parsed from the 10-K's own table, and carries its comparability on every cell
- **ADR-053** - One deterministic engine: Decimal in a trapped context, results as fractions, failure as `CalcError`
- **ADR-054** - Formula documentation is data, loaded and cross-checked against the registry
- **ADR-055** - `peer_comparison` uses the engine by default through `DecimalCalculator`, on plain numbers
- **ADR-056** - Semantic memory: records in Chroma, statements in SQLite, a protocol between `tools` and `memory`
- **ADR-057** - Write policy and fallback rules of semantic memory
- **ADR-058** - `fact_checker` verdicts: two independent origins to verify, one is never enough
- **ADR-059** - Independence is counted by origin, defined in `config/source_origins.yaml`
- **ADR-060** - The model reads the claim, deterministic validators decide what it said
- **ADR-061** - The report AST extends `ReportSectionNode` with blocks; grounding is enforced at render
- **ADR-062** - Sections about the run are written by the renderer; markers are the evidence ids; gaps are disclosed
- **ADR-063** - Length control drops low-priority blocks only; charts are deterministic; `DocType.REPORT`
- **ADR-064** - Token estimation is a disclosed heuristic, not tiktoken
- **ADR-065** - Summaries are verified, and the only loss is a recorded eviction
- **ADR-066** - The trigger measures history; the digest is a budgeted view
- **ADR-067** - The long-term memory service is a layer over P15, and a substitute is judged by the cache's clock
- **ADR-068** - AB-4 counts calls avoided, over calls made
- **ADR-069** - Episodic lessons are rules over the trace, recomputed from stored episodes
- **ADR-070** - The model proposes a query reading; rules and the SEC table dispose
- **ADR-071** - `QueryProfile` gains four optional fields; a time-sensitive profile must carry an as-of date
- **ADR-072** - Depth scaling only reduces a configured cap, and the format/urgency factors are assumptions
- **ADR-073** - Ask only when no reading is a sensible default
- **ADR-074** - Assumption packs are reviewed data of names and priors, and historical facts need an opened source
- **ADR-075** - Edge-case policies are pure functions of evidence passed in, and only subtract
- **ADR-076** - The model proposes a plan; the validator and deterministic adjustments dispose
- **ADR-077** - A plan over budget is pruned by priority and the loss is declared, not rejected
- **ADR-078** - Planning-time memory marking uses the same confidence rule as the runtime substitution
- **ADR-079** - The executor is a bounded ReAct micro-loop whose guards run before memory, budget and tools
- **ADR-080** - A repeat of a failed call is blocked, and tool arguments travel as a JSON string
- **ADR-081** - Blocked calls are traced as GUARD spans, not tool calls
- **ADR-082** - The graph state is the Blueprint state plus a documented set of control fields
- **ADR-083** - The executor node is the micro-loop; the gap checker is a minimal pure function until P26 (gap checker extended by ADR-088)
- **ADR-084** - Dependencies for the graph and CLI, and an allow-listed checkpoint codec
- **ADR-085** - Offline replay is explicit, labelled, rules-driven, and lives in `scripts/`
- **ADR-086** - A placeholder returns a disclosure and nothing else; verification has three states
- **ADR-087** - Degradation is always disclosed, and progress is never reset
- **ADR-088** - The gap checker is a pure coverage core plus small modules, and it records its route
- **ADR-089** - Change signals are cues read from real tool results, and the response is a rule-built step
- **ADR-090** - Self-reflection: the model proposes, rules dispose, once per run
- **ADR-091** - The temporal re-check repeats volatile calls through the executor, once, and stamps what it did
- **ADR-092** - Normalisation reads the tool's JSON, builds drafts, and gives a record its identity from what it is
- **ADR-093** - Periods are labelled from the calendar and the dates, and comparability is decided by label and compatible convention
- **ADR-094** - A figure in prose is numeric evidence only when the sentence ties it to one metric, the whole company and one period
- **ADR-095** - One canonical quantity form; scale is settled from evidence or refused; currency is never silently converted
- **ADR-096** - Registries are data cross-checked against the tools; the sink is the single citable source; the memory write is incremental and unverified
- **ADR-097** - Comparability is checked before any conflict is declared, and what fails it is a finding, not a conflict
- **ADR-098** - Two thresholds, an audited reference, and a tolerance that widens to the figures' own rounding
- **ADR-099** - Detection lists cause candidates from evidence signals; a stance needs a verbatim quote
- **ADR-100** - Resolution follows the six steps, with positive evidence tried before an unstated definition, and never produces a number
- **ADR-101** - Confidence is tier x extraction x corroboration - penalties over independent origins, and a calculation is its weakest input
- **ADR-102** - Triangulation outcomes are derived from the counts, HIGH needs two agreeing independent origins, and detection, resolution and triangulation share one agreement rule
- **ADR-103** - Calculations are requested through an injected hook, and only from settled values
- **ADR-104** - Insights are rule-generated interpretations with listed premises; threads cite every sentence; a model may only propose one verified sentence
- **ADR-105** - Cross-source instances are counted by kind of source, and the alignment demonstration states its synthetic part
- **ADR-106** - Verification passes are stateless; the loop carries only the accumulated repairs
- **ADR-107** - A finding has a severity; a claim is corrected only when the evidence leaves no choice
- **ADR-108** - A single-source figure is downgraded, not removed; corroboration is searched in the whole store, by origin
- **ADR-109** - Calculations are rerun through the engine from current evidence, only where the record allows
- **ADR-110** - Unregistered sentences are swept and refused; the verifier says `not_run` when nothing was drafted
- **ADR-111** - The classification table lives in `ara`, the dispatcher in `agent`, and the table is data
- **ADR-112** - `ErrorKind` is finer than `ErrorClass`; `ErrorClass` is not extended
- **ADR-113** - A failed tool call is an error record; "recovered" needs a later success and a named method
- **ADR-114** - The retry policy is tenacity plus three decisions of ours; eligibility comes from the error policy, timing from `config/retry.yaml`
- **ADR-115** - A retry is another request: it is charged, paced and budgeted like the first attempt, and the per-call ceiling is six
- **ADR-116** - Per-tool connect and read timeouts travel through a context variable and an HTTP request hook
- **ADR-117** - A fallback chain is executed as same-tool variants; a served fallback costs the larger of two penalties
- **ADR-118** - A step is skipped when it would repeat what was already tried, and a missing entity is tried once elsewhere
- **ADR-119** - The breaker is per tool, judged per logical call, with a single probe and a cascade rule
- **ADR-120** - The degradation protocol is a report built from what the run recorded; the gap rule is enforced by the verifier
- **ADR-121** - The drafter is deterministic: every sentence quotes or restates a record and is registered as a claim
- **ADR-122** - Scope and methodology are run records written from recorded state, not claims
- **ADR-123** - The reporter renders only the verified document; anything else becomes the disclosed-gap report
- **ADR-124** - The evaluation framework is data plus a runner with injected engines; a missing metric is a gap, never a number
- **ADR-125** - The automated metrics read the run's files and decide only from recorded records
- **ADR-126** - The judge is a port in `evaluation`, an adapter in `scripts`; a review never changes an automated value
- **ADR-127** - Gold benchmarks are authored by a person and validated; the system never fills them
- **ADR-128** - Challenge 1 live-run fixes: token budget, planner rules, memory answers reach the report
- **ADR-129** - Challenge 1 rework: a stored profile stands in only if it holds officers; text records keep their scope
- **ADR-130** - Challenge 2 rework: fiscal quarters from SEC's year end, planner v3, an earnings drafter
- **ADR-131** - Challenge 3: a risk register drafter, engine ratios, risk-factor scope
- **ADR-132** - Challenge 4: segment comparison from filed segment notes
- **ADR-133** - Challenge 5: test both halves of a premise; claim ledger and conflict log from records
- **ADR-134** - Challenge 6: the assumed reading supplies the entities; a many-company plan is fitted to the token allowance
- **ADR-135** - Challenge 7: memory is a source of evidence; the sector is decided by SIC code; the seed corpus is verbatim filing extracts
- **ADR-136** - Challenge 8: the injector is a gate inside each attempt, and a stale failure with no data walks the fallback chain
- **ADR-137** - Stress and admission: a bounded priority queue, provider billing at the start of an attempt, one memory writer at a time, per-task logs, a replay farm
- **ADR-138** - The architecture specification is a checked artefact: diagrams and appendices generated from the code, counts and names verified by a script
- **ADR-139** - The trace gallery is chosen by rule from recorded spans; a behaviour no trace shows is reported as missing
- **ADR-140** - Optimization pass: narrow the executor's tool list to the step's candidates, reuse entailment answers within a run, split the executor
- **ADR-141** - The final evaluation report is generated from the metrics files, evaluates the badges across challenges, and reports gaps as gaps
- **ADR-142** - Close the audit's gaps: the evaluator runs in the graph, long test modules share a support module, a fast test subset, blueprint entry points
- **ADR-143** - Submit with the partial challenge results accepted as documented limitations; README leads with measured results and a trace-drawn animation
<!-- ADR-INDEX:END -->

## Appendix A. Configuration files

<!-- CONFIG-INDEX:START -->
| File | Purpose (its own first comment) |
|---|---|
| `breaker.yaml` | Circuit breaker (P35; PRD §53; Blueprint §9; ERR-003). |
| `budgets.yaml` | Free-tier budgets (ADR-006) and logical tool-call caps (ADR-007). |
| `challenges.yaml` | The eight challenge queries (P37 runner; P42-P49 run them). Verbatim from |
| `conflict.yaml` | Conflict detection policy (P28; PRD §35-§37; Blueprint §8; docs/synthesis.md "Detection"). |
| `context.yaml` | Short-term memory / context manager policy (PRD section 23; Blueprint section 7; MEM-001). |
| `degradation.yaml` | Graceful degradation protocol (P36; PRD §54; source A4.3 items 1-4; ERR-004). |
| `disambiguation.yaml` | Ask-or-assume thresholds and edge-case policy numbers (P22; PRD §15, FR-003, FR-009, FR-010). |
| `disambiguation_defaults.yaml` | Default assumption packs for ambiguous requests (P22; PRD §15, FR-003). |
| `drafter.yaml` | Drafter policy (P37; PRD §44-45). Policy defaults, not measurements (TD-195). |
| `entity_dictionary.yaml` | Entity dictionary for evidence normalisation (P27; PRD §32, §55; Blueprint §8 "entity"). |
| `episodic.yaml` | Episodic-memory policy (PRD §25, Blueprint §7; ADR-069). Loaded by memory/episodic_policy.py. |
| `error_audit_corrections.yaml` | Error Audit corrections registry (P03, ADR-011). |
| `error_policy.yaml` | Error detection and recovery policy (P32; PRD §46, Blueprint §9). |
| `executor.yaml` | ReAct executor policy (P24; PRD §17, §55-57). |
| `fact_check.yaml` | Thresholds for fact_checker (T11, P16). Policy defaults, not measurements (TD-088): they encode |
| `fallbacks.yaml` | Fallback chains and the confidence each step costs (PRD §52; ToolResult.confidence_penalty). |
| `faults.yaml` | Failure-injection profiles (PRD §73, Blueprint §11, ERR-006). |
| `gap.yaml` | Gap checker policy (P26; PRD §57, Blueprint §2). |
| `graph.yaml` | Graph routing policy (P25; Blueprint §2, PRD §12-13). |
| `memory.yaml` | Semantic-memory policy (PRD §24, §27-§31; Blueprint §7). Loaded by memory/policy.py. |
| `metrics_registry.yaml` | Canonical metric registry (P27; PRD §32, §36; Blueprint §8 "metric"; SYN-006). |
| `models.yaml` | Model routing by task class (ADR-002, P02 requirements 3 and 6). |
| `normalization.yaml` | Evidence normalisation policy (P27; PRD §32-§36; docs/normalization.md). |
| `offline_replay.yaml` | Which recorded cassettes the offline replay pools (P25; scripts/offline_replay.py). |
| `peer_segments.yaml` | Segment mapping for peer_comparison's segment mode (T09, P13; Challenge 4). |
| `peer_selection.yaml` | Peer selection and comparison policy for peer_comparison (T09, P13). |
| `planning.yaml` | Planner policy (P23; PRD §16, §20, FR-001, AB-3). |
| `query_analysis.yaml` | Query-analysis policy (P21; PRD §14, §15, §7, FR-002, FR-007, FR-010). |
| `recall.yaml` | Long-term memory service policy (PRD §24, Blueprint §7; ADR-067). Loaded by memory/recall_policy.py. |
| `reference_facts.yaml` | Verified reference facts for historical-context disambiguation (P22; PRD §15, Error Audit E3). |
| `report.yaml` | Rendering policy for report_generator (T10, P17). Policy defaults, not measurements (TD-093). |
| `resolution.yaml` | Conflict resolution, confidence and triangulation policy (P29; PRD §38-§39; Blueprint §8 steps 4-6). |
| `retry.yaml` | Retry, exponential backoff and jitter (P33; PRD §47-§50; source A4.3, ERR-001). |
| `rule_reasoner.yaml` | Argument templates for the rules-only step driver (P25; agent/rule_reasoner.py). |
| `scheduler.yaml` | Admission and queueing of research requests (P50; ADR-137; PRD NFR-005, source B4.1). |
| `sectors.yaml` | Sector scope for requests about earlier research (P48; PRD §24; ADR-135). |
| `seed_corpus.yaml` | The post-Challenge-7 seed corpus (P48; PRD §24; ADR-135). |
| `sentiment_lexicon.yaml` | Finance additions to the VADER lexicon (news_sentiment, P11). |
| `source_origins.yaml` | Independence groups for triangulation (PRD §39, Blueprint §8 "Triangulation", T11 fact_checker). |
| `source_tiers.yaml` | Source reliability tiers (SYN-001, ADR-009, PRD §34). |
| `synthesis.yaml` | Sentiment-fact alignment, derived analysis, narrative threads and insights (P30; PRD §40-§41; |
| `transcript_sources.yaml` | Where earnings-call text may come from, and what ARA-1 may do with it (P10; PRD §52, Blueprint R9). |
| `ttl.yaml` | Cache lifetimes in seconds, keyed by cache class (PRD §83, Blueprint §6 "Cache TTL" column). |
| `verification.yaml` | Fact verification pipeline (P31; PRD §43, §45, §55; Blueprint §10). |
<!-- CONFIG-INDEX:END -->

## Appendix B. Modules by package

<!-- MODULE-INDEX:START -->
**`ara/`** (34 modules): `ara/attempts`, `ara/budget`, `ara/cache`, `ara/clock`, `ara/config`, `ara/error_policy`, `ara/errors`, `ara/fallbacks`, `ara/figures`, `ara/fiscal`, `ara/http`, `ara/ids`, `ara/logging`, `ara/memory_api`, `ara/models/base`, `ara/models/enums`, `ara/models/evidence`, `ara/models/memory`, `ara/models/planning`, `ara/models/primitives`, `ara/models/recall`, `ara/models/report`, `ara/models/report_blocks`, `ara/models/runtime`, `ara/models/state`, `ara/models/synthesis`, `ara/origins`, `ara/quota`, `ara/ratelimit`, `ara/resilience`, `ara/retry`, `ara/schema`, `ara/tracing`, `ara/usage`

**`agent/`** (75 modules): `agent/breaker_config`, `agent/circuit_breaker`, `agent/core`, `agent/degradation`, `agent/degradation_config`, `agent/disambig_assumptions`, `agent/disambig_config`, `agent/disambig_doc`, `agent/disambig_models`, `agent/disambiguation`, `agent/draft_book`, `agent/draft_config`, `agent/draft_context`, `agent/draft_earnings`, `agent/draft_facts`, `agent/draft_format`, `agent/draft_inquiry_log`, `agent/draft_investigation`, `agent/draft_record`, `agent/draft_risk`, `agent/draft_segments`, `agent/draft_summary`, `agent/draft_synth`, `agent/draft_themes`, `agent/drafter`, `agent/edge_models`, `agent/edge_policy`, `agent/entity_resolver`, `agent/entity_scan`, `agent/error_handler`, `agent/exec_config`, `agent/exec_io`, `agent/exec_models`, `agent/exec_plan`, `agent/exec_prompt`, `agent/exec_recall`, `agent/exec_refresh`, `agent/exec_state`, `agent/fallback_chains`, `agent/fault_injection`, `agent/guards`, `agent/historical_context`, `agent/intake`, `agent/llm/base`, `agent/llm/gemini`, `agent/llm/groq`, `agent/llm/http_client`, `agent/llm/router`, `agent/narrative_llm`, `agent/parser`, `agent/plan_adjust`, `agent/plan_config`, `agent/plan_context`, `agent/plan_default`, `agent/plan_fit`, `agent/plan_memory`, `agent/plan_models`, `agent/plan_quality`, `agent/plan_validator`, `agent/planner`, `agent/prompts`, `agent/query_analyzer`, `agent/query_config`, `agent/query_entities`, `agent/query_heuristics`, `agent/query_models`, `agent/query_timeframe`, `agent/rule_reasoner`, `agent/run_queue`, `agent/sector_scope`, `agent/span_llm`, `agent/stance_llm`, `agent/synth_calc`, `agent/temporal_sensitivity`, `agent/text_norm`

**`graph/`** (38 modules): `graph/build`, `graph/challenges`, `graph/checkpoint`, `graph/config`, `graph/driver`, `graph/episode`, `graph/gap`, `graph/gap_confidence`, `graph/gap_config`, `graph/gap_prompts`, `graph/gap_reflect`, `graph/gap_signals`, `graph/gap_steps`, `graph/gap_temporal`, `graph/instrument`, `graph/memory_scope`, `graph/nodes`, `graph/nodes_back`, `graph/nodes_eval`, `graph/nodes_front`, `graph/nodes_gap`, `graph/nodes_report`, `graph/nodes_run`, `graph/nodes_synth`, `graph/nodes_verify`, `graph/placeholders`, `graph/progress`, `graph/report_build`, `graph/routing`, `graph/runtime`, `graph/sic`, `graph/state`, `graph/summary`, `graph/wiring`, `graph/wiring_evidence`, `graph/wiring_memory`, `graph/wiring_tools`, `graph/wiring_verify`

**`tools/`** (99 modules): `tools/adapters`, `tools/base`, `tools/calc_dcf`, `tools/calc_formulas`, `tools/calc_models`, `tools/calc_registry`, `tools/calc_stats`, `tools/calc_support`, `tools/calculation_engine`, `tools/company_profile`, `tools/earnings_transcript`, `tools/executor`, `tools/executor_cache`, `tools/executor_result`, `tools/fact_checker`, `tools/fault_gate`, `tools/fc_compare`, `tools/fc_config`, `tools/fc_entail`, `tools/fc_models`, `tools/fc_parse`, `tools/fc_resolve`, `tools/fin_alphavantage`, `tools/fin_assemble`, `tools/fin_fmp`, `tools/fin_metrics`, `tools/fin_models`, `tools/fin_normalize`, `tools/fin_providers`, `tools/fin_reconcile`, `tools/fin_xbrl`, `tools/fin_yahoo`, `tools/financial_api`, `tools/manifest`, `tools/news_sentiment`, `tools/peer_candidates`, `tools/peer_choose`, `tools/peer_comparison`, `tools/peer_config`, `tools/peer_derived`, `tools/peer_fetch`, `tools/peer_fmp`, `tools/peer_matrix`, `tools/peer_models`, `tools/peer_rank`, `tools/peer_report`, `tools/peer_score`, `tools/peer_segment_parse`, `tools/peer_segments`, `tools/profile_assemble`, `tools/profile_conflicts`, `tools/profile_execs`, `tools/profile_fmp`, `tools/profile_market`, `tools/profile_models`, `tools/profile_officers`, `tools/profile_report`, `tools/profile_sec`, `tools/provider_http`, `tools/report_assemble`, `tools/report_auto`, `tools/report_charts`, `tools/report_config`, `tools/report_generator`, `tools/report_models`, `tools/report_render`, `tools/search_ddg`, `tools/search_gdelt`, `tools/search_models`, `tools/search_normalize`, `tools/search_providers`, `tools/search_tiers`, `tools/search_urls`, `tools/sec_client`, `tools/sec_edgar`, `tools/sec_html`, `tools/sec_index`, `tools/sec_models`, `tools/sec_sections`, `tools/sec_select`, `tools/sec_xbrl`, `tools/sentiment_aggregate`, `tools/sentiment_assemble`, `tools/sentiment_models`, `tools/sentiment_scorers`, `tools/sentiment_summary`, `tools/sentiment_text`, `tools/tool_registry`, `tools/transcript_assemble`, `tools/transcript_fmp`, `tools/transcript_guidance`, `tools/transcript_models`, `tools/transcript_parse`, `tools/transcript_rights`, `tools/transcript_sec`, `tools/transcript_web`, `tools/vector_db`, `tools/web_fetch`, `tools/web_search`

**`memory/`** (35 modules): `memory/bm25`, `memory/brief`, `memory/chunking`, `memory/context_compact`, `memory/context_digest`, `memory/context_lifecycle`, `memory/context_manager`, `memory/context_models`, `memory/context_policy`, `memory/context_render`, `memory/context_summary`, `memory/context_tokens`, `memory/embeddings`, `memory/episodic`, `memory/episodic_hints`, `memory/episodic_lessons`, `memory/episodic_models`, `memory/episodic_policy`, `memory/episodic_trace`, `memory/evidence_records`, `memory/migrate`, `memory/policy`, `memory/recall`, `memory/recall_convert`, `memory/recall_counters`, `memory/recall_models`, `memory/recall_policy`, `memory/records`, `memory/rerank`, `memory/semantic`, `memory/service`, `memory/structured_store`, `memory/vector_store`, `memory/write_policy`, `memory/write_queue`

**`synthesis/`** (43 modules): `synthesis/bundle`, `synthesis/composer`, `synthesis/confidence`, `synthesis/conflict_causes`, `synthesis/conflict_compare`, `synthesis/conflict_config`, `synthesis/conflict_groups`, `synthesis/conflict_models`, `synthesis/conflict_resolver`, `synthesis/conflict_stance`, `synthesis/conflict_values`, `synthesis/derived`, `synthesis/engine`, `synthesis/independence`, `synthesis/insight_support`, `synthesis/insights`, `synthesis/narrative`, `synthesis/normalize/common`, `synthesis/normalize/config`, `synthesis/normalize/entity`, `synthesis/normalize/extract`, `synthesis/normalize/extract_fin`, `synthesis/normalize/extract_memory`, `synthesis/normalize/extract_peer`, `synthesis/normalize/extract_profile`, `synthesis/normalize/extract_sec`, `synthesis/normalize/extract_transcript`, `synthesis/normalize/extract_web`, `synthesis/normalize/metric`, `synthesis/normalize/models`, `synthesis/normalize/normalizer`, `synthesis/normalize/sink`, `synthesis/normalize/spans`, `synthesis/normalize/tiers`, `synthesis/normalize/unit`, `synthesis/resolution_config`, `synthesis/resolution_rules`, `synthesis/resolution_text`, `synthesis/sentiment_fact`, `synthesis/settlement`, `synthesis/synth_config`, `synthesis/temporal`, `synthesis/triangulation`

**`verification/`** (24 modules): `verification/assemble`, `verification/assessment`, `verification/citations`, `verification/claims`, `verification/classify`, `verification/compare`, `verification/confidence`, `verification/config`, `verification/context`, `verification/contradiction`, `verification/correct`, `verification/entity`, `verification/figures`, `verification/gaps`, `verification/mapping`, `verification/models`, `verification/numeric`, `verification/pipeline`, `verification/policy`, `verification/ports`, `verification/principles`, `verification/sources`, `verification/support`, `verification/temporal`

**`evaluation/`** (33 modules): `evaluation/attribution`, `evaluation/attribution_models`, `evaluation/badges`, `evaluation/benchmarks/compare`, `evaluation/benchmarks/loader`, `evaluation/benchmarks/models`, `evaluation/benchmarks/pairwise`, `evaluation/benchmarks/results`, `evaluation/calibration`, `evaluation/dashboard`, `evaluation/evaluation_report`, `evaluation/failure_log`, `evaluation/figures`, `evaluation/judge`, `evaluation/judge_engines`, `evaluation/judge_inputs`, `evaluation/judge_models`, `evaluation/metric_config`, `evaluation/metrics`, `evaluation/metrics_ab`, `evaluation/metrics_ad_cs`, `evaluation/metrics_co`, `evaluation/metrics_common`, `evaluation/metrics_fa`, `evaluation/render`, `evaluation/render_extra`, `evaluation/rubric`, `evaluation/run_eval`, `evaluation/run_models`, `evaluation/run_view`, `evaluation/scoring`, `evaluation/scoring_config`, `evaluation/specs`

**`scripts/`** (46 modules): `scripts/audit_checks`, `scripts/audit_repo`, `scripts/audit_rows`, `scripts/benchmark_embedders`, `scripts/build_architecture`, `scripts/build_dashboard`, `scripts/build_final_report`, `scripts/build_trace_gallery`, `scripts/check_architecture`, `scripts/check_gold`, `scripts/check_ledger`, `scripts/cli`, `scripts/compare_runs`, `scripts/eval_conflicts`, `scripts/eval_recall`, `scripts/evaluate_run`, `scripts/export_conflict_log`, `scripts/export_disambiguation`, `scripts/export_failure_log`, `scripts/export_schemas`, `scripts/final_report_data`, `scripts/generate_challenge6_doc`, `scripts/inject_failures`, `scripts/judge_router`, `scripts/llm_reliability`, `scripts/make_demo_gif`, `scripts/memory_migrate`, `scripts/offline_replay`, `scripts/prompt_size`, `scripts/record_fin_cassettes`, `scripts/record_normalization_fixtures`, `scripts/record_peer_cassettes`, `scripts/record_profile_cassettes`, `scripts/record_search_cassettes`, `scripts/record_sec_cassettes`, `scripts/record_transcript_cassettes`, `scripts/replay_challenges`, `scripts/reproduce_metrics`, `scripts/research_run`, `scripts/run_challenge`, `scripts/run_stress`, `scripts/seed_corpus`, `scripts/stress_runs`, `scripts/token_usage`, `scripts/trace_select`, `scripts/verify_quotas`
<!-- MODULE-INDEX:END -->
