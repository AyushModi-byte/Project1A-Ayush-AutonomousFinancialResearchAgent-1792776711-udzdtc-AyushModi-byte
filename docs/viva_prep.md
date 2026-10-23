# Viva preparation

Drafted from the code, configuration, tests and run artefacts, with the file or decision behind each answer. **DRAFT — the author must read it against the code and make it their own:** the source (E5.3) expects you to understand every line, and an answer you cannot reproduce from the code is worth nothing in the room. Numbers are quoted from the files named; if a file has changed since, the file wins.

## 1. The system in one minute

ARA-1 takes a financial research question, decides what it means, plans the research, gathers evidence with twelve tools, reconciles conflicting sources, drafts a report in which every statement is tagged FACT, CALCULATION, INTERPRETATION or UNCERTAINTY, checks every claim before it ships, and scores itself on 22 metrics. It never recommends a trade or predicts a price, and it says what it could not find instead of filling the gap. It runs on free tiers only (Gemini, Groq, Tavily, FMP, SEC EDGAR), so most design choices are about quota.

The graph (`graph/build.py`, 19 nodes): intake → query_analyzer → disambiguator → (clarify) → memory_recall → planner ↔ plan_validator → step_selector → executor → evidence_normalizer → gap_checker → (loop, replan, temporal_recheck) → synthesizer → drafter → verifier ↔ corrector → reporter → evaluator → memory_writer.

## 2. Module by module

| Module | What | Why | How | Trade-off | How it fails |
|---|---|---|---|---|---|
| `ara/` | Shared core: models, errors, config, logging with redaction, tracing, budget, cache, quota, rate limit, retry, error policy | One definition of every cross-cutting rule so tools, agent and evaluator cannot disagree | Pydantic v2 models at each boundary; `ara.errors` hierarchy; contextvar-based trace parents; SQLite cache and quota counters | Strictness costs boilerplate | A broken cache is a miss, never an error (`tools/executor_cache.py`) |
| `tools/` | The 12 tools and the pipeline every call passes through (`tools/executor.py`) | Real integrations behind one contract; the order of checks is the design | validate args → cache → breaker → budget → rate limit → timeout-wrapped call → validate output → result with provenance → span | Pipeline overhead on every call | A tool error becomes an error *result*, so one dead source cannot abort the plan |
| `agent/` | Query analysis, disambiguation, planner and validator, the ReAct executor (`core.py`), guards, fallback chains, circuit breaker, degradation, fault injection, run queue | Autonomy with bounded cost: plan first, then act step by step with a small loop | At most 3 iterations per step (`config/executor.yaml`); duplicate calls refused by `CallGuard`; plans repaired at most twice, else the template plan | The model-written plan often fails validation and the template plan runs (TD-218) | Budget exhausted → the step stops and the gap is disclosed |
| `graph/` | LangGraph wiring, routing, checkpoint, interrupt, evaluator node | Checkpointed, resumable, one place for the control flow | SQLite checkpointer; `clarify` is the only interrupt; routers in `graph/routing.py` | A graph is harder to read than a loop | A crashed run resumes from its checkpoint (tested) |
| `memory/` | Short-term context, semantic vector memory (Chroma, `e5-small-v2`), episodic SQLite memory | Reuse earlier research and learn which plans worked | Chunking by document structure; re-rank 0.5 similarity + 0.25 source tier + 0.25 recency; a near-duplicate updates a record | Local embedder: no quota, slower start | Unopenable memory is reported, never raised |
| `synthesis/` | Normalization, conflict detection and resolution, triangulation, sentiment–fact alignment, narrative threads, confidence | Sources disagree; the report must say how it chose | Group by entity, metric and period; comparability checks before a conflict is called; tier rule last; an unresolved conflict is shown with both sides | Themes in Challenge 7 are keyword matches (TD-227) | A qualitative conflict has no value to choose and stays "unresolved" |
| `verification/` | The eleven-stage fact check (`docs/verification.md`) | Zero untraceable claims is the project's first goal | Deterministic checks first; a model is asked last and must quote the passage verbatim | Slower; the model call is the only non-deterministic step | A claim that fails is repaired from the evidence or removed; correction is bounded at two rounds |
| `evaluation/` | 22 metrics, judge, scoring, badges, benchmark, dashboard | Measure quality without gaming it | Metrics as data (`metric_specs.yaml`); auto engines plus a median-of-three judge; the mapping to the 700-point matrix is in `scoring.yaml` | The mapping from metrics to dimensions is ours (TD-201) | A metric that cannot be computed is `None` with a reason, never a zero |
| `scripts/` | CLI, challenge runner, replay, stress, audit and report generators | Everything reproducible from one command | Reports are generated from the files they describe and checked by tests | More code to maintain | A stale generated document fails its `--check` |

