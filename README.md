# ARA-1 — Autonomous Financial Research Agent with Multi-Source Synthesis

ZeTheta Project 1A. ARA-1 plans and runs multi-source financial research (SEC filings, financial
data, transcripts, news, web) and turns the results into cited reports. Every statement is tagged
FACT / CALCULATION / INTERPRETATION / UNCERTAINTY.

> **Status:** foundation, configuration, the LLM provider layer, the source-document error audit
> and the domain models with the observability spine (Prompts 01-04). No research functionality
> yet; see `PROJECT_PROGRESS.md`.
>
> **Disclaimer:** research output, not investment advice. ARA-1 never issues recommendations or
> price predictions.

## Key documents
| File | Purpose |
|---|---|
| `PRD.md` | Product requirements and traceability matrix |
| `ARCHITECTURE_BLUEPRINT.md` | Architecture, contracts, repo structure (§13) |
| `CLAUDE.md` | Engineering protocol for every implementation task |
| `PROJECT_PROGRESS.md` | Live progress tracker |
| `ERROR_LOG.md` | The seven confirmed errors in the source document, with evidence and guards |
| `docs/ERROR_AUDIT_LEDGER.md` | Every checkable claim in the source document and how it was resolved |
| `docs/data_models.md` | Generated data dictionary: every model, field, type and constraint |
| `docs/tool_registry.md` | How a tool call happens: the pipeline order and why, the dynamic-manifest mechanism, what is still inert |
| `docs/testing.md` | The test pyramid, recording and replaying cassettes, and the fault-injection harness |
| `docs/tools/sec_filing_search.md` | Tool T01 spec: input, output, provenance, parsing, errors, SEC compliance |
| `docs/tools/financial_data_api.md` | Tool T04 spec: four providers, normalisation rules, reconciliation, errors, metering |
| `docs/tools/web_search.md` | Tool T02 spec: Tavily/DuckDuckGo/GDELT chain, canonical dedupe, publisher tiers, `fetch_page` and robots.txt, errors, metering |
| `docs/tools/earnings_transcript.md` | Tool T03 spec: fiscal-quarter mapping, parser, guidance, the transcript-or-substitute chain, copyright hygiene |
| `docs/tools/news_sentiment.md` | Tool T05 spec: retrieval via web_search, syndication dedupe, FinBERT-or-VADER scoring on one scale, aggregation maths, grounded summaries, low-sample and fallback flags |
| `docs/tools/company_profile.md` | Tool T08 spec: SEC vs FMP precedence, per-field origins, conflict kinds and the Apple CEO example, entity guard, new-IPO and private-company paths, officer parsing limits |
| `docs/tools/peer_comparison.md` | Tool T09 spec: peer selection and its evidence, the ranked matrix, fiscal-alignment flags, the calculation-engine hook, segment mode with comparability caveats |
| `docs/tools/calculation_engine.md` | Tool T12 spec: the 29 documented formulas, evidence-backed inputs, unit/period validation, `CalcError`, DCF scenarios and the sensitivity grid, the T09 hook |
| `docs/memory_semantic.md` | Semantic memory: record schema, embedder benchmark and default, chunking, write policy, recall pipeline and fallbacks |
| `docs/tools/vector_db_search.md` | Tool T06 spec: filters, ranked hits with staleness and decayed confidence, fallback statuses |
| `docs/tools/vector_db_store.md` | Tool T07 spec: write policy outcomes (created / updated / skipped / queued) |
| `docs/tools/fact_checker.md` | Tool T11 spec: verdict vocabulary, deterministic claim validation, the origin-based independence rule, single-source caps, qualitative entailment with verbatim quotes |
| `docs/tools/report_generator.md` | Tool T10 spec: the report AST, what the renderer refuses, stable `[E#]` markers, auto-generated limitation / source / verification sections, length control, charts |
| `docs/report_templates.md` | The eleven report templates, their required sections and page targets |
| `docs/memory_short_term.md` | Short-term memory: the context manager, token budget and split, verified progressive summarisation, evidence digest, session lifecycle |
| `docs/memory_service.md` | Long-term memory service: recall for a plan, memory instead of an external call (freshness from `ttl.yaml`), incremental write and verification upgrade, AB-4 accounting, entity guard |
| `docs/memory_episodic.md` | Episodic memory: episodes and notable events, rule-derived lessons with support, compaction, ranked strategy hints and the planner-facing ordering functions |
| `docs/query_analysis.md` | Query analysis: request intake and depth-scaled budgets, the model-proposes / SEC-table-disposes pipeline, entity resolution, ambiguity scoring, temporal sensitivity, flags and known limits |
| `docs/disambiguation.md` | Ask-or-assume decision, assumption packs, edge-case policies (private company, recent IPO, thin history, rapid change, incomplete data), the verified-facts history hook, and the generated Challenge 6 document |
| `docs/planner.md` | The planner: context, model plan with repair and a disclosed default, validation and PRD §20 lint, memory-aware steps, budget pruning, replan, AB-3 data |
| `docs/executor.md` | The executor: bounded ReAct loop, strict intent parser, memory-first calls, circular-reasoning / premature-termination / budget guards, coverage checklist, GUARD spans |
| `docs/graph.md` | The research graph (diagram, routing and the bound on every cycle, checkpoint and resume, the clarification interrupt), the `ara` command line, offline replay, and what is still a placeholder |
| `docs/retry.md` | Retry: the backoff and jitter schedule, `Retry-After`, what is retried and what is not, deadline and budget awareness, per-tool connect and read timeouts, the LLM adapters |
| `docs/degradation.md` | Graceful degradation: how a gap is classified and explained, completeness flags, banners and the executive-summary caveat, the gap rule the drafter carries and the verifier enforces |
| `docs/circuit_breaker.md` | Circuit breaker: the three states and the single probe, what counts as a failure, the cascade rule, persistence, how an open circuit skips the call |
| `docs/fallback_chains.md` | Fallback chains: what a chain step is, when the chain runs, the penalty rule, the disclosure a served fallback carries, the one re-fetch, exhaustion and AB-2 accounting |
| `docs/error_handling.md` | Error handling: the classification table (kind, class, retries, penalty, disclosure per Blueprint §9 row), detection by type and status, the recovery dispatcher, error records and AB-2 accounting |
| `docs/verification.md` | Fact verification: the eleven stages, what counts as a figure, every finding and its severity, single-source and recomputed figures, the bounded correction loop, the seeded-error acceptance suite |
| `docs/schemas/` | Generated JSON Schema per model |
| `docs/DECISIONS.md` | Architecture Decision Records |
| `docs/REQUIREMENT_TRACEABILITY.md` | Requirement → component → file → test → status |
| `docs/TECHNICAL_DEBT.md` | Debt, placeholders and known limitations |
| `docs/API_VIABILITY.md` | Verified free-tier facts per dependency, with evidence links and dates |

