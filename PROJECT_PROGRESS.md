# ARA-1 Project Progress

> Single source of truth. Claude Code MUST read this before every task and update it after every task (see CLAUDE.md §3). Never mark COMPLETED merely because code was written.

## Current Phase
Phase 1 — Foundation (P01, P02 complete)

## Current Task
P02 — Configuration, Environment, Free-Tier Verification and LLM Provider Layer (COMPLETED); awaiting P03

## Overall Completion
2 / 57 prompts COMPLETED (3.5%)

## Task Register
Statuses: NOT_STARTED · IN_PROGRESS · BLOCKED · COMPLETED · NEEDS_REWORK

| TASK-ID | Title | Status | Started | Completed | Files changed | Tests | Validation | Notes |
|---|---|---|---|---|---|---|---|---|
| P01 | Repository foundation & standards | COMPLETED | 2026-10-01 | 2026-10-01 | see P01 record below | tests/unit/test_smoke.py (9), tests/unit/test_network_guard.py (4): 13 pass | clean venv `pip install -e .[dev]` OK; `make check` green; `lint-imports` 2/2 KEPT | ADR-010, ADR-013; TD-006..009 |
| P02 | Config, env, free-tier verification, LLM layer | COMPLETED | 2026-10-01 | 2026-10-01 | see P02 record below | 191 added (204 total offline, 5 live): config 48, llm_base 23, adapters 28, router 15, embeddings 25, verify_quotas 24, reliability 28, live 5 | `make check` green (ruff, format, mypy strict 39 files, lint-imports 2/2, 204 passed, coverage 95.03%); `ARA_LIVE=1 scripts/verify_quotas.py` all 5 configured deps OK; `ARA_LIVE=1 pytest -m live` 5 passed | ADR-002 accepted (OQ1 resolved), ADR-004 accepted, ADR-014/015/016 added; TD-010..016 |
| P03 | Error audit scaffold & claims ledger | NOT_STARTED | – | – | – | – | – | – |
| P04 | Domain models, logging, tracing | NOT_STARTED | – | – | – | – | – | – |
| P05 | Tool abstraction, registry, cache, budget | NOT_STARTED | – | – | – | – | – | – |
| P06 | Cassette infra & fault injector | NOT_STARTED | – | – | – | – | – | – |
| P07 | T01 sec_filing_search | NOT_STARTED | – | – | – | – | – | – |
| P08 | T04 financial_data_api | NOT_STARTED | – | – | – | – | – | – |
| P09 | T02 web_search | NOT_STARTED | – | – | – | – | – | – |
| P10 | T03 earnings_transcript | NOT_STARTED | – | – | – | – | – | – |
| P11 | T05 news_sentiment | NOT_STARTED | – | – | – | – | – | – |
| P12 | T08 company_profile | NOT_STARTED | – | – | – | – | – | – |
| P13 | T09 peer_comparison | NOT_STARTED | – | – | – | – | – | – |
| P14 | T12 calculation_engine | NOT_STARTED | – | – | – | – | – | – |
| P15 | Vector DB, chunkers, T06/T07 | NOT_STARTED | – | – | – | – | – | – |
| P16 | T11 fact_checker | NOT_STARTED | – | – | – | – | – | – |
| P17 | T10 report_generator & Report AST | NOT_STARTED | – | – | – | – | – | – |
| P18 | Short-term memory | NOT_STARTED | – | – | – | – | – | – |
| P19 | Semantic memory service | NOT_STARTED | – | – | – | – | – | – |
| P20 | Episodic memory | NOT_STARTED | – | – | – | – | – | – |
| P21 | Query analyzer | NOT_STARTED | – | – | – | – | – | – |
| P22 | Query disambiguation & edge cases | NOT_STARTED | – | – | – | – | – | – |
| P23 | Planner | NOT_STARTED | – | – | – | – | – | – |
| P24 | ReAct executor & guards | NOT_STARTED | – | – | – | – | – | – |
| P25 | LangGraph assembly + CLI | NOT_STARTED | – | – | – | – | – | – |
| P26 | Routing, replanning, gap checker | NOT_STARTED | – | – | – | – | – | – |
| P27 | Evidence normalization | NOT_STARTED | – | – | – | – | – | – |
| P28 | Conflict detection | NOT_STARTED | – | – | – | – | – | – |
| P29 | Conflict resolution | NOT_STARTED | – | – | – | – | – | – |
| P30 | Synthesis engine (threads, alignment) | NOT_STARTED | – | – | – | – | – | – |
| P31 | Fact verification pipeline | NOT_STARTED | – | – | – | – | – | – |
| P32 | Error handling framework | NOT_STARTED | – | – | – | – | – | – |
| P33 | Retry/backoff/jitter | NOT_STARTED | – | – | – | – | – | – |
| P34 | Fallback chains | NOT_STARTED | – | – | – | – | – | – |
| P35 | Circuit breaker | NOT_STARTED | – | – | – | – | – | – |
| P36 | Graceful degradation | NOT_STARTED | – | – | – | – | – | – |
| P37 | Full report pipeline | NOT_STARTED | – | – | – | – | – | – |
| P38 | Evaluation framework & specs | NOT_STARTED | – | – | – | – | – | – |
| P39 | Automated metrics | NOT_STARTED | – | – | – | – | – | – |
| P40 | LLM-as-judge | NOT_STARTED | – | – | – | – | – | – |
| P41 | Benchmark infra & dashboard | NOT_STARTED | – | – | – | – | – | – |
| P42 | Challenge 1 — Microsoft profile | NOT_STARTED | – | – | – | – | – | – |
| P43 | Challenge 2 — Apple earnings | NOT_STARTED | – | – | – | – | – | – |
| P44 | Challenge 3 — Tesla risk | NOT_STARTED | – | – | – | – | – | – |
| P45 | Challenge 4 — Cloud comparison | NOT_STARTED | – | – | – | – | – | – |
| P46 | Challenge 5 — Palantir contradiction | NOT_STARTED | – | – | – | – | – | – |
| P47 | Challenge 6 — Banks (ambiguous) | NOT_STARTED | – | – | – | – | – | – |
| P48 | Challenge 7 — Sector via memory | NOT_STARTED | – | – | – | – | – | – |
| P49 | Challenge 8 — NVIDIA under failures | NOT_STARTED | – | – | – | – | – | – |
| P50 | Failure injection, stress, unlock tests | NOT_STARTED | – | – | – | – | – | – |
| P51 | Optimization pass | NOT_STARTED | – | – | – | – | – | – |
| P52 | Trace gallery | NOT_STARTED | – | – | – | – | – | – |
| P53 | Evaluation report (final) | NOT_STARTED | – | – | – | – | – | – |
| P54 | Architecture docs & diagram | NOT_STARTED | – | – | – | – | – | – |
| P55 | README | NOT_STARTED | – | – | – | – | – | – |
| P56 | Final repository audit | NOT_STARTED | – | – | – | – | – | – |
| P57 | Final acceptance & submission readiness | NOT_STARTED | – | – | – | – | – | – |

