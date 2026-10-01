# ARA-1 Implementation Prompts — Part 1 (P01–P20)

**How to use:** paste ONE prompt at a time into Claude Code (repo root contains `CLAUDE.md`, `PRD.md`, `ARCHITECTURE_BLUEPRINT.md`). Claude Code must follow CLAUDE.md §1 workflow: inspect repo → read PRD/PROGRESS/DECISIONS → plan → implement → `make check` → validate → document → update PROJECT_PROGRESS.md + REQUIREMENT_TRACEABILITY.md → stop.
**Shorthand in prompts:** `GATE` = `make check` (ruff + mypy --strict on touched packages + pytest -q offline + import-linter). `PROGRESS` = update PROJECT_PROGRESS.md/TRACEABILITY/DECISIONS/TECHNICAL_DEBT per CLAUDE.md §3. `STD-READ` = CLAUDE.md, PRD.md (relevant §), ARCHITECTURE_BLUEPRINT.md (relevant §), PROJECT_PROGRESS.md, docs/DECISIONS.md, docs/TECHNICAL_DEBT.md.

---
============================================================
IMPLEMENTATION PROMPT 01
TITLE: Repository Foundation and Engineering Standards
============================================================
OBJECTIVE
Create the repo skeleton exactly per Blueprint §13, tooling, and the living docs. Establish baseline. Implement ONLY this task.

READ FIRST: STD-READ (Blueprint §13, §14), the empty/initial repo state (`git status`, ls).