## Setup
Requires Python ≥ 3.11 (developed on 3.13) and GNU Make.

```bash
# Linux / macOS
python3 -m venv .venv
. .venv/bin/activate
make install          # = pip install -e ".[dev]"
make check            # lint + type + import contracts + offline tests
```

```powershell
# Windows (PowerShell). Make: `winget install ezwinports.make`
py -3.13 -m venv .venv
.venv\Scripts\Activate.ps1
make install
make check
```

### API keys

```bash
cp .env.example .env     # then fill in the values
```

`.env` is gitignored and must never be committed. `.env.example` holds placeholders only. Every
limit quoted below was verified on 2026-10-01 and is sourced in `docs/API_VIABILITY.md`.

| Variable | Needed for | Free tier | Get one at |
|---|---|---|---|
| `GOOGLE_API_KEY` | Gemini, one of the two LLM providers | per-project limits, not published per model | <https://aistudio.google.com/apikey> |
| `GROQ_API_KEY` | Groq, the other LLM provider | 30 req/min, 1,000 req/day, 8,000 tokens/min per model | <https://console.groq.com/keys> |
| `SEC_CONTACT_EMAIL` | SEC EDGAR (mandatory) | free, no key; 10 req/s per IP | your own address |
| `FMP_API_KEY` | financial statements, profile, consensus estimates | 250 req/day, US data, personal use | <https://site.financialmodelingprep.com/developer/docs> |
| `TAVILY_API_KEY` | web search and news (T02; falls back to keyless DuckDuckGo without it) | 1,000 credits/month | <https://app.tavily.com/> |
| `ALPHAVANTAGE_API_KEY` | optional last-resort market data | 25 req/day | <https://www.alphavantage.co/support/#api-key> |
| `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `NEWSAPI_KEY` | optional; accepted by config, no adapter yet | see `docs/API_VIABILITY.md` | – |

At least one LLM key is required for live runs. Everything offline — the whole test suite included
— runs with no keys at all.

**Two things to know before using the free tiers.** Google states that free-tier Gemini content is
"used to improve our products", so confidential input does not belong there
(`docs/API_VIABILITY.md` §3). FMP's free plan is licensed for personal use and excludes
earnings-call transcripts, which ARA-1 replaces with SEC 8-K earnings releases and discloses as a
substitution (§5).

### Checking quota before a live run

```bash
ARA_LIVE=1 python scripts/verify_quotas.py        # table; --json for machine output
python scripts/verify_quotas.py                   # offline: key presence only, opens no socket
```

Tavily and Groq report real remaining quota; Gemini and FMP expose none, so the budget governor
counts those locally.

## Running a research request

```bash
# On recorded data: no network, no API key (needs this source checkout)
ara research "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments." --offline-replay