## P01 record — Repository Foundation and Engineering Standards
**Plan (written before coding):**
1. Inspect the repo: git status/log, tree. Docs-only kit, no code, no `.gitignore` (`.env` unprotected).
2. Write `.gitignore` first so `.env` (real keys) cannot be committed.
3. `git mv` PRD/Blueprint/PROGRESS/ERROR_LOG from `docs/` to the root (CLAUDE.md + Blueprint §13 locations).
4. Create the package tree with docstring `__init__.py`; data dirs `config/ results/ docs/challenges` with `.gitkeep`.
5. Check current PyPI versions; write `pyproject.toml` (ruff, mypy strict, pytest markers, pytest-socket, coverage, import-linter), `setup.py` shim, `requirements.txt`.
6. `Makefile` targets: install, lint, type, imports, test, check, live.
7. Tests: smoke import of all packages; network guard (raw socket + httpx blocked; asyncio OK); live gating.
8. README stub with the E5.3 AI-tools section; `.zetheta-project.json` per source D4.
9. Import all 56 PRD matrix rows into traceability; ADR-010 (+ADR-013); TD-006..009.
10. Clean venv install, `make check`, contract negative test, commit `P01: ...`.

**Baseline before P01:** no code and no checks (`make check` impossible: no Makefile, no make binary, no package). Commit `4888893`.