REQUIREMENTS
1. Initialize git (if absent), `.gitignore` (venv, .env, .chroma, *.sqlite, results/traces/*.jsonl large files policy, __pycache__).
2. Create the package tree (empty `__init__.py`s with module docstrings) for ara/, agent/, graph/, tools/, memory/, synthesis/, verification/, evaluation/, config/, scripts/, tests/ (unit, component, integration, e2e, stress, faults, fixtures), docs/, results/.
3. `pyproject.toml` (Python ≥3.11; project metadata; ruff, mypy strict config; pytest config with markers `live`, `slow`, `stress`; `pytest-socket` default disable-network), thin `setup.py` shim, `requirements.txt` (pin ranges only after checking current stable versions of langchain, langgraph, pydantic, httpx, tenacity, chromadb, sentence-transformers, structlog, pytest tooling; record chosen versions + rationale in ADR-010), `Makefile` with targets: `install`, `check`, `test`, `lint`, `type`, `live`.
4. Add `import-linter` contracts enforcing Blueprint §13 module boundaries.
5. Copy/place CLAUDE.md, PRD.md, ARCHITECTURE_BLUEPRINT.md, and initialize (from the provided templates) PROJECT_PROGRESS.md, docs/DECISIONS.md, docs/REQUIREMENT_TRACEABILITY.md (import every row of the PRD traceability matrix, add status column), docs/TECHNICAL_DEBT.md, ERROR_LOG.md (scaffold only — no error content yet).
6. `README.md` stub with setup, and a section "AI tools used and purpose" (required by source E5.3) listing Claude Code (implementation assistance) — to be maintained.
7. `.zetheta-project.json` filled with placeholders `[Your ...]` exactly per source D4 field names (user fills identity later).
8. Baseline: run `make check`; record the result.

FILES TO CREATE: everything above. FILES TO MODIFY: none.

IMPLEMENTATION DETAILS: No business logic. A single smoke test `tests/unit/test_smoke.py` importing all top-level packages. Ensure `make check` is green from a clean venv (document exact commands).

INTERFACES / SCHEMAS: none yet. ERROR HANDLING: n/a.

TESTS REQUIRED: smoke import test; test that network is blocked by default (socket guard).
VALIDATION COMMANDS: `python -m venv .venv && . .venv/bin/activate && pip install -e .[dev] && make check`; `lint-imports`.
ACCEPTANCE CRITERIA: clean-venv install works; GATE green; tree matches Blueprint §13; traceability doc contains all PRD rows; ADR-001..010 present in DECISIONS.md (copy from template + ADR-010).
DOCUMENTATION UPDATES: README stub; DECISIONS.md.
PROGRESS: initialize file, mark P01 COMPLETED only if all above hold; set Next Recommended Task = P02.
STOP CONDITION: after P01 validated. Do not start P02.

---
============================================================
IMPLEMENTATION PROMPT 02
TITLE: Configuration, Environment, Free-Tier Verification and LLM Provider Layer
============================================================
OBJECTIVE
Typed configuration + provider-agnostic LLM/embedding wrappers + verified free-tier facts.

READ FIRST: STD-READ (PRD §29, §78–80, §83; Blueprint §4).

REQUIREMENTS
1. `ara/config.py` (pydantic-settings): env keys for LLM providers (GOOGLE_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, MISTRAL_API_KEY — all optional individually, at least one required for live), FMP_API_KEY, TAVILY_API_KEY, ALPHAVANTAGE_API_KEY?, NEWSAPI_KEY?, SEC_CONTACT_EMAIL (required for EDGAR), paths, log level, ARA_LIVE flag. `.env.example` placeholders only. Config loads YAML from `config/` (models.yaml, budgets.yaml, ttl.yaml).
2. **Verify current free-tier facts via web search/official docs** for: candidate free LLM APIs (Gemini API, Groq, OpenRouter free models, Mistral), FMP free plan (daily limit; are transcripts/consensus/statements/profile endpoints included?), Tavily free credits, NewsAPI dev terms, GDELT endpoints, EDGAR fair-access + User-Agent rules, Alpha Vantage limits. Write `docs/API_VIABILITY.md` (date, URL evidence, limits, verdict REQUIRED/RECOMMENDED/OPTIONAL/REPLACEABLE, fallback). Do not rely on the source document's numbers.
3. `agent/llm/` : `LLMClient` interface (async `generate`, structured-output `generate_model[T]`, token accounting, timeout), adapters for at least two free providers chosen from step 2, model routing by task class (`classify`, `extract`, `reason`, `judge`), retry via the ERR-001 policy hook (full implementation arrives P33 — for now inject a policy protocol with a simple placeholder marked in TECHNICAL_DEBT).
4. `memory/embeddings.py`: `Embedder` interface + local sentence-transformers adapter; dimension read from model; no hardcoded dimension.
5. `scripts/verify_quotas.py`: live check (only with ARA_LIVE=1) that keys exist and reports remaining quota where APIs expose it.
6. Choose default model per task class using a small offline-recorded structured-output reliability test set; record ADR-002 result and OQ1 resolution (or document how to complete when keys are present).

FILES: ara/config.py, agent/llm/{base,gemini?,groq?,openrouter?,router}.py, memory/embeddings.py, config/*.yaml, .env.example, docs/API_VIABILITY.md, scripts/verify_quotas.py.
ERROR HANDLING: missing keys → typed `ConfigError` with actionable message; provider errors → typed `LLMError` (transient vs permanent flag).
TESTS: config loading (env overrides, missing required), secret never in `repr`, LLM adapter contract tests with respx cassettes, structured-output validation failure path, embedder dim discovery, router selection.
VALIDATION: GATE; `ARA_LIVE=1 python scripts/verify_quotas.py` if keys present (skip gracefully otherwise).
ACCEPTANCE: two LLM adapters behind one interface; API_VIABILITY.md has evidence links and dates for every dependency; no secrets in repo.
DOCS: README setup/keys section; DECISIONS ADR-002/004 updated. PROGRESS: standard.
STOP after validation.

---
============================================================
IMPLEMENTATION PROMPT 03
TITLE: Error Audit Scaffold and Claims Ledger (the 7 deliberate errors)
============================================================
OBJECTIVE
Independently verify the source document's seven deliberate errors and prevent them from propagating. Do not rely on memory alone.

READ FIRST: STD-READ (PRD §86), the original project PDF (place at `docs/source/project_document.pdf`; extract text with the pdf skill/tools).

REQUIREMENTS
1. Build `docs/ERROR_AUDIT_LEDGER.md`: a ledger of EVERY numeric value, formula, API/endpoint/rate-limit/dimension/pricing claim, date/historical claim, regulatory-form claim, financial-definition, ranking/ordering claim, code-sample logic, internal-consistency relationship (totals, sums, weights) found in Parts A–E and the appendix. Columns: Claim ID, page/section, verbatim claim (≤25 words), category, verification needed (Y/N), method, status.
2. Verify each `Y` claim against authoritative external sources (official docs, SEC/regulator pages, Federal Reserve, provider pricing/docs pages) using web search/fetch; record URL + retrieval date. Also run arithmetic/consistency checks (sums, percentages, weights) and logic checks on code/JSON samples.
3. Populate `ERROR_LOG.md` for each confirmed error: Error ID (E1…E7), Location, Original claim, Verification method, Why incorrect, Correct version, Evidence (URL + date), Implementation impact, Resolution status. Confirm exactly seven; if you find more candidates than seven or fewer, document the residual candidates with confidence and evidence quality — do NOT force a count.
4. For each confirmed error, add a guard: a config/spec correction, a unit test asserting the correct behaviour, or an ADR (place each guard where the wrong claim would otherwise have entered: a config file, a spec, a formula registry, a test fixture, or documentation).
5. Add `tests/unit/test_error_audit_guards.py` asserting each guard.

FILES: docs/ERROR_AUDIT_LEDGER.md, ERROR_LOG.md, tests/unit/test_error_audit_guards.py, docs/source/.
ERROR HANDLING: if a source cannot be reached, mark claim `UNVERIFIED` and log in TECHNICAL_DEBT; never assume.
TESTS: guards; ledger completeness check (script counts rows without status).
VALIDATION: GATE; script `scripts/check_ledger.py` prints unresolved count = 0 or explains.
ACCEPTANCE: ERROR_LOG.md has seven fully-evidenced entries (or honest residual list); each has a guard; PRD/Blueprint updated with corrections where they conflict (log as ADR-011).
DOCS: Error Audit Status in PROJECT_PROGRESS. STOP after validation. (Later prompts P16, P38 and P56 re-check that no corrected item regressed.)

---
============================================================
IMPLEMENTATION PROMPT 04
TITLE: Core Domain Models, Structured Logging and Tracing
============================================================
OBJECTIVE
Implement all shared Pydantic models (Blueprint §3, §5) and the observability spine.

READ FIRST: STD-READ (PRD §32, §58–60, Blueprint §3, §5, §12).

REQUIREMENTS
1. `ara/models/`: Provenance, ToolResult, Evidence, MemoryRecord, Episode, Claim, VerifResult, Conflict, Resolution, Insight, Thread, CalcRecord, DegradationNote, ErrorRecord, MetricResult, Request, QueryProfile, AmbiguityReport, Assumption, ResearchPlan/Step, Budgets, plus `ResearchState` (TypedDict/Pydantic with reducers for append fields, dedupe by ID).
2. `ara/errors.py`: exception hierarchy + `ErrorClass` enum mapping to PRD §46 taxonomy (transient/permanent/quota/quality/reasoning).
3. `ara/logging.py` (structlog JSON, redaction processor for keys `*key*|*token*|*secret*|authorization` and any value equal to a loaded secret) and `ara/tracing.py` (span context manager, parent links, JSONL exporter per trace_id, Blueprint §12 schema; async-safe via contextvars).
4. `ara/usage.py` token/latency accounting; `ara/clock.py` injectable clock; `ara/ids.py`.
5. JSON-schema export of every model into `docs/schemas/` via script.

TESTS: model validation (invalid periods/units rejected), reducers, redaction with canary secret in nested payloads, trace parent/child integrity under `asyncio.gather`, JSONL round-trip, schema export snapshot.
VALIDATION: GATE + `python scripts/export_schemas.py`.
ACCEPTANCE: Every field from Blueprint §3 exists; canary secret never appears in any log/trace output; trace file validates against schema.
DOCS: `docs/data_models.md` generated summary. PROGRESS standard. STOP after validation.

---
============================================================
IMPLEMENTATION PROMPT 05
TITLE: Tool Abstraction, Registry, Execution Layer, Cache and Budget Governor
============================================================
OBJECTIVE
Build `tools/tool_registry.py` and the execution pipeline (no real tools yet).

READ FIRST: STD-READ (PRD §18–21, §51, §83; Blueprint §6 common contract).

REQUIREMENTS
1. `BaseTool` abstract class: name, description, Pydantic input/output models, `run`, fallback declaration hook, unlock metadata.
2. `ToolRegistry`: register/unregister/enable from `tools/manifest.yaml` (enabled, unlock_after, fallbacks) without code changes; JSON-Schema validation of inputs before execution; adapters emitting OpenAI-function format (name/description/parameters — per source A2.4 after verifying it), Anthropic `input_schema` format, and LangChain `StructuredTool`; dispatch with pipeline: validate → cache lookup → circuit check (hook) → budget check → rate-limit acquire → timeout wrapper → execute → output validation → ToolResult with Provenance → trace span.
3. `ara/cache.py` SQLite-backed TTL cache (key = tool+canonical args hash; TTL from `config/ttl.yaml`; stale-if-error option flagged).
4. `ara/budget.py` budget governor: per-provider quotas (daily/monthly) persisted in SQLite, per-task logical-call budget and attempt budget (ADR-007), deadline from urgency SLA; `BudgetExceeded` typed error; token bucket rate limiter per provider (`ara/http.py` httpx factory with default UA and timeouts).
5. Circuit-breaker and retry are *hooks* (protocols) here; concrete implementations land P32–P35. Track in TECHNICAL_DEBT with prompt refs.

TESTS: schema validation rejects/accepts; adapters produce valid formats (validated against JSON Schema meta-schema); dynamic unlock via manifest edit; cache TTL with fake clock; quota persistence across process restarts; rate limiter timing with fake clock; timeout wrapper; duplicate-call fingerprint recorded; concurrency safety.
VALIDATION: GATE.
ACCEPTANCE: A dummy tool test-double (tests/ only) flows through the full pipeline and emits a trace; enabling a tool via manifest requires no code change.
DOCS: `docs/tool_registry.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 06
TITLE: Recorded-Fixture (Cassette) Test Infrastructure and Fault-Injection Harness
============================================================
OBJECTIVE
Deterministic offline testing for real integrations, and a failure-injection wrapper used in tests and Challenge 8.

READ FIRST: STD-READ (PRD §68–73, Blueprint §11).

REQUIREMENTS
1. Cassette tooling (vcrpy or respx-based) with `ARA_RECORD=1` to record REAL responses (scrubbing secrets/headers), default replay-only. Fixtures dir layout `tests/fixtures/<tool>/`. Recorded data are real captures (mocks allowed only in tests).
2. `agent/fault_injection.py` (production-visible because Challenge 8 requires simulated failures): `FaultInjector` wrapping the registry's executor: seeded RNG, per-tool failure probability, fault kinds (timeout, 429, 503, malformed JSON, auth error, empty result, stale data), event log to trace as `injected_fault`. Never enabled unless explicitly configured; loudly logged.
3. `tests/faults/` helpers and pytest fixtures (`fake_clock`, `seeded_rng`, `injected_registry`).

TESTS: replay determinism; scrubber removes canary secret; injector hits requested rate within tolerance over N seeded trials; fault kinds map to correct `ErrorClass`.
VALIDATION: GATE.
ACCEPTANCE: injecting at 50% with fixed seed produces identical fault sequence across runs; injected faults are distinguishable from real failures in traces.
DOCS: `docs/testing.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 07
TITLE: Tool T01 — sec_filing_search (SEC EDGAR)
============================================================
OBJECTIVE
Real EDGAR integration with sectioned filing parsing and XBRL numerics.

READ FIRST: STD-READ (PRD §19, §28, §51, SEC-003; Blueprint §6 T01; docs/API_VIABILITY.md).

REQUIREMENTS
1. `tools/sec_edgar.py`: ticker→CIK via SEC company tickers file (cache 7d); submissions JSON for filing lists; retrieve primary document by accession; input schema per source A2.2/A2.4 (`ticker`, `filing_type` enum 10-K/10-Q/8-K/DEF 14A, `year?`) plus optional `section`, `accession`.
2. Compliance: mandatory descriptive User-Agent built from SEC_CONTACT_EMAIL; rate cap ≤ configured (default 5 req/s; never above published limit — verify in P02 doc).
3. Section parser: Items (1, 1A Risk Factors, 7 MD&A, 8 Financial Statements, segment note) with individual risk-factor splitting; robust to HTML variance; returns sectioned text + char spans for citation snippets.
4. XBRL helper: `companyfacts`/`companyconcept` extraction of standardized numeric facts including multiple `filed` dates per period (restatement signal) — exposed for T04 fallback (P08) and synthesis.
5. Fallback chain per Blueprint (efts full-text → XBRL numerics → web_search restricted to sec.gov → memory) declared in manifest; concrete chain execution arrives P34.
6. Provenance: accession, filing date, URL, retrieved_at, as_of (period of report).

ERROR HANDLING: unknown ticker (typed `EntityNotFound` — also used for private/newly listed handling), no filing for year, 403 from missing UA, 429/5xx transient, oversized documents (stream + section-limited return).
TESTS: cassette-recorded real responses for AAPL/MSFT/TSLA/NVDA/PLTR (recorded once); section parser golden tests (risk factor count sanity, Item boundaries); XBRL multi-`filed` extraction; UA header presence; rate limiter; entity-not-found; live test (`@live`).
VALIDATION: GATE; `ARA_LIVE=1 pytest -m live tests/component/test_sec_live.py`.
ACCEPTANCE: retrieves 10-K risk factors for TSLA as separate chunks with accession provenance; no request without UA; schema matches source table; GATE green.
DOCS: `docs/tools/sec_filing_search.md` (spec per Blueprint fields). PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 08
TITLE: Tool T04 — financial_data_api (FMP + XBRL + yfinance fallbacks)
============================================================
OBJECTIVE
Structured statements/ratios with unit-safe normalization and real fallback chain members.

READ FIRST: STD-READ (PRD §19, §36, §52; Blueprint §6 T04; docs/API_VIABILITY.md).

REQUIREMENTS
1. `tools/financial_api.py` primary provider adapter (FMP per P02 findings; if free endpoints differ, adapt and log ADR), schema `ticker, statement_type (income|balance|cashflow|ratios), period (annual|quarterly), years`.
2. Normalizer → canonical metric names, unit/scale/currency, fiscal period labels (`FY2024Q3` + fiscal convention field), GAAP/non-GAAP flag; output includes provenance per datapoint.
3. Fallback adapters: SEC XBRL (from T01 helper), yfinance (marked unofficial/low tier), Alpha Vantage (optional). Each returns the same normalized model with tier metadata.
4. Cross-provider reconciliation helper returning discrepancy % per metric/period for later synthesis.
5. Tests must include unit/scale ambiguity cases (thousands vs millions vs billions) using real recorded payload variants.

ERROR HANDLING: schema drift → malformed-response error + salvage; missing periods → partial result flagged; quota exhausted → BudgetExceeded → chain skip.
TESTS: cassettes for MSFT/AAPL/NVDA; normalization golden tests; reconciliation math; fallback adapter parity tests on same ticker/period (differences reported, not asserted equal); live tests.
VALIDATION: GATE (+ live if keys). ACCEPTANCE: MSFT annual income statements 5y in canonical form with provenance from ≥2 providers; discrepancy report works.
DOCS: `docs/tools/financial_data_api.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 09
TITLE: Tool T02 — web_search (Tavily + fallbacks)
============================================================
OBJECTIVE
Web search with dedupe, date filters, publisher tiering and page-fetch helper.

READ FIRST: STD-READ (PRD §19, §34; Blueprint §6 T02).

REQUIREMENTS
1. Tavily adapter (schema `query, num_results=10, date_range?`); fallback adapters per P02 verified list (Brave/SerpAPI if keys, DuckDuckGo library, GDELT doc API).
2. Result normalization: canonical URL dedupe, publisher→tier mapping in `config/source_tiers.yaml` (major outlets vs social/forums), published_at parsing, snippet trimming.
3. `fetch_page` helper (httpx + bs4, robots.txt respected, size/time caps, text extraction) for evidence snippets — used only for pages surfaced by search.
4. Query-quota discipline: budgeter integration; cache 24h.

ERROR HANDLING: empty results → broaden once (synonym expansion) then report empty; 401/429 → chain; bot-blocked pages → skip with note.
TESTS: cassettes; dedupe/canonicalization; tier mapping table; robots.txt refusal; date filter; live test.
VALIDATION: GATE. ACCEPTANCE: result objects always carry retrieved_at, URL, tier; robots disallow respected.
DOCS: `docs/tools/web_search.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 10
TITLE: Tool T03 — earnings_transcript
============================================================
OBJECTIVE
Transcript retrieval with speaker/Q&A structure and honest fallbacks.

READ FIRST: STD-READ (PRD §19, §28; Blueprint §6 T03; docs/API_VIABILITY.md).

REQUIREMENTS
1. Primary provider per P02 verification (FMP if free tier includes it). Schema `ticker, quarter (Q1–Q4), year`.
2. Parser: speaker labels, prepared remarks vs Q&A, Q&A pair chunking (each analyst question + management answer as one chunk); guidance-statement extractor (pure rules + LLM-assisted with span citations).
3. Fiscal-quarter mapping: company fiscal calendars (Apple, Microsoft, NVIDIA fiscal years differ from calendar) via `synthesis/temporal.py` stub interface (full in P27); never assume calendar quarters.
4. Fallbacks: (a) SEC 8-K Exhibit 99 earnings release + 10-Q MD&A — returns doc flagged `not_a_transcript`, lower tier; (b) permitted public transcript page fetch respecting robots/ToS; (c) memory. Disclose which was used.
5. Copyright hygiene: store only what is permitted; quote limits in reports (short excerpts with citation).

TESTS: cassettes (real transcripts recorded only if permitted — else use structurally-identical public text fixtures documented as such); parser golden tests; fiscal quarter mapping tests; fallback labelling.
VALIDATION: GATE. ACCEPTANCE: Q&A pairs chunked correctly; fallback 8-K path returns provenance & disclosure flag; no fabricated transcript ever.
DOCS: `docs/tools/earnings_transcript.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 11
TITLE: Tool T05 — news_sentiment
============================================================
OBJECTIVE
Article retrieval + local sentiment models + aggregation.

READ FIRST: STD-READ (PRD §19, §40; Blueprint §6 T05).

REQUIREMENTS
1. Article sources via web_search/GDELT (free); schema `query, num_articles, lookback_days`.
2. Sentiment: local FinBERT (if resources allow; lazy load) with VADER fallback; per-article {label, score, model}; dedupe syndicated copies; aggregate mean, dispersion, source-mix, trend over lookback.
3. Article summaries: extractive first-para + LLM 2-sentence summary with span-grounding.
4. Output feeds `synthesis/sentiment_fact.py` later.

ERROR HANDLING: few articles → low-sample flag; non-English filtered; model load failure → VADER + disclosure.
TESTS: golden sentiment cases (finance-specific phrases), aggregation math, dedupe, model fallback, cassettes.
VALIDATION: GATE. ACCEPTANCE: deterministic scores on fixtures; low-sample flag works. DOCS: `docs/tools/news_sentiment.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 12
TITLE: Tool T08 — company_profile
============================================================
OBJECTIVE
Profile with cross-verified fields and executive list.

READ FIRST: STD-READ (PRD §19; Blueprint §6 T08).

REQUIREMENTS
1. Sources: FMP profile (if free), SEC submissions (name, SIC, exchange, fiscal year end), 10-K Item 1 business description, DEF 14A/8-K for officers; schema `ticker`.
2. Output: name, ticker, CIK, exchange, sector/industry (with SIC), description, market cap (with as_of and share-count source), fiscal year end, executives (name, title, source, as_of), HQ.
3. Conflict flags where sources disagree (e.g., executives) — return both with provenance.
4. Entity guard: ticker→company validated against SEC table; new-IPO detection (first filing date), private-company `EntityNotFound` path.

TESTS: cassettes MSFT/AAPL/NVDA; conflict flag; new-IPO detection using real recent IPO fixture; private company path.
VALIDATION: GATE. ACCEPTANCE: profile fields all carry provenance/as_of; conflicts surfaced. DOCS: `docs/tools/company_profile.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 13
TITLE: Tool T09 — peer_comparison
============================================================
OBJECTIVE
Peer identification + comparative metric matrix with rankings.

READ FIRST: STD-READ (PRD §19; Blueprint §6 T09). Depends: P08, P12, (P14 preferred).

REQUIREMENTS
1. Peer selection: SIC code + market-cap proximity + LLM-suggested peers validated against SEC list; selection rationale recorded; user-supplied peers override.
2. Metric matrix via T04 (period-aligned; fiscal misalignment adjustments or flags); rankings with tie handling; missing-metric cells explicit `None` with reason.
3. Segment-level comparison mode for Challenge 4 (AWS/Azure/GCP-style): accepts segment mapping config with disclosed comparability caveats.
4. Uses calculation engine when available (P14) for derived metrics; until then declares dependency and skips gracefully (log debt).

TESTS: peer selection on fixtures; ranking math; alignment; segment mode with caveat rendering.
VALIDATION: GATE. ACCEPTANCE: matrix has provenance per cell; misaligned fiscal periods flagged. DOCS: `docs/tools/peer_comparison.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 14
TITLE: Tool T12 — calculation_engine
============================================================
OBJECTIVE
Deterministic finance math with verified formulas and full audit trail.

READ FIRST: STD-READ (PRD §42; Blueprint §6 T12; ERROR_LOG.md — formula definitions must match verified ones).

REQUIREMENTS
1. Implement with `decimal.Decimal` where precision matters: growth (YoY/QoQ/CAGR), margins (gross/operating/net/EBITDA), ROE, ROA, ROIC, FCF (OCF−CapEx), leverage (debt/equity, net debt/EBITDA), interest coverage, P/E (TTM/forward), EV/EBITDA, efficiency ratio, basis-point deltas, DCF (explicit WACC/growth/terminal assumptions, sensitivity grid), simple stats (mean/median/stdev/percentile/rank).
2. Schema `calculation_type, inputs{}` → `CalcRecord{result, unit, formula_text, inputs_with_evidence_ids, steps[], warnings[], version}`.
3. Validation: unit consistency, period alignment, zero/negative guards, explicit `CalcError` (never NaN/inf silently).
4. Formula registry with definitions text + citations (standard references) in `tools/formulas.yaml`; each formula has a property-based test (hypothesis) and known-value tests.

TESTS: known-value tests; hypothesis invariants (growth of constant series=0, margins bounded by inputs); DCF sensitivity monotonicity; error paths; Decimal vs float parity.
VALIDATION: GATE. ACCEPTANCE: every formula documented & tested; steps traceable; no LLM arithmetic anywhere. DOCS: `docs/tools/calculation_engine.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 15
TITLE: Vector Database Layer, Chunkers, and Tools T06/T07 (vector_db_search / vector_db_store)
============================================================
OBJECTIVE
Persistent semantic memory storage and retrieval with structure-aware chunking.

READ FIRST: STD-READ (PRD §24, §27–31; Blueprint §6 T06/T07, §7).

REQUIREMENTS
1. `memory/vector_store.py`: `VectorStore` interface + Chroma persistent adapter; collection metadata stores embedder name + dimension (mismatch → hard error with migration instruction); schema = source A3.3 fields + PRD §24 extras.
2. `memory/chunking.py`: chunkers per source (SEC sectioned by Item and risk factor; transcript Q&A pairs; news paragraph with headline + first paragraph prefix; statements stored as structured JSON records retrieved by metadata, not embedded).
3. Write policy: dedupe by content_hash and cosine>0.95 near-dup → update; supersede handling; TTL fields; `verified` flag semantics.
4. Retrieval: metadata filter → vector search → rerank (local cross-encoder, optional lazily loaded) using 0.5 sim + 0.25 tier + 0.25 recency-decay (config); staleness annotation; `filter` dict per source schema.
5. Tools T06 `vector_db_search(query, top_k, filter?)` and T07 `vector_db_store(content, metadata)` implemented via BaseTool with schemas from source A2.2; fallbacks per Blueprint (relaxed filters; BM25 over metadata store; write-ahead JSONL queue).
6. Embedder benchmark script comparing candidate local models on a small real financial retrieval set (built from recorded SEC/news text); choose default; ADR-004 update.

TESTS: chunker golden tests per doc type; dedupe/supersede; dim-mismatch error; retrieval ranking with fixed corpus; filter correctness; TTL/staleness; store/search tools through registry; tmp-dir Chroma isolation.
VALIDATION: GATE. ACCEPTANCE: store→search round trip via tools returns records with all 9 source fields; near-duplicate updates rather than duplicates.
DOCS: `docs/memory_semantic.md`, tools docs. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 16
TITLE: Tool T11 — fact_checker (tool shell over verification primitives)
============================================================
OBJECTIVE
Tool-callable claim verification using independent sources (full pipeline arrives P31).

READ FIRST: STD-READ (PRD §43; Blueprint §6 T11, §10; ERROR_LOG.md).

REQUIREMENTS
1. Schema `claim: str, sources: list[str]?` → `{verdict, evidence[], confidence, discrepancy_pct, independent_source_count, notes}`.
2. Parse claim → structured numeric assertion (entity, metric, period, value/unit) using LLM structured output + deterministic validators; resolve evidence via evidence store, T04/T01 numeric facts, T02 for qualitative claims.
3. Deterministic comparison first (normalize units/periods; tolerance config; flag >5% cross-source disagreement per source A4.3 — after audit confirms), LLM entailment only for qualitative claims.
4. Independence accounting via `config/source_origins.yaml` (aggregator mirrors not independent).
5. Single-source → `verdict=unverifiable_single_source` with capped confidence; never "verified" on one non-primary source.

TESTS: numeric match/mismatch; unit-scale mismatch caught; period mismatch caught; independence logic; single-source cap; qualitative entailment with recorded cases.
VALIDATION: GATE. ACCEPTANCE: seeded wrong claim (e.g., wrong-period revenue) is rejected; correct claim verified with ≥2 independent origins. DOCS: `docs/tools/fact_checker.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 17
TITLE: Tool T10 — report_generator and Report AST
============================================================
OBJECTIVE
Template-driven report rendering from verified structured sections, with tagged statements and citations.

READ FIRST: STD-READ (PRD §44–45; Blueprint §5; source A2.2 schema `template, sections, sources`).

REQUIREMENTS
1. `ReportDoc` AST: sections → blocks (paragraph/table/chart/callout) → statements with `kind` (FACT/CALCULATION/INTERPRETATION/UNCERTAINTY), evidence/calc IDs, confidence.
2. Templates (`tools/templates/*.yaml`): full_report (14 sections per PRD §44), company_profile, earnings_analysis, risk_assessment, comparison, investigation, disambiguated_analysis, sector_thematic, executive_brief, data_table, risk_alert; required-section lists drive CO-1.
3. Renderer: markdown with inline `[E#]` citations, bibliography (type, title, date, URL/accession, retrieved_at, tier), tables, matplotlib charts saved to `results/assets/`, tag legend, disclaimer (research output, not investment advice), Data Limitations and Verification Notes sections auto-generated from state.
4. Missing required section → render "Not completed: <reason>" from DegradationNote (never filler).
5. Length control per target pages (config; ~500 words/page heuristic) with truncation only of low-priority blocks.

TESTS: render golden files; missing-section degradation; citation numbering stability; tag rendering; every template lists required sections; charts generated deterministically.
VALIDATION: GATE. ACCEPTANCE: rendering a synthetic verified AST yields valid markdown with all sections/citations; no uncited factual statement can render (renderer raises).
DOCS: `docs/tools/report_generator.md`, `docs/report_templates.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 18
TITLE: Short-Term Memory / Context Manager
============================================================
OBJECTIVE
Working memory with progressive summarization and evidence digests.

READ FIRST: STD-READ (PRD §23; Blueprint §7).

REQUIREMENTS
1. `memory/context_manager.py`: builds prompts from (query, assumptions, plan, rolling summaries, evidence digest, pinned facts); token estimation (tiktoken or provider counts; fallback heuristic disclosed); thresholds configurable (default summarize at 60% of budget).
2. Progressive summarization preserving numbers with evidence IDs (a summary must be verified to retain all pinned numeric facts — deterministic check).
3. Large tool output policy: store in evidence store, keep digest; chunk long docs; source-diversity-aware selection; token budgeting split defaults 40/30/20/10 (configurable).
4. Session lifecycle: create, snapshot, discard; write-back hooks to semantic/episodic (P19/P20).

TESTS: threshold triggering; numeric-retention check; over-budget behaviour; digest determinism; property test (summarize never drops pinned IDs).
VALIDATION: GATE. ACCEPTANCE: simulated long session stays under budget with pinned facts intact. DOCS: `docs/memory_short_term.md`. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 19
TITLE: Long-Term Semantic Memory Service (recall/write policies)
============================================================
OBJECTIVE
High-level semantic memory service used by planner/executor/graph.

READ FIRST: STD-READ (PRD §24; Blueprint §7; P15 outputs).

REQUIREMENTS
1. `memory/recall.py`: `recall_for_plan(profile) -> list[MemoryHit]` (per entity/topic/timeframe), `recall_before_call(tool,args)` returning fresh substitutable evidence or None; freshness policy by source type (`config/ttl.yaml`); confidence decay by age.
2. Write API: `write_incremental(evidence)` (verified=false, confidence-tagged) and `finalize_session(verified_claims)` upgrading to verified=true; session identity (`researcher_session`); restatement supersede.
3. Substitution accounting: every memory hit that avoids an external call increments counters used by AB-4.
4. Cross-company contamination filter (entity tags mandatory).

TESTS: freshness/staleness; substitution logic; supersede; entity filter; counters; two-session recall test (session A writes, session B recalls).
VALIDATION: GATE. ACCEPTANCE: Challenge-7-style recall over 3 synthetic-but-fixture entities returns entity-correct chunks with provenance. DOCS update. PROGRESS standard. STOP.

---
============================================================
IMPLEMENTATION PROMPT 20
TITLE: Episodic Memory
============================================================
OBJECTIVE
Process-level experience memory that changes future plans.

READ FIRST: STD-READ (PRD §25; Blueprint §7).

REQUIREMENTS
1. `memory/episodic.py` SQLite store for `Episode`; query-signature embedding + exact filters; write at end-of-run and on notable events (breaker trip, fallback success).
2. Lesson extraction: rule-based from metrics/trace facts (e.g., "financial_data_api primary failed 3/4 runs → prefer XBRL first"), each lesson stores support count and episode IDs; LLM phrasing optional but facts must come from trace.
3. `strategy_hints(profile)` API returning ranked hints with support and recency; used by planner (P23).
4. Compaction of lessons after N episodes (derived rules flagged `derived`).

TESTS: episode round trip; lesson derivation from synthetic traces; hint ranking; compaction; proof that hints alter a plan ordering (integration test with planner stub interface).
VALIDATION: GATE. ACCEPTANCE: after seeded episodes where transcripts yielded best guidance, hints rank transcript retrieval earlier. DOCS: `docs/memory_episodic.md`. PROGRESS standard. STOP.