## 3. Thirty likely questions

**Design**

1. *Why a hybrid of plan-and-execute and ReAct?* Planning first bounds cost and lets the validator reject a bad plan before any quota is spent; the small ReAct loop inside a step lets the model adapt to what a tool returned. ADR-001; `agent/planner.py`, `agent/core.py`.
2. *Why LangGraph?* Checkpointing, a single interrupt for the clarifying question, conditional edges for replanning. The checkpoint round-trip and crash-resume are tested (`tests/unit/test_graph_paths.py`).
3. *Why twelve tools and why are some locked?* The manifest (`tools/manifest.yaml`) carries unlock rules: earnings_transcript after 2 challenges, peer_comparison after 4, calculation_engine after 6. Editing the manifest alone unlocks a tool (`tests/stress/test_progression.py`).
4. *Why does the system say "unavailable" instead of estimating?* CLAUDE.md §0: no fabricated data. The degradation protocol (`agent/degradation.py`) names the section, why it failed, what was tried and what it costs, and writes no claim for it.
5. *Why free tiers only, and how did that shape the code?* Groq's 8,000 tokens a minute is the binding limit; Gemini's quota is not readable by API. So: a quota governor billed when an attempt starts (P50), a cache with per-class lifetimes, model routing ordered by a measured reliability run (`results/llm_reliability_2026-10-01.json`).

**Tools and resilience**

6. *What happens on one tool call?* The ordered pipeline in `tools/executor.py`. The cache comes before the breaker and the budget because a hit spends nothing; the limiter comes last because it waits.
7. *How does retry work?* Delay before retry *n* is `min(1 s × 2^(n−1), 30 s)` plus uniform 0–500 ms, up to 5 retries, honouring Retry-After when larger (`config/retry.yaml`). Web search gets 2 (each Tavily attempt costs a credit). The Challenge 8 trace shows delays 1,437, 2,493, 4,135, 8,138 and 16,009 ms.
8. *How does the circuit breaker decide?* Three consecutive failures, or more than half of a full window of ten; open for 30 s, then one probe (`config/breaker.yaml`). Only outage-like errors count; the breaker is told once per logical call, after retries (`docs/circuit_breaker.md`).
9. *What is a fallback chain, and how many are there?* Ordered substitutes per tool (`config/fallbacks.yaml`), each with a confidence penalty. Every source-reading tool has at least two built steps; memory counts as a step for seven tools, and five blueprint steps are declared but not built (TD-034, TD-044, TD-056, TD-061, TD-185).
10. *How did you test failure handling?* A fault gate inside the executor's attempt (ADR-136) so retry, breaker and fallbacks all see injected faults; a 12-tool × 7-fault-kind matrix (`tests/stress/test_failure_matrix.py`, 254 tests); Challenge 8 live with a 50% profile on two tools.
11. *Did Challenge 8 prove a 50% failure rate?* No, and the report says so: the injector measures 50.2% and 49.1% over 2,000 draws; the live runs saw 66.7% on nine attempts per tool, an interval of 35–88%. AB-2 was 0.80 on the primary seed and 0.56 pooled over three seeds, below the 0.9 target.

**Memory and synthesis**

12. *What are the three memory layers?* Short-term context management, semantic vector memory, episodic memory of past runs (`memory/`). The planner receives episodic hints; the executor consults semantic memory before each call.
13. *How is memory utilisation measured, and what was wrong with the source?* AB-4 = memory hits ÷ external calls. The source also said "multiplied", which contradicts itself (E1, `ERROR_LOG.md`).
14. *How do you resolve conflicting sources?* Group, check comparability (period, unit, currency, restatement), then apply the tier rule; unresolved conflicts are shown with both values (`docs/synthesis.md`). Tiers: 1 filings … 5 lowest, with confidence ceilings 1.0, 0.95, 0.85, 0.7, 0.5 (`config/source_tiers.yaml`). The source had tiers 4 and 5 inverted (E2).
15. *Why are the Challenge 7 themes weak?* They are configured keyword matches over verbatim passages, not model reasoning (TD-227); AD-1/2/3 stay near zero there.

**Verification**