**Validation (2026-10-01, Windows 11, Python 3.13.3, GNU Make 4.4.1):**
- `py -3.13 -m venv .venv` → `.venv\Scripts\python -m pip install -e ".[dev]"` → success (ara1 0.1.0, langchain 1.4.3, langgraph 1.2.12, chromadb 1.5.9, torch 2.14.1).
- `make check` → ruff OK (27 files formatted), mypy strict "no issues in 20 source files", lint-imports "2 kept, 0 broken", pytest "13 passed", coverage 100% (empty packages).
- Contract negative test: injecting `import graph` into `ara` and `import evaluation` into `agent` → each reported BROKEN; reverted (no diff).
- `make live` → 0 selected, exits 0.
- Issues found and fixed during validation: 5 docstring lines over 100 chars (ruff); mypy `python_version=3.11` failing on numpy 3.12-syntax stubs (ADR-013); pytest-socket raises `SocketConnectBlockedError` (a RuntimeError) plus a UserWarning, so tests were corrected; `make live` failed with exit 5 when no live tests exist (fixed).

**Acceptance:** clean-venv install ✓ · GATE green ✓ · tree matches Blueprint §13 at directory/package level ✓ (module files deferred to their prompts, TD-006) · traceability holds all 56 PRD rows ✓ · ADR-001..010 present (+ADR-013) ✓.

## P02 record — Configuration, Environment, Free-Tier Verification and LLM Provider Layer
**Plan (written before coding):**
1. Baseline: `make check` green (ruff, mypy strict 20 files, lint-imports 2/2, 13 tests, coverage 100%). Recorded below.
2. Verify free-tier facts from official docs/pricing pages (Gemini, Groq, OpenRouter, Mistral, FMP, Tavily, NewsAPI, GDELT, EDGAR, Alpha Vantage); capture URL + retrieval date for each; write `docs/API_VIABILITY.md` with limits/verdict/fallback. Ignore the source document's figures.
3. `ara/errors.py`: minimal exception hierarchy now (`AraError`, `ConfigError`, `LLMError(transient)`) — the rest lands in P04.
4. `ara/config.py`: pydantic-settings `Settings` (SecretStr keys, paths, log level, ARA_LIVE), YAML loaders for `config/{models,budgets,ttl}.yaml` validated by Pydantic models; `.env.example` with placeholders only.
5. `config/models.yaml` (task-class → provider/model routing), `config/budgets.yaml`, `config/ttl.yaml` — values from step 2, not from the source text.
6. `agent/llm/`: `base.py` (`LLMClient` protocol, `GenerationResult`, `TokenUsage`, `RetryPolicy` protocol + placeholder pass-through policy → TD-001), `gemini.py` + `groq.py` adapters over httpx (keys present for both), `router.py` (task class → adapter+model, fallback order from config).
7. `memory/embeddings.py`: `Embedder` protocol + `SentenceTransformerEmbedder` with dimension discovered at runtime (never hardcoded), lazy model load so offline tests don't download.
8. `scripts/verify_quotas.py`: key presence table offline; with `ARA_LIVE=1` a real probe per provider reporting quota headers where exposed; exits non-zero only on hard failure.
9. Tests (offline, respx cassettes): config env override/missing-required/secret-not-in-repr, YAML loading, both adapters' contract + structured-output success/validation-failure, transient-vs-permanent error mapping, router selection, embedder dim discovery, verify_quotas offline path.
10. GATE + `ARA_LIVE=1 python scripts/verify_quotas.py`; the structured-output reliability test set drives ADR-002 default + OQ1; update DECISIONS (ADR-002/004), TRACEABILITY, TECHNICAL_DEBT, README, PROGRESS.