# On real providers (needs GOOGLE_API_KEY or GROQ_API_KEY; spends free-tier quota)
ara research "..." --live --urgency urgent --format executive_brief
ara resume <session_id> --output-dir results/runs/<session_id> --live
```

Exactly one of `--live` / `--offline-replay` is required: nothing defaults to the network. A run writes
`report.md` (the verified, cited report), `trace.jsonl`, `state.json`, `run_summary.md` (the audit record of the
run), `run.log`, `traces/<trace_id>.jsonl` and `checkpoints.sqlite` to `--output-dir` (default
`results/runs/<session_id>`); charts go under `assets/`. Every statement in `report.md` is tagged FACT,
CALCULATION, INTERPRETATION or UNCERTAINTY, cited to a record the run holds and checked by the verifier;
what could not be found is disclosed in the report (`docs/report_pipeline.md`). The evaluator is still a
placeholder that says so (`docs/graph.md`).

The challenge runner takes a challenge number (the eight queries are in `config/challenges.yaml`) or a free query,
a seed and an injection profile:

```bash
python scripts/run_challenge.py --challenge 1 --offline-replay            # -> results/runs/challenge_1_offline_replay/
python scripts/run_challenge.py --query "Describe Tesla." --offline-replay --format risk_alert --seed 7
python scripts/run_challenge.py --challenge 8 --live --seed 7             # needs keys; injects the Challenge 8 faults
```

An offline replay answers from recordings made on earlier dates and its report says so on every copy: it shows
that the pipeline works, not what a company earned today.

Two switches for the later challenges and the stress work (P50):

```bash
ara research "Describe Microsoft." --offline-replay --progression --completed 2   # tools unlock by challenges done
python -m scripts.run_stress            # real offline stress runs -> results/stress_test_report.md
python -m scripts.token_usage           # tokens and time per node and challenge -> results/token_usage_analysis.md
pytest -m stress                        # failure matrix, concurrency, queueing, context limits, progression
```

`--progression` applies the tool unlock rules in `tools/manifest.yaml` (three, from the Error Audit): by default
every enabled tool is available. Requests that arrive together are admitted by `agent/run_queue.py`
(`config/scheduler.yaml`: five run at once, ten may wait, a full line is refused with a retryable error).

## Make targets
| Target | What it runs |
|---|---|
| `make install` | `pip install -e ".[dev]"` |
| `make lint` | `ruff check` + `ruff format --check` |
| `make type` | `mypy --strict` (configured in `pyproject.toml`) |
| `make imports` | `lint-imports` (Blueprint §13 module boundaries) |
| `make test` | offline `pytest` with coverage; network blocked by `pytest-socket` |
| `make check` | all of the above (the gate every prompt must pass) |
| `make live` | `ARA_LIVE=1 pytest -m live`: real API calls, uses free-tier quota |
| `make ledger` | `scripts/check_ledger.py`: Error Audit completeness report |
| `make schemas` | `scripts/export_schemas.py`: regenerate the JSON Schemas and the data dictionary |

Two further scripts are live-only and never run in the gate:

| Script | What it does |
|---|---|
| `scripts/verify_quotas.py` | Key presence offline; remaining free-tier quota with `ARA_LIVE=1` |
| `scripts/llm_reliability.py` | Measures structured-output reliability per candidate model; the recorded run under `results/` is the evidence behind `config/models.yaml` |
| `scripts/check_ledger.py` | Offline; also `make ledger`. Checks the Error Audit artefacts agree and that no claim is unresolved |
| `scripts/export_schemas.py` | Offline; also `make schemas`. Regenerates `docs/schemas/` and `docs/data_models.md`; `--check` verifies they are current |

## Configuration

Secrets live in `.env`; operational policy lives in version-controlled YAML, so a limit or a model
choice can change without touching code:

| File | Contents |
|---|---|
| `config/models.yaml` | Ordered model candidates per task class (`classify`, `extract`, `reason`, `judge`) |
| `config/budgets.yaml` | Verified free-tier quotas per provider, logical tool-call caps per report type, and the urgency SLAs |
| `config/ttl.yaml` | Cache lifetimes per cache class |
| `config/source_tiers.yaml` | Source reliability tiers and conflict-resolution policy (corrected ordering, audited in P03) |
| `config/transcript_sources.yaml` | Per-source rights (what may be stored, quote limits) and the reviewed issuer-page allowlist for transcripts |
| `config/fallbacks.yaml` | Fallback chains and the confidence each step costs (policy defaults) |
| `config/error_audit_corrections.yaml` | The Error Audit's findings as data: wrong value, correct value, evidence, guard |
| `tools/manifest.yaml` | Per-tool operational settings: `enabled`, `unlock_after`, fallback chain, provider, cache class, timeout, quota cost |
| `config/faults.yaml` | Failure-injection profiles (`off`, `baseline`, `challenge_8`, plus single-kind profiles) |
| `config/graph.yaml` | Bounds on every cycle in the graph, the recursion ceiling, and output file names |
| `config/rule_reasoner.yaml` | Argument templates for the rules-only step driver used when no model is available |
| `config/offline_replay.yaml` | Failure-path cassettes the offline replay never serves |

A `null` quota in `budgets.yaml` means "the provider does not publish this number", never
"unlimited". A `null` lifetime in `ttl.yaml` means "never cache this", which is how local
deterministic operations opt out.

`tools/manifest.yaml` is what makes capabilities configurable rather than compiled in: a tool's
Python class declares defaults, the manifest overrides any of them, and nothing in the execution
pipeline reads a tool class attribute. Editing the file and calling `ToolRegistry.reload_manifest()`
changes availability, unlock rules, fallback order, timeouts, cache lifetimes and quota costs with
no Python touched (`docs/tool_registry.md` §3).

## Repository layout
See `ARCHITECTURE_BLUEPRINT.md` §13. Top-level packages: `ara` (shared core), `agent`, `graph`,
`tools`, `memory`, `synthesis`, `verification`, `evaluation`, `scripts`; data directories
`config/`, `results/`, `docs/`; tests under `tests/` (unit, component, integration, e2e, stress,
faults, fixtures).

## AI tools used and purpose
Required by source §E5.3. Kept up to date for the whole project.

| Tool | Purpose |
|---|---|
| Claude Code (Anthropic) | Implementation help: scaffolding, code and tests written to the author's architecture (PRD/Blueprint), doc upkeep. All output is reviewed and validated against the project requirements. |