16. *How do you guarantee zero hallucination?* You do not; you measure it. FA-5 counts claims in the final report with no evidence id, calculation id or provenance. The verifier removes invented citations, wrong figures and unsupported claims before the report is written; FA-5 was 0 in all eight challenges.
17. *Why is the model asked last?* Only for a qualitative claim with no figures whose deterministic checks passed; it must quote the passage and the quote must appear verbatim, otherwise its answer is discarded. It can remove a claim by contradiction but can never lift a failing one (ADR-008, `verification/support.py`).
18. *What does the correction loop do?* A fixable claim is repaired from the evidence and re-checked from scratch, at most twice (`config/graph.yaml`: `max_corrections: 2`).
19. *How do you keep investment advice out?* Stage 0 of the verifier removes recommendations and predictions whatever they cite; scenario text is labelled INTERPRETATION with assumptions.

**Evaluation**

20. *How are the 22 metrics scored?* Each feeds one dimension of the 700-point matrix; the Research Quality Board weights are 40 (accuracy), 35 (insight and completeness) and 25 (architecture). The source gives no mapping from metrics to dimensions, so ours is in `evaluation/scoring.yaml` and documented (TD-201).
21. *How reliable is the judge?* Median of three samples, cached, identity hidden, from a different model family than the generator by default. It is not deterministic: re-scoring Challenge 3 moved AB-3 from 3 to 4 with the run unchanged (`docs/optimization_log.md`).
22. *How do you know the reported numbers are real?* `docs/evaluation_report_final.md` is generated from the metrics files and a test compares every cell with its file; `scripts/reproduce_metrics.py` recomputes every automated metric from the committed artefacts and gets the same values for all eight challenges.
23. *Which badges did you earn?* Zero Hallucination only. Memory Master needs AD-2 ≥ 5 (it is 0); Resilience and Insight Generator are not evaluable on provisional scores; Full Stack is not awarded because four tools are used by the pipeline and leave no executor span (TD-236).

**Honesty and limits**

24. *What are the seven errors in the source?* E1 memory metric multiplies where it must divide; E2 reliability tiers 4 and 5 inverted; E3 SCAP dated 2007 and attributed to Dodd-Frank; E4 Indian returns said to use Form 20-F; E5 text-embedding-3-large given as 1024 dimensions; E6 FMP free tier said to include transcripts; E7 challenges require tools unlocked only after them. Each has evidence and a guard test (`ERROR_LOG.md`, `tests/unit/test_error_audit_guards.py`).
25. *Where does the system fall short?* Latency (under 5 minutes in 1 of 8 live runs), insight metrics AD-1/AD-2 unmet everywhere, Challenge 8 AB-2 and length, thin Challenge 6 analysis, consensus never parsed in Challenge 2. All are in `FINAL_AUDIT_REPORT.md` and `docs/TECHNICAL_DEBT.md`.
26. *What did the optimization pass change?* The executor's system prompt now lists only the step's candidate tools (estimated −68% of that prompt over the nine saved runs; −63% executor tokens per turn in one live re-run, with the caveat that the plans differed), entailment answers are reused within a run, and `tools/executor.py` was split. No metric definition or verifier rule changed (`docs/optimization_log.md`, ADR-140).
27. *Why does the verifier take so long?* Qualitative claims call a model, and free-tier rate limits dominate: 1,185 s in Challenge 3 and 1,539 s in seeded Challenge 7. Those calls are not in the token accounting (TD-235).
28. *What runs offline?* Everything except the model and the live providers: cassettes of recorded responses replay the Microsoft profile (`ara research … --offline-replay`), labelled as a replay. Other companies replay with most sources missing, and the report says so.
29. *How are secrets kept out?* `.env` is ignored; keys are `SecretStr`, registered with a central redaction filter that also masks key-named fields; canary tests cover nested payloads; the trace gallery and curated traces are scanned for key patterns; no key value appears in any commit.
30. *What would you do with more time?* Run Challenge 8 long enough to measure the failure rate and AB-2 properly, parse sourced consensus for Challenge 2, replace keyword themes with model-based synthesis for Challenge 7, give the verifier's model calls token accounting, and split the remaining files over 400 lines.

## 4. Five things to be able to show on the screen

1. `graph/build.py` — the edge tables; `docs/architecture_graph.svg` is generated from them.
2. `tools/executor.py` — the pipeline order and why.
3. `verification/support.py` — the model boxed in by the deterministic checks.
4. `docs/trace_gallery.md` — a real Thought → Action → Observation timeline with span IDs.
5. `FINAL_AUDIT_REPORT.md` — what is and is not met, in the author's own words once reviewed.