**Baseline before P02 (2026-10-01):** `make check` green — ruff OK (27 files), mypy strict "no issues in 20 source files", lint-imports "2 kept, 0 broken", pytest "13 passed", coverage 100%. No pre-existing failures. Commit `ead8714`.

**Validation (2026-10-01, Windows 11, Python 3.13.3):**
- `make check` → ruff OK, `ruff format --check` 46 files formatted, mypy strict "no issues found in
  39 source files", lint-imports "2 kept, 0 broken", pytest **204 passed, 5 skipped (live)**,
  coverage **95.03%** (gate 80%).
- `ARA_LIVE=1 python scripts/verify_quotas.py` → all five configured dependencies answered:
  gemini ok (44 models with `generateContent`; quota not exposed), groq ok
  (`limit-requests=1000 limit-tokens=8000 remaining-requests=993`), fmp ok, tavily ok
  (`plan=Researcher used=0 limit=1000 remaining=1000`), sec ok (User-Agent built). The four
  unconfigured optional dependencies reported `skipped`, not failure.
- `ARA_LIVE=1 python -m pytest -q -m live` → **5 passed** (quota check, Groq quota headers, router
  producing a validated Pydantic model from a real provider, and real cross-provider fall-through).
- `ARA_LIVE=1 python scripts/llm_reliability.py` → recorded to
  `results/llm_reliability_2026-10-01.json`; summary in ADR-002.

**Free-tier verification (requirement 2) — `docs/API_VIABILITY.md`, 12 dependencies, every figure
carrying a URL, a retrieval date and an evidence type (DOC = documentation, LIVE = observed):**
- SEC EDGAR: 10 req/s ceiling and the mandated User-Agent **confirmed correct** (we use 5 req/s).
- Alpha Vantage 25 req/day and NewsAPI's dev-tier restrictions **confirmed correct**.
- FMP: 250 req/day, US-only, personal use, `limit` max 5. Live probe: profile, income-statement,
  analyst-estimates and stock-peers return 200; **earning-call-transcript returns HTTP 402**.
- Gemini: Google **no longer publishes per-model free-tier RPM/TPM/RPD**; limits are per project
  and visible only in AI Studio. Free-tier content is "used to improve our products".
  `gemini-2.5-flash` answers **404 "no longer available to new users"** despite being listed by
  `GET /models`.
- Groq: free plan is 30 RPM / 1000 RPD / **8000 TPM** / 200000 TPD, confirmed first-hand from
  response headers. **No Llama-class chat model remains** on the free plan.
- Tavily: 1000 credits/month, and `GET /usage` reports exact remaining credits.
- GDELT: **HTTP 429 on every attempt from this host**, so it is not adopted (ADR-015).
- OpenRouter: free-model RPM/RPD exist only as client-side constants in the docs page, so they
  cannot be quoted; `GET /api/v1/key` reports the daily counter.
- Mistral: **no API free tier documented** on 2026-10-01.

**Structured-output reliability (requirement 6, resolves OQ1):** 12 schema-constrained cases, three
per task class, temperature 0, run live against all six candidates. Two results contradicted the
obvious assumption: `gemini-3.8-flash` scored **0/12** (six 503 "high demand", six 429 "quota
exceeded") while the Flash-Lite models scored 12/12, and the larger `gpt-oss-120b` matched the
smaller `gpt-oss-20b` at 12/12 while being slower and more token-hungry. Full table in ADR-002;
`config/models.yaml` ordering follows it. One case (`judge-unsupported`) was rewritten mid-task:
five of six models answered "partially_supported" where the expectation said "unsupported", and on
review the models were right about the original prompt, so the case was fixed and the whole suite
re-measured rather than recording models as wrong for being right.

**Deviations from the source documents, each disclosed:** PRD §79's GDELT recommendation is not
adopted (ADR-015); its "Groq free tier (Llama-class)" is stale (no such model remains); FMP
transcripts are not free, so T03 must use its fallback chain (TD-010, ADR-016).

**Acceptance criteria:**
- Two LLM adapters behind one interface ✓ (`GeminiClient`, `GroqClient` both satisfy `LLMClient`;
  asserted in `tests/component/test_llm_adapters.py::test_both_adapters_satisfy_the_client_protocol`).
- `docs/API_VIABILITY.md` has evidence links and dates for every dependency ✓ (12 dependencies,
  verification date 2026-10-01 stated per section).
- No secrets in repo ✓ (`.env` gitignored; `.env.example` placeholders only; every key is
  `SecretStr`, absent from `repr`/`str`/JSON and from adapter error messages — four tests assert it).

**Status:** COMPLETED

## Completed Tasks
- P01 Repository foundation & standards (2026-10-01)
- P02 Configuration, environment, free-tier verification and LLM provider layer (2026-10-01)

## In Progress
(none)

## Pending Tasks
P02–P57 (see register)

## Files Created
P02: `ara/config.py`, `ara/errors.py`, `agent/llm/{__init__,base,http_client,gemini,groq,router}.py`,
`memory/embeddings.py`, `scripts/verify_quotas.py`, `scripts/llm_reliability.py`,
`config/{models,budgets,ttl}.yaml`, `.env.example`, `docs/API_VIABILITY.md`,
`results/llm_reliability_2026-10-01.json`,
`tests/unit/{test_config,test_llm_base,test_llm_router,test_embeddings,test_verify_quotas,test_llm_reliability}.py`,
`tests/component/test_llm_adapters.py`, `tests/integration/test_live_providers.py`

P01: `.gitignore`, `pyproject.toml`, `setup.py`, `requirements.txt`, `Makefile`, `README.md`, `.zetheta-project.json`, `{ara,agent,graph,tools,memory,synthesis,verification,evaluation,scripts}/__init__.py`, `tests/__init__.py`, `tests/{unit,component,integration,e2e,stress,faults,fixtures}/__init__.py`, `tests/conftest.py`, `tests/unit/test_smoke.py`, `tests/unit/test_network_guard.py`, `.gitkeep` in `config/ results/ results/traces/curated/ docs/challenges/`

## Files Modified
P02: `pyproject.toml` (+`pyyaml`, +`types-PyYAML`, ruff per-file-ignores for `scripts/**` T20,
ignore D107 with rationale), `requirements.txt` (mirror), `tests/conftest.py` (environment
isolation so no test can read a real `.env`; `live`-marked tests exempt), `README.md` (API-key
table, configuration section, quota-check and reliability-harness usage, free-tier caveats),
`docs/DECISIONS.md` (ADR-002 and ADR-004 accepted with evidence; ADR-014/015/016 added),
`docs/TECHNICAL_DEBT.md` (TD-001 and TD-004 specified; TD-010..016 added),
`docs/REQUIREMENT_TRACEABILITY.md` (SEC-001, SEC-003, OBS-004, MEM-002, EVAL-023 advanced; nine
P02 capability rows added), `ERROR_LOG.md` (P02 API verification notes for the P03 ledger)

P01: moved `docs/{PRD,ARCHITECTURE_BLUEPRINT,PROJECT_PROGRESS,ERROR_LOG}.md` → repo root (git mv); `docs/DECISIONS.md` (ADR-010 accepted, ADR-013 added); `docs/REQUIREMENT_TRACEABILITY.md` (56 rows imported); `docs/TECHNICAL_DEBT.md` (TD-006..009)

## Tests Added
P01: test_smoke (9 parametrized), test_network_guard (4)
P02: 191 tests — `test_config.py` 48, `test_llm_base.py` 23, `test_llm_adapters.py` 28 (respx
cassettes replaying real 2026-10-01 response shapes), `test_llm_router.py` 15,
`test_embeddings.py` 25, `test_verify_quotas.py` 24, `test_llm_reliability.py` 28,
`test_live_providers.py` 5 (marked `live`)

## Tests Passing
204 / 204 offline (13 from P01 + 191 from P02); 5 live tests pass with ARA_LIVE=1.
Coverage 95.03% (gate 80%).

## Tests Failing
0

## Known Bugs
(none)

## Known Limitations
- Windows needs GNU Make (`winget install ezwinports.make`); new shells pick it up from PATH (TD-008).
- pytest-socket permits loopback for asyncio on Windows (ADR-013, TD-009).
- `NoRetryPolicy` is a deliberate single-attempt placeholder until P33 (TD-001). No retry behaviour
  is claimed anywhere.
- Gemini's free-tier quota cannot be measured at runtime, so the governor must react to 429/503
  instead of pre-checking (TD-012).
- Groq's 8000 tokens/minute is the binding LLM constraint; filing-sized text must go to Gemini
  Flash-Lite (TD-004).
- FMP earnings-call transcripts are paid-only, so T03 ships on its fallback chain (TD-010).
- GDELT is unreachable from this host (HTTP 429 on every attempt), so it is disabled (TD-011).
- Strict structured output has no optional fields: a field a model may omit must be nullable
  (TD-014).
- Only two of four configured LLM providers have adapters (TD-016).

## Architectural Decisions
See docs/DECISIONS.md. P02: **ADR-002 accepted** (provider-agnostic wrapper over Gemini + Groq,
task-class routing, model order chosen by live measurement — resolves OQ1); **ADR-004 accepted**
(local embeddings, dimension read from the model); **ADR-014** (plain httpx, no provider SDKs);
**ADR-015** (news via Tavily, GDELT not adopted — PRD §79 deviation); **ADR-016** (FMP
analyst-estimates for consensus, transcripts not free — resolves OQ2).
Earlier: ADR-001…ADR-012 seeded, ADR-010 and ADR-013 accepted in P01.

## API/Dependency Decisions
Dependency version ranges: ADR-010 (PyPI checked 2026-10-01); P02 added `pyyaml` and
`types-PyYAML` under the same policy. API viability: `docs/API_VIABILITY.md` (12 dependencies
verified 2026-10-01, with URL + date + evidence type per claim). Adopted: SEC EDGAR, Gemini, Groq,
FMP, Tavily, local sentence-transformers, Chroma. Not adopted: GDELT (429 from this host), NewsAPI
(dev-tier licence + 24 h delay), OpenRouter and Mistral (no adapter; Mistral documents no API free
tier), Alpha Vantage (25 req/day, no key configured).

## Research Questions
- ~~OQ1 best free LLM within quotas~~ **RESOLVED (P02)**: measured, not assumed. `gpt-oss-20b` and
  `gemini-3.5-flash-lite` both scored 12/12; routing splits them by the binding token constraint.
  `gemini-3.8-flash` scored 0/12 on the free tier. Evidence
  `results/llm_reliability_2026-10-01.json`, decision ADR-002.
- ~~OQ2 consensus estimates source (C2)~~ **RESOLVED (P02)**: FMP `/stable/analyst-estimates` is on
  the free plan (verified live); transcripts are not (HTTP 402). ADR-016.
- OQ3 market-share source (C4) · OQ4 corpus for 500-summary unlock · OQ5 gold benchmark authorship
  (USER) — still open.
- ~~OQ6 packaging layout~~ resolved by ADR-013 (pyproject + setup shim).
- New (P02): can GDELT be reached from the deployment host? Re-tested in P11 (TD-011, ADR-015).

## Error Audit Status
Not started (P03). Target: 7 confirmed errors in ERROR_LOG.md with evidence + guards. P02 added a
"P02 verification notes" section to `ERROR_LOG.md` recording eight API claims checked against
primary sources (three confirmed correct, three stale or false, two not reproducible), as input to
the P03 claims ledger. None is counted as a seeded error, because PRD §79 flags its own figures as
needing re-verification.

## Evaluation Status
Not started (P38–P41).

## Challenge Status
| Challenge | Status | Run date | Quality score | Notes |
|---|---|---|---|---|
| C1 | NOT_STARTED | – | – | |
| C2 | NOT_STARTED | – | – | |
| C3 | NOT_STARTED | – | – | |
| C4 | NOT_STARTED | – | – | |
| C5 | NOT_STARTED | – | – | |
| C6 | NOT_STARTED | – | – | |
| C7 | NOT_STARTED | – | – | |
| C8 | NOT_STARTED | – | – | |

## Documentation Status
| Doc | Status |
|---|---|
| README.md | P02: setup, API keys with verified free-tier limits, configuration, quota check, make targets, AI-tools section |
| PRD.md / ARCHITECTURE_BLUEPRINT.md | delivered (v1.0) |
| docs/API_VIABILITY.md | P02: 12 dependencies verified with evidence links and dates |
| docs/DECISIONS.md | ADR-001..016 (010, 013 accepted P01; 002, 004 accepted and 014..016 added P02) |
| docs/REQUIREMENT_TRACEABILITY.md | 56 PRD rows + 9 P02 capability rows; 5 rows advanced to IN_PROGRESS with tests named |
| docs/TECHNICAL_DEBT.md | TD-001..016 (TD-010..016 added P02) |
| ERROR_LOG.md | scaffold + P02 API verification notes |
| docs/architecture_specification_final.md | NOT_STARTED |
| docs/trace_gallery.md | NOT_STARTED |
| docs/optimization_log.md | NOT_STARTED |
| docs/evaluation_report_final.md | NOT_STARTED |
| FINAL_AUDIT_REPORT.md | NOT_STARTED |

## USER ACTION REQUIRED (running list)
- ~~Provide API keys in `.env`~~ **DONE**: `GOOGLE_API_KEY`, `GROQ_API_KEY`, `FMP_API_KEY`,
  `TAVILY_API_KEY`, `SEC_CONTACT_EMAIL` are all present and verified live on 2026-10-01. Optional
  and not configured: Alpha Vantage, NewsAPI, OpenRouter, Mistral.
- **Be aware** that Google states free-tier Gemini content is "used to improve our products", and
  FMP's free plan is licensed for personal use only. Both are disclosed in the README.
- Fill identity placeholders in `.zetheta-project.json` (TD-007).
- Author gold benchmark summaries (MSFT/AAPL/TSLA) — P41.
- Review trace-gallery commentary — P52.
- Confirm README AI-tools section — P55.
- Record 10-min Loom (Challenge 4), rename/transfer repo, submit portal form — P57.

## Next Recommended Task
P03 — Error Audit scaffold and claims ledger. It should start from the "P02 verification notes" in
`ERROR_LOG.md` and from `docs/API_VIABILITY.md`, then extend the ledger to the numeric, formula,
date and definition claims in the source document.

## Last Validation
`make check` (venv Python 3.13.3, 2026-10-01): ruff ✓, `ruff format --check` ✓ (46 files), mypy
strict ✓ (39 files), lint-imports 2/2 KEPT, pytest **204 passed, 5 skipped (live)**, coverage
**95.03%**. Live: `ARA_LIVE=1 scripts/verify_quotas.py` → 5/5 configured dependencies ok;
`ARA_LIVE=1 pytest -m live` → 5 passed.

## Last Updated
2026-10-01 (P02)
