# Architecture Decision Records

Record every important decision here. Do not change an accepted decision without a new ADR that supersedes it.

## ADR-001 — Agent pattern: hybrid Plan-and-Execute + bounded ReAct
- **Context:** Source permits ReAct, P&E or hybrid; must satisfy AB-1/AB-2/AB-3 and Challenges 5/8.
- **Options considered:** Pure ReAct; pure P&E; hybrid
- **Selected option:** Hybrid
- **Reason:** Coverage and tool economy from planning; adaptivity and failure handling from micro-loops; replan node fixes P&E rigidity (source A1.4).
- **Trade-offs:** More components than either pure pattern
- **Consequences:** Planner, executor, replan router, gap checker required
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-002 — LLM: provider-agnostic wrapper over Gemini and Groq, routed by task class
- **Context:** User constraint: good and free. Free quotas and model line-ups change often, and
  P02's verification showed exactly that: Groq's free plan no longer carries any Llama-class chat
  model, `gemini-2.5-flash` answers 404 "no longer available to new users", and Google has stopped
  publishing per-model free-tier rate limits (`docs/API_VIABILITY.md` §3, §4).
- **Options considered:** Single provider; wrapper with two or more providers; wrapper with a
  hosted aggregator (OpenRouter) as the only backend.
- **Selected option:** One `LLMClient` interface (`agent/llm/base.py`) with two adapters —
  `GeminiClient` and `GroqClient` — behind an `LLMRouter` that dispatches on the task class
  `classify | extract | reason | judge`, with the candidate list per class in `config/models.yaml`.
  OpenRouter and Mistral are accepted by configuration but have no adapter (TD-016).
- **How the defaults were chosen (resolves OQ1):** `scripts/llm_reliability.py` ran 12
  schema-constrained cases (three per task class) at temperature 0 against every candidate, scoring
  both schema validity and answer correctness. The recorded run is
  `results/llm_reliability_2026-10-01.json`:

  | provider | model | schema | correct | API errors | median | tokens/case |
  |---|---|---|---|---|---|---|
  | groq | openai/gpt-oss-20b | 12/12 | **12/12** | 0 | 605 ms | 487 |
  | gemini | gemini-3.5-flash-lite | 12/12 | **12/12** | 0 | 960 ms | 122 |
  | groq | openai/gpt-oss-120b | 12/12 | **12/12** | 0 | 903 ms | 524 |
  | groq | qwen/qwen3.8-27b | 12/12 | 10/12 | 0 | 200 ms | 140 |
  | gemini | gemini-3.1-flash-lite | 10/12 | 10/12 | 2 | 3608 ms | 108 |
  | gemini | gemini-3.8-flash | 0/12 | **0/12** | 12 | 1548 ms | – |

  Four findings, two of them against expectation:
  1. **`gemini-3.8-flash` is unusable on the free tier** — all twelve cases failed, six with HTTP
     503 "high demand" and six with HTTP 429 "quota exceeded". The Flash-**Lite** models served
     every case, so the newest flagship model is the worst available choice here.
  2. **The bigger Groq model buys nothing**: `gpt-oss-120b` matched `gpt-oss-20b` at 12/12 while
     being slower and spending more tokens against the 8000 TPM cap, so 20b leads.
  3. `qwen/qwen3.8-27b` is three times faster than anything else, but it misread a single-company
     request as a comparison and called a restatement irreconcilable: a fallback, not a lead.
  4. The older Flash-Lite generation is not a like-for-like spare: `gemini-3.1-flash-lite` took two
     503s and is 3.7 times slower.

  Routing therefore follows the binding constraint, which is Groq's 8000 tokens/minute: Groq takes
  the short prompts (`classify`, `judge`) and Gemini Flash-Lite takes the long-context work
  (`extract`, `reason`). `judge` leads with a different provider family from `reason`, per
  Blueprint §11 (R8, judge bias).
- **Reason:** Avoids lock-in; survives quota and model churn, which P02 observed happening inside a
  single day; lets a measured ranking replace guesswork.
- **Trade-offs:** Extra abstraction and per-provider quirks. The most visible one: Groq rejects a
  strict `json_schema` unless every object sets `additionalProperties: false`, so schemas are
  rewritten centrally in `strict_json_schema`, which also removes the notion of an optional field
  (TD-014).
- **Consequences:** Model ids live only in `config/models.yaml`; the router falls through on
  transient, permanent and schema failures alike; the reliability harness must be re-run whenever a
  provider changes its free tier, and `config/models.yaml` updated with it.
- **Date:** 2026-10-01
- **Status:** Accepted

## ADR-003 — Vector DB: Chroma persistent local
- **Context:** Free tiers only; source recommends Chroma for development.
- **Options considered:** Chroma; Qdrant; Pinecone; Weaviate
- **Selected option:** Chroma behind VectorStore interface
- **Reason:** Zero cost/setup; interface allows migration
- **Trade-offs:** Single-node; limited ops features
- **Consequences:** Adapters possible later (OPT)
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-004 — Embeddings, re-ranker, sentiment run locally
- **Context:** No paid API budget; avoid quota coupling. P02 confirmed the coupling risk is real:
  Gemini's per-request free-tier quota is not published at all, and the only free-tier embedding
  figure Google still publishes is a batch enqueued-token cap (`docs/API_VIABILITY.md` §3).
- **Options considered:** Hosted embeddings; local sentence-transformers
- **Selected option:** Local (`memory/embeddings.py`). The concrete model is chosen by the P15
  benchmark; until then the default is `sentence-transformers/all-MiniLM-L6-v2`, overridable with
  `EMBEDDING_MODEL`.
- **P15 update (2026-10-07):** benchmarked four local models on 956 chunks of recorded 10-K and news text with 30 hand-written queries (`docs/memory_semantic.md`). **`intfloat/e5-small-v2` is the default** (MRR 0.831 unfiltered and filtered, Recall@5 0.97, best on paraphrase queries); all-MiniLM-L6-v2 (0.791 / 0.812) is superseded - its 256-token window also truncates the 1,400-character chunks. e5 needs `query:` / `passage:` prefixes, kept as data in `config/memory.yaml`. Differences between the top models on lexical queries are within two queries of thirty; the choice rests mostly on paraphrase recall. An existing collection built with another model must be migrated (`scripts/memory_migrate.py`).
- **Reason:** Free, deterministic, offline-testable, and no quota to exhaust mid-run.
- **Trade-offs:** CPU latency; the first load downloads the model, so it needs network once.
- **Consequences:** `Embedder` is a protocol, so a hosted adapter can be added without touching
  callers. **The dimension is read from the loaded model** via
  `get_sentence_embedding_dimension()`, and a model that reports none raises rather than falling
  back to a guess: the vector-store collection records the dimension it was built with, so a
  silently wrong constant would corrupt retrieval. The model loads lazily through an injected
  loader, which is what lets the offline suite test the contract with a stub and no download.
- **Date:** 2026-10-01
- **Status:** Accepted (embedding model benchmarked in P15)

## ADR-005 — SQLite for checkpoints, budgets, cache, episodic store
- **Context:** Simple, embedded, free; multi-process safe with WAL.
- **Options considered:** SQLite; Postgres; files
- **Selected option:** SQLite
- **Reason:** Zero-ops
- **Trade-offs:** Scale limits
- **Consequences:** Swap to Postgres via interfaces later
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-006 — Free-tier budget governor with persisted quotas
- **Context:** Free quotas are the main operational risk.
- **Options considered:** Ad hoc counters; governor
- **Selected option:** Central governor + cache + cassettes for dev
- **Reason:** Prevents surprise exhaustion; supports degrade decisions
- **Trade-offs:** Complexity
- **Consequences:** All external calls pass governor
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-007 — Tool-call budgeting: logical calls vs attempts
- **Context:** Source caps at 20 tool calls per task, but multi-company and failure-heavy tasks (C4, C5, C7, C8) need more, and retries would consume the cap.
- **Options considered:** Flat cap incl. retries; logical cap + separate attempt budget; unlimited
- **Selected option:** Per-report-type logical-call caps (default 20 for single-company brief; higher documented values for C4/C5/C8) with separate attempt budget; classification RECOMMENDED
- **Reason:** Preserves the source's intent (bounded, efficient) without making hard challenges impossible
- **Trade-offs:** Deviation from literal source text (disclosed)
- **Consequences:** Budgets in config; trace shows both counters
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-008 — Deterministic-first verification
- **Context:** LLM verification alone can hallucinate agreement.
- **Options considered:** LLM-only; deterministic-first
- **Selected option:** Deterministic numeric/citation/entity checks, then LLM entailment (never overriding a numeric mismatch)
- **Reason:** Reliability for FA metrics
- **Trade-offs:** More code
- **Consequences:** Verifier pipeline order fixed
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-009 — Source-tier order and weights are configuration
- **Context:** The source document's tier ordering was subject to the Error Audit. The audit (P03)
  found it inverted: §A6.2 ranks "Social media posts and anonymous forum discussions" as Tier 4 and
  "Major news outlets (Reuters, Bloomberg News, Financial Times)" as Tier 5, while describing the
  former as "unverified and subject to manipulation" and the latter as having "editorial oversight".
  Recorded as error **E2** in `ERROR_LOG.md`.
- **Options considered:** Hardcode the order in the synthesis engine; keep it in configuration.
- **Selected option:** `config/source_tiers.yaml`, with the corrected order now **signed off** by
  the audit rather than provisional: regulatory filing → structured financial API → management
  commentary → professional journalism → crowd-sourced.
- **Reason:** Correctable without a code change, and the audit's correction has somewhere to live
  that the synthesis layer actually reads. Keeping it as data is also what let the guard test assert
  the ordering directly.
- **Trade-offs:** One more file to keep in step with the conflict-resolution code; mitigated by the
  guard test, which fails if news ever drops below social media or if the weights stop decreasing
  monotonically.
- **Consequences:** Synthesis (P27–P29) reads this file and never embeds a tier order. Tier
  comparison runs only after comparability, temporal and restatement checks (`policy` block), and a
  numeric claim resting solely on tier 5 is reported unverified.
- **Date:** 2026-10-01
- **Status:** Accepted (ordering audited in P03)

## ADR-010 — Dependency versions and LangGraph/LangChain API surface
- **Context:** Source pins are minimums and samples may not match current APIs.
- **Options considered:** Copy source pins; check current stable
- **Selected option:** Check current stable versions on PyPI (`pip index versions`, 2026-10-01). Lower bound = current stable minor, upper bound = next major (`>=X.Y,<X+1`). For 0.x packages the upper bound is the next minor, since 0.x minors may break. Ranges live in `pyproject.toml`; `requirements.txt` mirrors them.

  | Package | Latest stable (2026-10-01) | Range | Source E5.1 pin |
  |---|---|---|---|
  | langchain | 1.4.3 | `>=1.4,<2` | `>=0.2.0` (two majors stale) |
  | langchain-core | 1.6.6 | `>=1.6,<2` | – |
  | langgraph | 1.2.12 | `>=1.2,<2` | `>=0.1.0` (stale) |
  | pydantic | 2.13.5 | `>=2.13,<3` | `>=2.0.0` |
  | pydantic-settings | 2.15.0 | `>=2.15,<3` | – |
  | httpx | 0.28.1 | `>=0.28,<0.29` | `>=0.27.0` |
  | tenacity | 9.1.4 | `>=9.1,<10` | `>=8.2.0` |
  | chromadb | 1.5.9 | `>=1.5,<2` | `>=0.4.0` (major API change since) |
  | sentence-transformers | 6.1.0 | `>=6.1,<7` | – |
  | structlog | 26.1.0 | `>=26.1,<27` | – |
  | python-dotenv | 1.2.4 | `>=1.2,<2` | `>=1.0.0` |
  | pytest / pytest-asyncio / pytest-socket / pytest-cov | 9.1.1 / 1.4.0 / 0.8.1 / 7.1.0 | major-bounded | `pytest>=8.0.0` |
  | hypothesis / respx | 6.168.3 / 0.23.1 | major/minor-bounded | – |
  | ruff / mypy / import-linter | 0.16.9 / 2.3.1 / 2.15 | major/minor-bounded | – |

  Not adopted from source E5.1: `openai`, `anthropic` (paid APIs; free-tier provider SDKs are chosen in P02 per ADR-002), `pinecone-client` (ADR-003 picks Chroma), `tiktoken` (OpenAI tokenizer; token accounting is provider-specific and lands in P04), `yfinance`/`textblob`/`beautifulsoup4`/`rich` (each added by the prompt that first uses it, so no unused dependencies).
- **Reason:** The source pins predate the LangChain/LangGraph 1.x and Chroma 1.x API changes. Bounding at the next major prevents silent breaking upgrades. The source's `add_conditional_edges` sample must be revalidated against LangGraph 1.2 in P25.
- **Trade-offs:** Upper bounds need occasional manual bumps. Heavy ML dependencies (torch via sentence-transformers) are installed from P01, even though first used in P02/P15.
- **Consequences:** Python ≥3.11 (developed on 3.13.3). A new major requires a superseding ADR.
- **Date:** 2026-10-01
- **Status:** Accepted

## ADR-013 — Packaging and repository layout details (resolves OQ6)
- **Context:** P01 asks for `pyproject.toml` + `setup.py`, and for `__init__.py` files across the Blueprint §13 tree, which includes non-code directories. CLAUDE.md and Blueprint §13 place PRD/Blueprint/PROGRESS/ERROR_LOG at the repo root, but the kit shipped them under `docs/`.
- **Options considered:** (a) `__init__.py` in every directory; (b) only in Python packages, data directories kept as plain folders
- **Selected option:** (b). Python packages (`ara agent graph tools memory synthesis verification evaluation scripts tests tests/*`) get docstring `__init__.py` files. `config/`, `results/`, `docs/` are data directories (`.gitkeep`). A top-level `config` package would shadow common third-party names, and `ara/config.py` (P02) loads YAML from `config/` by path. Metadata lives only in `pyproject.toml` (setuptools backend); `setup.py` is a one-line `setup()` shim. Root docs moved from `docs/` to the root with `git mv` (history kept).
- **Additional:** `pytest-socket` runs with `--allow-hosts=127.0.0.1,::1` rather than bare `--disable-socket`. On Windows the asyncio event loop builds a loopback `socketpair`, which `--disable-socket` breaks. Verified 2026-10-01 (Python 3.13.3, pytest-socket 0.8.1): `pytest -o addopts= --disable-socket` errors in `asyncio/proactor_events.py:_make_self_pipe → socket.socketpair() → SocketBlockedError`. All non-loopback connections are still blocked, as tested in `tests/unit/test_network_guard.py`. Live tests are gated by `ARA_LIVE=1` (in `tests/conftest.py`).
- **mypy:** `python_version` is left unset, so mypy checks against the running interpreter. Pinning `3.11` fails on installed third-party stubs that use 3.12-only syntax (numpy 2.5 `type` statements). Ruff `target-version = py311` still enforces 3.11-compatible syntax in ARA-1 code.
- **Trade-offs:** A test could in principle reach a local service on loopback. Acceptable: no ARA-1 dependency runs a local network service in tests.
- **Consequences:** import-linter contracts in `pyproject.toml` enforce Blueprint §13. Layers: scripts > graph > agent > {tools|memory|synthesis|verification|evaluation} (mutually independent) > ara, plus a forbidden contract stopping `agent` from importing `verification`/`evaluation`.
- **Date:** 2026-10-01
- **Status:** Accepted

## ADR-011 — Error Audit corrections applied to design
- **Context:** The source document states it contains exactly seven deliberate factual or logical
  errors. P03 read all 71 pages, entered every checkable claim into `docs/ERROR_AUDIT_LEDGER.md`
  (150 rows) and resolved each one against a primary external source, an arithmetic or
  internal-consistency check, a live API response, or by executing the code sample.
- **Options considered:** (a) record the corrections in prose only; (b) record them as data that
  code and tests can read; (c) silently implement the corrections without recording them.
- **Selected option:** (b). `ERROR_LOG.md` carries the nine required fields per error for a human
  reader, and `config/error_audit_corrections.yaml` carries the same findings as data, with the
  corrected values, the evidence URLs, the retrieval date, the guard and the prompts that must
  re-check it. `scripts/check_ledger.py` fails if the three artefacts drift apart.
- **Reason:** A correction recorded only in prose is a correction that will be re-broken. Each of
  the seven now has a guard placed where the wrong claim would otherwise have entered the system,
  and `tests/unit/test_error_audit_guards.py` runs those guards on every `make check`.
- **The seven confirmed errors and where each correction now lives:**

  | ID | What the document got wrong | Correction lives in |
  |---|---|---|
  | E1 | AB-4 memory utilisation "calculated as memory_hits **multiplied by** total_api_calls" | `PRD.md` §62 (division form); guard asserts a counterexample |
  | E2 | Source tiers 4 and 5 inverted (social media above edited news) | `config/source_tiers.yaml` |
  | E3 | "first US bank stress tests under SCAP … 2007 following the Dodd-Frank Act" | `config/error_audit_corrections.yaml` (SCAP 2009, Dodd-Frank 2010-07-21, EBA from 2011-01-01) |
  | E4 | Indian annual returns filed on "Form 20-F" with the MCA | registry (MGT-7/MGT-7A s.92, AOC-4 s.137; 20-F is US SEC) |
  | E5 | `text-embedding-3-large: 1024 dimensions` | `memory/embeddings.py` reads the dimension from the model (ADR-004); no literal exists |
  | E6 | FMP free tier "covers … earnings transcripts" | `docs/API_VIABILITY.md` §5, TD-010, T03 fallback chain |
  | E7 | Challenges require tools the unlock ladder grants only afterwards | ADR-012 plus `tools/manifest.yaml` (P05) |

- **Changes to PRD/Blueprint:** only one was needed. PRD §34 already carried the corrected tier
  order as provisional "pending audit sign-off"; it now states the audit finding explicitly and
  cites E2. PRD §62 already defined AB-4 as a division, and PRD §29 already required the embedding
  dimension to be read at runtime, so E1 and E5 needed no specification change — the PRD had
  anticipated both. Nothing in the PRD or Blueprint repeated the E3, E4, E6 or E7 claims.
- **Trade-offs:** Two artefacts describe the same findings (prose and data), which could drift.
  `scripts/check_ledger.py` exists precisely to make that drift a build failure.
- **Consequences:** Ten further defects were found but not counted among the seven; they are
  recorded as `residual_candidates` with confidence and evidence-quality ratings, and the log states
  plainly that the author's intended seven may not be exactly this seven. P16, P38 and P56 re-check
  that nothing regressed.
- **Date:** 2026-10-01
- **Status:** Accepted

## ADR-012 — Tool unlock progression vs challenge tool lists
- **Context:** Source B4.4 unlocks tools after challenges, while earlier challenge lists already expect them.
- **Options considered:** Enforce unlocks always; ignore unlocks; configurable
- **Selected option:** Manifest supports `unlock_after`; default challenge runs enable all tools; `--progression` mode demonstrates unlocks
- **Reason:** Satisfies dynamic-registry requirement without blocking challenges
- **Trade-offs:** Two run modes
- **Consequences:** Tested in P50
- **Date:** (set on acceptance)
- **Status:** Accepted

## ADR-014 — Providers are called over plain HTTP (httpx), not through provider SDKs
- **Context:** Gemini and Groq both ship Python SDKs. ARA-1 already depends on `httpx` for every
  other external call and on `respx` for cassette tests.
- **Options considered:** (a) the `google-genai` and `groq` SDKs; (b) one `httpx` client for
  everything.
- **Selected option:** (b). Each adapter builds the request body itself against the documented REST
  endpoint (`models/{model}:generateContent`, `/openai/v1/chat/completions`).
- **Reason:** One transport means one timeout model, one retry-policy injection point, one
  redaction path and one cassette mechanism across LLM and data-tool calls alike. Two more SDKs
  would add two more upgrade surfaces for no capability we use, since both requests are a handful
  of JSON fields. It also keeps ADR-010's "no unused dependencies" rule intact.
- **Trade-offs:** We own the request and response mapping, including provider quirks, and must
  track endpoint changes ourselves. Mitigated by component tests built from real recorded
  responses.
- **Consequences:** `agent/llm/http_client.py` holds the shared plumbing and the HTTP-status to
  `ara.errors` mapping; adapters override it only where a provider differs — Gemini's 404 for a
  retired model is permanent, not transient.
- **Date:** 2026-10-01
- **Status:** Accepted

## ADR-015 — News source: Tavily, not GDELT (PRD §79 deviation)
- **Context:** PRD §79 lists GDELT as "RECOMMENDED for news" and the free alternative to NewsAPI.
  P02 verified it: every request to the DOC 2.0 API from this host returned HTTP 429 with
  "Please limit requests to one every 5 seconds", including the very first request of a session,
  across five attempts spaced up to 60 s apart and two User-Agent strings.
- **Options considered:** (a) adopt GDELT as the news fallback anyway and let it fail at runtime;
  (b) adopt NewsAPI's free Developer plan; (c) make Tavily the news source and ship GDELT disabled.
- **Selected option:** (c). `config/budgets.yaml` sets `gdelt.enabled: false`, and tool T05 (P11)
  runs on Tavily plus local VADER/FinBERT, with memory as the last resort.
- **Reason:** (a) would build a fallback chain whose links are known not to work, which is the kind
  of fake resilience CLAUDE.md §0.2 forbids. (b) is licensed for development and testing only and
  delays articles by 24 hours, which disqualifies it for "current news" questions
  (`docs/API_VIABILITY.md` §9).
- **Trade-offs:** News now draws on Tavily's 1,000 credits/month, the same budget as web search, so
  news-heavy challenges compete with search. Disclosed in TD-004 and TD-011.
- **Consequences:** P11 re-tests GDELT from the runtime host before building T05; if it answers, it
  is re-enabled as a fallback with the documented 1 request / 5 s spacing enforced by the limiter.
  Either way the report discloses which source the news came from.
- **Date:** 2026-10-01
- **Status:** Accepted (revisit in P11)

## ADR-016 — Consensus estimates come from FMP; transcripts do not (resolves OQ2)
- **Context:** OQ2 asked where Challenge 2's consensus estimates should come from, and Blueprint
  §15 R2 flagged the risk that FMP's free plan excludes transcripts and consensus data.
- **Options considered:** FMP `analyst-estimates`; parsing consensus out of 8-K press releases;
  disclosing the absence of consensus data.
- **Selected option:** FMP `/stable/analyst-estimates`, verified live on 2026-10-01 to return HTTP
  200 on the free plan with `epsAvg/High/Low`, `numAnalystsEps`, `ebitAvg` and `netIncomeAvg`. In
  the same probe `/stable/earning-call-transcript` returned **HTTP 402 "Restricted Endpoint"**, so
  transcripts are *not* free.
- **Reason:** First-hand evidence beats documentation for a question this specific, and it resolves
  OQ2 without inventing a consensus figure or disclosing an absence that does not exist.
- **Trade-offs:** The estimates endpoint counts against 250 requests/day and returns at most 5 rows
  on the free plan, so consensus history is shallow (TD-013).
- **Consequences:** Challenge 2 uses FMP consensus with provenance. Tool T03
  (`earnings_transcript`) must run on its fallback chain — the SEC 8-K Exhibit 99.1 earnings release
  plus 10-Q MD&A — and label the result as not a verbatim transcript (TD-010, P10).
- **Date:** 2026-10-01
- **Status:** Accepted

## ADR-017 — ResearchState is a TypedDict of Pydantic models, with dedupe-by-id reducers
- **Context:** PRD §13 asks for "Pydantic + TypedDict reducers". LangGraph merges node outputs into a
  `TypedDict` and reads each field's merge rule from its `Annotated` metadata, but the *values* need
  validation: a node must not be able to write a half-formed evidence record or an untagged claim.
- **Options considered:** (a) one Pydantic model for the whole state; (b) a plain `TypedDict` of
  primitives; (c) a `TypedDict` whose values are Pydantic models.
- **Selected option:** (c). `ara/models/state.py` declares 39 fields (Blueprint §3's 38 rows, whose
  first row covers both `session_id` and `trace_id`), every append-only field annotated with a
  reducer.
- **Why the reducers dedupe instead of concatenating:** a LangGraph node can run more than once — the
  executor loops, the verifier retries up to twice, and a resumed checkpoint replays the last
  superstep. With `operator.add`, a replay appends the same evidence twice and every downstream count
  is then wrong: AB-1 sees inflated tool calls, triangulation counts one figure as two independent
  sources, and the bibliography cites the same document twice. `append_unique_by_id` keeps the first
  occurrence, which makes replay idempotent.
- **Trade-offs:** The reducers must know how each model spells its identity, held as the `ID_FIELDS`
  tuple. Status mappings (`step_status`, `circuit_state`, `coverage`) deliberately use last-write-wins
  instead, because they describe the present rather than accumulate.
- **Consequences:** `ara` still depends on nothing (Blueprint §13): the reducers are plain functions
  and the annotations are plain `typing`, so LangGraph reads them in P25 without `ara` importing it.
  One subtlety found while building this: `from __future__ import annotations` turns the annotations
  into strings, so the reducers are invisible to `__annotations__` and would have been **silently
  ignored by LangGraph**. `state.py` resolves them with `get_type_hints(..., include_extras=True)`,
  and a test asserts each field's reducer.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-018 — Tracing uses contextvars for parent linkage, with one JSONL file per trace
- **Context:** Blueprint §12 specifies a span schema with parent links, and the trace gallery (P52)
  renders a Thought → Action → Observation timeline from it. The executor fans out retrieval with
  `asyncio.gather`.
- **Options considered:** (a) pass the parent span explicitly through every call; (b) a module-level
  "current span"; (c) `contextvars.ContextVar`.
- **Selected option:** (c), with `JsonlSpanExporter` writing one append-only file per `trace_id`.
- **Reason:** A module-level variable is wrong under concurrency in the worst way: every span still
  gets *a* parent, just not the right one, so the tree looks valid and the error is invisible in the
  output. A `ContextVar` is copied into each task at creation, so a branch inherits the parent that
  was current when it was spawned and cannot see its siblings' mutations. Passing the parent
  explicitly would work but would thread a tracing argument through every function signature in the
  agent.
- **Trade-offs:** `contextvars` needs care at thread boundaries; everything in ARA-1 that fans out
  does so with asyncio, where the semantics are exactly what is wanted. One file per trace means many
  small files, which suits the gallery (load one run without scanning everything) and survives a
  crash with the spans already completed.
- **Consequences:** A span that raises still closes and is exported with `status="error"` and a
  redacted message, because a trace that drops its failures is useless as AB-2 evidence. Writes take a
  lock, since spans close from several tasks and interleaved partial lines would corrupt the file.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-019 — Redaction matches key *tokens*, not raw substrings
- **Context:** SEC-001 requires that no secret reaches a log or a trace. The obvious implementation is
  a substring match over key names: `*key*`, `*token*`, `*secret*`, `authorization` (Blueprint §12).
- **Options considered:** (a) raw substring match; (b) tokenised match; (c) an explicit allowlist of
  sensitive key names.
- **Selected option:** (b). `ara/logging.py::is_sensitive_key` splits a key on separators and
  camelCase boundaries and compares the resulting words against a sensitive-word set, plus a short
  list of concatenated forms such as `apikey` that have nothing to tokenise on.
- **Reason:** A raw substring rule redacts `monkey`, `keywords`, `turkey` and `keyboard`. That is not
  a cosmetic problem: a search tool's `keywords` field is real research data, and silently replacing
  it with `***REDACTED***` would remove evidence from a report and look like a tool failure. The
  project's own test suite caught this — the test asserting ordinary keys pass through failed on the
  word `monkey`. An allowlist (c) was rejected because it fails open: a provider field nobody
  anticipated would leak.
- **Trade-offs:** Slightly more code than a single regex, and a genuinely novel credential key whose
  name shares no token with the set would not be caught by rule 1. Rule 2 covers that case: every
  secret loaded from the environment is registered and masked **by value**, including as a substring,
  which is how keys actually escape — inside a URL query string, a reproduction command or a
  provider's echoed error.
- **Consequences:** Both mechanisms walk nested dicts, lists, tuples, sets and Pydantic models to a
  bounded depth, so a self-referential payload cannot hang the logger. Tests plant a canary secret in
  each of those shapes.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-020 — One definition of TokenUsage, in `ara`
- **Context:** P02 defined `TokenUsage` in `agent/llm/base.py`. P04 needs the same type in the budget
  governor and the evaluator, neither of which should import the LLM layer (Blueprint §13 puts `ara`
  at the bottom).
- **Options considered:** (a) a second definition in `ara`; (b) move it to `ara` and re-export from
  the LLM layer.
- **Selected option:** (b). `ara/usage.py` owns `TokenUsage`; `agent/llm/base.py` imports and
  re-exports it, so provider code and its tests read unchanged.
- **Reason:** CLAUDE.md §2 forbids duplicated logic, and two copies of a token-accounting type would
  drift exactly where it matters: `reasoning_tokens` exists because Groq's gpt-oss models bill
  thinking tokens against the 8,000 TPM free-tier ceiling, and a governor using a copy without that
  field would overrun the limit while believing it had headroom.
- **Trade-offs:** None material; the re-export keeps the import site natural.
- **Consequences:** `ara/usage.py` also holds `UsageLedger` for per-node and per-model accumulation,
  which feeds AB-5 and the token-usage analysis deliverable.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-021 — The tool pipeline is ordered by cost of refusal, and the cache sits ahead of the breaker
- **Context:** PRD §21 fixes the pipeline as validate → cache → circuit → budget → rate limit →
  timeout → execute → validate output → ToolResult → span. The order is given, but not its rationale,
  and two placements are counter-intuitive enough to be "corrected" by a later maintainer.
- **Options considered:** (a) implement the order as given without recording why; (b) consult the
  breaker *before* the cache, on the grounds that a tool with an open circuit should be refused
  outright; (c) count the run's logical call before checking the provider quota, so every intended
  call appears in the budget.
- **Selected option:** (a) as specified, with the reasoning recorded in `tools/executor.py` and
  `docs/tool_registry.md` §2, and with two finer orderings fixed deliberately: the quota is checked
  **before** the logical call is counted, and provider consumption is recorded in **both** the
  success and the failure path.
- **Reason:** each step is placed where the step before it is cheaper or more final. A cache hit
  spends neither quota nor an attempt, so refusing a free, already-fetched answer because the live
  source is down (option b) would be the opposite of resilience — and it is exactly the case
  stale-if-error exists to serve. Option (c) would charge a call that never reached a provider
  against the run's research budget, making a spent free tier look like an over-ambitious plan.
  Recording consumption on failure is required because a 429 already moved the provider's counter.
- **Trade-offs:** A tool whose circuit is open still incurs a cache lookup (a local SQLite read,
  microseconds). A call refused by the quota is invisible to the call-budget metrics, so AB-1 counts
  *attempted work*, not *intended work*.
- **Consequences:** `tests/unit/test_tool_executor.py` asserts the orderings directly
  (`test_a_cache_hit_does_not_consult_the_breaker_or_spend_quota`,
  `test_a_quota_refusal_does_not_spend_the_runs_logical_call_budget`,
  `test_a_failed_attempt_is_still_billed_to_the_provider`), so a reordering fails a test with a name
  that explains itself.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-022 — Four provider envelopes are published, because the source's "one spec" claim is false
- **Context:** Source A2.4 describes the OpenAI function-calling specification as "also used by
  Anthropic's Claude tool use" (ERROR_LOG R4). PRD §18 asks for OpenAI-function format, Anthropic
  `input_schema` and LangChain `StructuredTool`.
- **Options considered:** (a) publish one envelope and adapt at the call site; (b) publish the three
  PRD names; (c) publish four — both OpenAI-family shapes, Anthropic, and LangChain.
- **Selected option:** (c). Verified first-hand on 2026-10-02 against the providers' own
  documentation: OpenAI **Chat Completions** (and therefore Groq, the provider ARA-1 actually calls)
  nests the definition under `function`; OpenAI **Responses** flattens the same fields; Anthropic
  Messages uses `input_schema` and no `type`. The inner JSON Schema is shared in all three.
- **Reason:** "OpenAI-function format" is ambiguous between two live shapes, and the nesting is the
  single commonest cause of a `400` when porting a tool definition between them. Publishing one and
  adapting at the call site (option a) would put provider-specific knowledge in every caller.
  CLAUDE.md §0.4 forbade taking the source's claim on trust, and checking it is what surfaced the
  second shape.
- **Trade-offs:** One more envelope to keep tested. Mitigated by generating all of them from one
  Pydantic model through `ara.schema.strict_json_schema`, so there is one schema and four wrappers,
  and by validating every published schema against the JSON-Schema meta-schema in the test suite.
- **Consequences:** `tools/adapters.py` holds a dispatch table that the tests iterate, so a new
  envelope cannot be added without the meta-schema and strictness tests seeing it. R4's ledger entry
  gains the dated re-verification and the previously unrecorded OpenAI two-shape finding.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-023 — Operational metadata is resolved from class defaults + manifest, and nothing reads the class
- **Context:** Source B4.4 requires capabilities to unlock "without code changes" (FR-008). A tool
  naturally declares its provider, timeouts and fallbacks in Python, next to the code that uses them.
- **Options considered:** (a) class attributes only, with the manifest controlling `enabled` alone;
  (b) manifest only, with no code defaults, so every tool needs a complete entry before it can run;
  (c) class defaults resolved against manifest overrides into a frozen `ToolSpec`, with the pipeline
  reading only the spec.
- **Selected option:** (c). `ToolRegistry._resolve` merges the two; `None` in the manifest means
  "keep the code default", never "clear it"; `reload_manifest()` re-resolves every spec and reports
  which ones changed.
- **Reason:** Option (a) would make the unlock claim false for everything except enablement —
  retuning a timeout or a fallback order would still need a release. Option (b) makes a tool
  unrunnable until someone writes a complete entry, which turns a missing config line into an outage.
  Option (c) keeps the declaration next to the code *and* makes every field overridable, and the
  indirection is what makes the FR-008 claim checkable: the tests edit YAML and assert behaviour
  changed without touching a Python attribute.
- **Trade-offs:** Two places to look when explaining why a tool behaved as it did. `ToolSpec` is
  frozen and re-resolved wholesale rather than mutated, so a stale reference is a stale snapshot —
  callers must read `registry.spec(name)` per call rather than caching it.
- **Consequences:** A failed manifest load leaves the previous manifest in force, so a bad edit
  cannot silently un-configure a working run. `description` is overridable too, because tool
  descriptions are prompt engineering (Blueprint §6) and retuning one is a config change.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-024 — Cassettes are respx-based and live under `tests/`, not vcrpy and not in production
- **Context:** PRD §69-§70 need offline replay of real integrations, and the prompt allows "vcrpy or
  respx-based". Separately, something has to decide whether the engine is production code.
- **Options considered:** (a) vcrpy, the conventional choice; (b) respx, already a dev dependency;
  (c) put the engine in `ara/` so a challenge runner could replay from a script.
- **Selected option:** (b) for the library and `tests/cassettes/` for the location.
- **Reason:** every client in this project is an `httpx.AsyncClient` (ADR-014) and respx intercepts at
  the httpx transport layer, where vcrpy's httpx support is a shim over a library built for
  `requests`/`urllib3`; adopting vcrpy would have added a dependency to get a worse fit, and respx was
  already in use by the P02 adapter tests. The location follows CLAUDE.md §0.2: a replayed response
  must not be reachable from a production code path, or a run could report a cassette as live data.
  PRD §70's offline challenge replay happens in `tests/e2e/`, so test-only is sufficient.
- **Trade-offs:** record/replay is ~200 lines we own rather than a library's. That cost buys exact
  control over scrubbing and matching, which is where the safety property lives. If a *script* ever
  needs cassette replay, the engine is promoted deliberately at that point rather than pre-emptively.
- **Consequences:** matching is on method + scrubbed URL in recorded order; a miss is a loud error,
  never a passthrough. The record path's network leg is only covered by a `live` test (TD-026).
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-025 — An injected fault is a distinct span kind, and is always a failure
- **Context:** PRD §73 wants injected faults logged to the trace as `injected_fault`, and the P06
  acceptance criterion is that they are distinguishable from real failures. Blueprint §12 fixes a
  closed list of span kinds, which does not include one.
- **Options considered:** (a) reuse `attempt`/`tool_call` and mark it with an attribute; (b) match on
  a marker string in the error message; (c) add `SpanKind.INJECTED_FAULT`.
- **Selected option:** (c), plus the `[INJECTED FAULT]` message marker as a secondary signal.
- **Reason:** a distinct kind lets a reader *filter* a trace rather than scan it, and an attribute on
  a shared kind is easy to drop in a refactor without any test noticing. Option (b) alone is the worst
  of these: a message is prose, and matching production behaviour against prose is how a rename
  silently breaks an analysis. Blueprint §12's list enumerates the kinds a *production* run emits, so
  an injected fault being absent from it is expected rather than a conflict.
- **Trade-offs:** a documented deviation from Blueprint §12, and one more enum member and schema
  re-export. The message marker is retained because a `ToolResult` can travel away from its span.
- **Consequences:** also decided here: **every** fault kind is a failure. There is deliberately no
  "wrong value" kind, because injecting fabricated financial data is what CLAUDE.md §0.2 forbids and a
  report built on it would be indistinguishable from a real one. `empty_result` and `stale_data` are
  therefore modelled as *quality* failures, and a test asserts for all seven kinds that no `data` and
  no `provenance` come back. `AttemptOutcome.DATA_QUALITY` was added for those two, because recording
  them as `MALFORMED` would make a source that is merely empty look like one that is broken.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-026 — `get_logger` returns a lazy proxy, so module-scope loggers honour later configuration
- **Context:** P04 implemented `ara.logging.get_logger` as `structlog.get_logger().bind(component=…)`.
  P06 added the first production module to hold a module-scope logger
  (`agent/fault_injection.py`), and its warnings did not appear in the configured stream.
- **Options considered:** (a) require every call site to fetch its logger inside the function;
  (b) return a lazy proxy from `get_logger` so binding happens at first use.
- **Selected option:** (b).
- **Reason:** `.bind()` on structlog's lazy proxy materialises the configuration *at bind time*. A
  logger created during import — the natural place for one — therefore froze whatever configuration
  existed before `configure_logging` ran, wrote unstructured output to stderr, and **bypassed the
  redaction processor entirely**. That last part makes this a secrets-hygiene defect (SEC-001) rather
  than a formatting one. Option (a) would work but puts the burden on every future call site and fails
  silently when forgotten, which is the same failure mode one layer up.
- **Trade-offs:** the returned object is a `BoundLoggerLazyProxy` rather than a `BoundLogger`; it
  quacks identically and the annotation is kept for callers. Binding cost moves to first use, which is
  immaterial.
- **Consequences:** `test_a_module_scope_logger_honours_configuration_set_after_import` plants a canary
  secret and asserts both that the line reaches the configured stream and that the canary does not.
  Every module from P06 onward can safely hold a module-level logger.
- **Date:** 2026-10-02
- **Status:** Accepted

## ADR-027 - Filings are parsed with the standard library, by formatting, with the evidence deciding
- **Context:** A 10-K is megabytes of inline-XBRL HTML whose structure is formatting, not tags: risk
  factor headlines are ordinary divs that happen to be bold. Real filings (five 10-Ks, an older 10-K,
  a 10-Q checked on 2026-10-04) disagree: Microsoft prints a bare "Item 1A" running header on every
  page; Palantir repeats a bold "Table of Contents" link; NVIDIA answers Item 8 with a pointer and
  prints the statements under Item 15; Microsoft prints some headlines as a bold lead-in sentence.
- **Options considered:** (a) BeautifulSoup/lxml with a CSS-selector parser; (b) an LLM to segment the
  filing; (c) stdlib `html.parser` producing text blocks with an emphasis fraction, then rules whose
  choices are made by measured evidence (longest governed span, canonical order, title anchoring).
- **Selected option:** (c).
- **Reason:** no new dependency is needed (CLAUDE.md section 2); parsing is deterministic, so a
  citation's `char_span` can be re-verified by re-parsing; an LLM would make a Tier-1 source's
  *boundaries* non-reproducible. The heuristics were each added because a real filing broke the
  previous version, and each is pinned by a synthetic test naming the filing that motivated it.
- **Trade-offs:** heuristic, not a grammar. A filing styled only by CSS classes cannot be split into
  risk factors; the tool then returns the section whole with `split_method: "none"` and says so
  (TD-032). `html.parser` is slower than lxml (a 9 MB filing parses in about 1 s here, in a thread).
- **Consequences:** `PARSER_VERSION` is returned with every span and must be bumped with any change to
  the extracted text.
- **Date:** 2026-10-04
- **Status:** Accepted

## ADR-028 - T01 is a small family of modules, not one file
- **Context:** The prompt names `tools/sec_edgar.py`; the work (client, parser, sections, XBRL,
  models) is about 2,000 lines against CLAUDE.md's 400-line guideline (600 hard).
- **Options considered:** (a) one file; (b) a `tools/sec/` sub-package; (c) sibling modules prefixed
  `sec_` in `tools/`.
- **Selected option:** (c): `sec_edgar` (tool), `sec_client`, `sec_index`, `sec_html`, `sec_sections`,
  `sec_select`, `sec_xbrl`, `sec_models`.
- **Reason:** keeps Blueprint section 13's flat `tools/` layout and the named entry point, adds no
  package the blueprint does not document, and each module has one reason to change; the pure ones
  have no network.
- **Trade-offs:** eight files for one tool; the `sec_` prefix is the grouping.
- **Date:** 2026-10-04
- **Status:** Accepted

## ADR-029 - "year" means the period's year for 10-K/10-Q and the filing year otherwise
- **Context:** A December-year-end 10-K is filed the following February; a January year-end
  (NVIDIA, period ending 2026-01-25) is "fiscal 2026". The source's schema says only `year?`.
- **Selected option:** period-of-report year for 10-K/10-Q (falling back to filing year if EDGAR gives
  no period); filing year for 8-K and DEF 14A. Both dates are always returned, and alternatives are
  listed.
- **Reason:** it matches how analysts name a report and keeps `year=2025` meaning one 10-K. Where
  several filings share a year (10-Qs, 8-Ks) the newest is returned with the rest in
  `other_filings`, selectable by `accession`.
- **Trade-offs:** an unusual 52/53-week year ending in early January can be labelled by the next
  year; disclosed by returning `period_of_report`. XBRL `DocumentFiscalYearFocus` would be exact
  (TD-034).
- **Date:** 2026-10-04
- **Status:** Accepted

## ADR-030 - Sections are paged by chunk, not truncated
- **Context:** Tesla's risk factors are 83 k characters and Palantir's 297 k; a response budget is
  needed, but a silently truncated list would make 24 of Tesla's 40 risk factors unreachable.
- **Selected option:** every section is cut into citable chunks (one per risk factor; otherwise
  paragraph-aligned windows of about 6,000 characters), a `max_chars` budget keeps whole chunks, and
  `next_chunk_offset` says where to resume. The first chunk is always returned.
- **Reason:** completeness is reachable and stated (`truncated`, `omitted_chunks`), and each chunk is
  a separately citable span. The filing is parsed once per accession and held (4 documents)
  in-process, so paging costs no further download.
- **Trade-offs:** a caller must loop to read a long section; P15's semantic chunking is separate.
- **Date:** 2026-10-04
- **Status:** Accepted

## ADR-031 - Recording captures at the httpx transport; cassettes are composed
- **Context:** The first recording session produced empty cassettes. respx `pass_through()` forwards
  a request but yields a call with no response, so P06's recorder (its `call.has_response` guard)
  captured nothing; its only test was live-marked and skipped.
- **Selected option:** `play(..., RECORD)` wraps `httpx.AsyncHTTPTransport.handle_async_request`,
  reads and captures the real response; `capture` stores the body decoded, drops
  `content-encoding`/`content-length`/`transfer-encoding`, and refuses a non-UTF-8 body rather than
  store it lossily. Offline regression tests run it against a loopback server. Fixtures are one
  cassette per scenario plus a shared `registry` (the 900 KB ticker file); tests compose them
  (`tests/component/sec_support.py::replay`). SEC bodies are stored as sent; the operator's contact
  address in recorded request headers is replaced by `sec-contact@example.invalid`.
- **Trade-offs:** 26 MB of fixtures (MSFT's 10-K alone is 9.9 MB; about 2 MB compressed in git,
  TD-033).
- **Date:** 2026-10-04
- **Status:** Accepted

## ADR-032 - Yahoo Finance via its raw endpoint, not the yfinance package
- **Context:** The prompt names yfinance as a fallback to be marked unofficial/low tier. The package
  is a synchronous scraper that depends on pandas, numpy and a browser-impersonating HTTP stack.
- **Options considered:** (a) add `yfinance`; (b) call the unauthenticated
  `fundamentals-timeseries` endpoint it wraps with `httpx`; (c) skip Yahoo.
- **Selected option:** (b), with an honest `ARA-1` User-Agent (a generic one is throttled, observed).
- **Reason:** every client here is an `httpx.AsyncClient` (ADR-014), which is what gives us the
  User-Agent, the pacing, the quota counters and the cassette recording; the package would bypass all
  four and add heavy dependencies for one JSON request. The endpoint worked unauthenticated on
  2026-10-05 (API_VIABILITY §14).
- **Trade-offs:** we own the parsing and the breakage risk of an unofficial endpoint; mitigated by a
  live early-warning test, `official=False` on every datapoint and the fallback chain.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-033 - T04 meters each provider inside its adapter, not at the executor
- **Context:** One `financial_data_api` call may touch FMP (250/day), SEC XBRL, Yahoo and Alpha
  Vantage. The executor charges one `provider` per tool call.
- **Options considered:** (a) `provider: fmp` in the manifest; (b) one tool per provider; (c) no
  executor-level provider, each adapter asks the shared governor and limiter itself.
- **Selected option:** (c): `provider: null`, `cost_requests: 0`; `ProviderGuard` checks the
  governor before each request and counts it after (including a timed-out one).
- **Reason:** (a) bills FMP for an XBRL-only call and refuses it once FMP is spent - the opposite of a
  fallback. (b) contradicts the source's single `financial_data_api` tool. (c) charges exactly when a
  request is made, with the same governor, limiter and counters.
- **Trade-offs:** the executor's quota step is inert for this tool, so the per-adapter guard is
  the only enforcement; it is tested at 100%.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-034 - One canonical form: base units, spend-is-positive, ratios as fractions, periods by end date
- **Context:** The four providers disagree about sign, scale, period end dates and labelling (all
  observed in recorded payloads).
- **Selected option:** values are exact `Decimal` in base units (`Quantity`, scale `units`, the
  displayed scale kept as `reported_scale`); `CapitalExpenditure`, `DividendsPaid` and
  `StockRepurchased` are positive when cash is spent; ratios are fractions; periods join across
  providers by end date within 7 days with the canonical end from the most trusted provider; the
  fiscal convention is inferred from exact-date providers only; a currency figure with no known
  currency is dropped and noted.
- **Reason:** each rule removes a failure that otherwise shows up as a false discrepancy or, worse, a
  silently wrong report (source A4.2 "unit confusion").
- **Trade-offs:** the fiscal label rule (year the fiscal year ends in) is wrong for retailers that
  name a year by its start; a provider's own label wins where given (TD-037).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-035 - Reconciliation is a classified report on audited thresholds
- **Context:** The prompt asks for "discrepancy % per metric/period for later synthesis".
- **Selected option:** each comparison is classified before it is measured - scale (a power of
  1,000), sign, definition-sensitive, or an ordinary difference - against the most trusted provider
  present, with the audited 1% conflict and 5% flag thresholds (PRD §35, ledger A-27). Values are
  listed, never averaged; metrics one provider lacks produce no row.
- **Reason:** a raw percentage misleads three ways (units, sign convention, definitions); classifying
  first makes the report usable by P28 without re-deriving why two numbers differ.
- **Trade-offs:** the definition-sensitive list is exactly the metrics marked non-GAAP; extending it
  means editing the metric table.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-036 - A tool may choose its cache class per call (closes TD-021)
- **Context:** An annual statement changes only on restatement; a quarterly one sooner. The manifest
  carries one class per tool and TD-021 left the caller to override per call.
- **Selected option:** `BaseTool.cache_class_for(args)`, consulted by the executor after validation;
  an explicit `cache_class` argument still wins, then the hook, then the spec.
- **Reason:** the tool knows its data's lifetimes; the caller (a graph node) should not.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-037 - The provider chain is an argument; failures are isolated, not recovered
- **Context:** ERR-002 wants fallback *members*; the chain walker is P34. Yahoo, XBRL and Alpha
  Vantage are not tool ids, so a tool-level chain cannot express them.
- **Selected option:** `providers` names the members in preference order. Every named provider is
  attempted concurrently; a failed one is reported (error class, message) while the others still
  answer; if all fail, the first one's own typed error is raised so the executor classifies a spent
  quota as a skip and an unknown ticker as data quality. A non-`AraError` is a defect and propagates.
- **Reason:** P34 can call the tool with one provider at a time, or a caller can ask for several to
  reconcile them; both use the same code. Nothing pretends to recover (CLAUDE.md §0.2).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-038 - Publisher tiers are data, matched by domain suffix, and an unlisted domain says it is a default
- **Context:** Every search result must carry a source tier (PRD §34), but the web has no registry of
  publisher reliability. Recorded searches (2026-10-05) returned 8 of 10 DuckDuckGo hits and 9 of 9
  Tavily news hits from domains no short list would contain, and four hits from `microsoft.com`, which
  is the *subject's own site* (management commentary) - something a domain table cannot know.
- **Options considered:** (a) let the model assign tiers; (b) a hard-coded dict in Python; (c) a
  validated section of `config/source_tiers.yaml`, longest domain-suffix match, with an explicit
  `basis` (`mapped` / `heuristic` / `unclassified`) on every result.
- **Selected option:** (c). Unlisted -> tier 5 (the conservative end, "unverified"), basis
  `unclassified`. Hosts beginning `investor.`/`investors.`/`ir.` -> tier 3, basis `heuristic`.
- **Reason:** tiers drive confidence (PRD §38), so they must be deterministic, reviewable and
  changeable without code (a). The basis lets a reader tell a *judgement* from a *default*, and a
  reviewer add a domain to raise it; nothing is promoted by guesswork. Suffix (not substring) matching
  stops `notreuters.com` inheriting Reuters' tier. Validation at load stops a hand-edit silently
  placing a domain in two tiers. The E2 ordering (news outranks social) is asserted by test.
- **Trade-offs:** coverage is partial and conservative: reputable outlets outside the table are tier 5
  until added, and issuer-owned sites are unknowable here (TD-045; the subject company arrives with
  T08/synthesis).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-039 - DuckDuckGo through its HTML endpoint and the stdlib; page text through `html.parser`; fetches metered as `webfetch`
- **Context:** P09 names "the DuckDuckGo library" and `httpx` + `bs4`. The `duckduckgo-search`/`ddgs`
  package wraps an unofficial endpoint and `bs4` is not a dependency (ADR-027 chose the stdlib parser
  for filings). Both would also bypass the shared client, governor, limiter and cassettes.
- **Options considered:** (a) add `ddgs` and `beautifulsoup4`; (b) call `html.duckduckgo.com/html/`
  through the shared `httpx` client and parse with `html.parser`.
- **Selected option:** (b). The adapter reads three class names and fails loudly
  (`SchemaValidationError`) when result markup is present but unparseable; a bot challenge (HTTP 202)
  is *unavailable*, not "no results". Page fetching adds one budget entry, `webfetch` (30/min, our own
  cap, robots reads included), because the targets are arbitrary hosts with no provider quota.
- **Reason:** no new dependency (CLAUDE.md §2); everything goes through the budget governor and cache
  (§0.5); a package's silent retries and fallbacks would hide exactly the failures `attempts` reports.
  Verified live 2026-10-05: ten organic results, no key, no dates.
- **Trade-offs:** the endpoint has no contract or published terms (TD-042); a layout change breaks the
  parser (caught by a live early-warning test and a fail-loud guard rather than an empty list).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-040 - An empty search is a typed error, not an empty success; the shared metering moves to `provider_http.py`
- **Context:** The prompt says "empty results -> broaden once ... then report empty". The pipeline
  demands provenance of every success, caches `data` of anything that returns (and replays it as `ok`,
  TD-031), and a chain walker needs a signal to move on. P09 also needed T04's per-provider metering a
  second time.
- **Options considered:** (a) return `status=partial` with no results; (b) return `status=error` with
  the data attached; (c) raise `DataQualityError` stating what was tried; for metering, copy T04's
  code or extract it.
- **Selected option:** (c) and extract. Found by the first end-to-end test: (a) was converted to an
  ERROR by the executor ("successful result with no provenance"), and would otherwise have been cached
  as an empty `ok`. `ProviderGuard`/`ProviderHttp` moved to `tools/provider_http.py` with a `settle`
  option (so Tavily can record credits) and a per-request `headers` option (so the bearer key never
  lives on the shared client); T04 keeps a thin subclass, and its tests were unchanged.
- **Reason:** "nothing found" has no source to cite, so it must not be dressed as a result; the error
  message carries the full account (providers, statuses, drops) within the executor's 500 characters.
- **Trade-offs:** the structured `attempts` of an empty search are in the message, not in `data`.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-041 - The default chain tries a verbatim web page before the SEC substitute; fallbacks cost configured confidence
- **Context:** Blueprint §6 T03 and the P10 prompt list the SEC 8-K/10-Q substitute first, then a
  public transcript page, then memory. The substitute is *not a transcript*: no analyst questions,
  edited prose. A verbatim transcript is strictly better evidence for Q&A and guidance, and the SEC
  documents exist for every quarter regardless.
- **Options considered:** (a) the documented order; (b) verbatim first; (c) a model chooses.
- **Selected option:** (b) as the default - `fmp, web, sec_filings, memory` - with the documented
  order one argument away (`sources=["fmp","sec_filings","web","memory"]`). The web step fires only
  for reviewed issuer pages (ADR-043), so it costs nothing for other companies. Each step has a
  penalty in the new `config/fallbacks.yaml` (PRD §52): 0.00 / 0.05 / 0.30 / 0.15.
- **Reason:** returning the weaker document first when a verbatim one is available would spend SEC
  requests to deliver less. The penalties encode only the *order* of trust; they are policy defaults,
  not measurements, and say so (TD-049).
- **Trade-offs:** a deviation from the prompt's literal order, recorded here and reversible per call.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-042 - Fiscal-calendar logic lives in `ara/fiscal.py`; `synthesis/temporal.py` is the stub interface
- **Context:** P10 wants fiscal-quarter mapping "via `synthesis/temporal.py` stub interface (full in
  P27)". The import contract (Blueprint §13) makes `tools | synthesis` independent siblings, so a tool
  cannot import `synthesis`.
- **Options considered:** (a) put the logic in `synthesis/` and let `tools` import it (breaks the
  contract); (b) duplicate it in `tools/`; (c) put the pure core in `ara/` and re-export it from
  `synthesis/temporal.py`.
- **Selected option:** (c). `ara/fiscal.py` is pure and dependency-free (SEC `fiscalYearEnd` -> month,
  naming, quarter bounds, `locate`); `synthesis/temporal.py` re-exports it (tested identical) as the
  interface P27's engine extends.
- **Reason:** keeps the contract, one implementation, and the stub the prompt asked for. T04's
  `derive_label` already holds a private copy of the same convention; P27 replaces it (TD-047).
- **Trade-offs:** the "stub" is a re-export, not a place the logic lives.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-043 - Copyright hygiene is data, issuer pages are allowlisted, and no transcript is committed
- **Context:** Transcripts are copyrighted. FMP sells them; third-party sites publish them under
  their own terms. The prompt allows recording a real transcript only if permitted, and asks to
  "store only what is permitted" and limit quotation.
- **Options considered:** (a) record and commit real transcripts; (b) scrape any site robots.txt
  allows; (c) fetch only issuer-published pages a person reviewed; test on invented text.
- **Selected option:** (c). `config/transcript_sources.yaml` holds per-source rights (store whole?
  quote limit?) and a ticker-scoped allowlist of issuer URL templates (today Microsoft's); third-party
  sites are recorded as *not cleared* with reasons. `excerpt()` enforces the quote limit with a
  citation; `storable_chunks()` yields nothing where whole storage is not allowed. The tests use
  invented text in the layouts observed on real pages; the real pages were parsed in memory only.
- **Reason:** the issuer wrote and publishes its call for investors; robots.txt is still obeyed.
  Nothing a person has not reviewed is fetched, and nothing copyrighted is redistributed.
- **Trade-offs:** coverage is one company until more are reviewed (TD-051); the 75-word limit is
  ARA-1 policy, not law; the executor's local 90-day cache still holds fetched text (TD-052).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-044 - An LLM may annotate or add guidance only with a verbatim quote it cannot fake; the wire schema is flat
- **Context:** "Guidance extractor: pure rules + LLM-assisted with span citations." A model that
  cites is a model that can fabricate a citation.
- **Options considered:** (a) trust model-reported spans; (b) rules only; (c) let the model propose
  quotes, verify each against the transcript, and compute the span ourselves.
- **Selected option:** (c). A proposal is kept only if its quote is a verbatim substring inside a
  *management* turn with every listed figure in the quote; a rules statement is annotated, never
  removed; everything else is counted and dropped. Found going live: the wire schema must carry no
  length constraints (Gemini answered HTTP 400 to `maxLength`/`maxItems` on a nested object), so the
  limits are applied after parsing; and the first test double mirrored a wrong field name, so doubles
  now return the real `ModelResult`.
- **Reason:** the worst a bad model can do is be ignored. Live, it added one verified statement the
  rules missed.
- **Trade-offs:** the model sees only the first 6,000 characters of management text (the free-tier
  token ceiling), so later guidance is rules-only, which the result notes (TD-053).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-045 - `news_sentiment` retrieves through `web_search` and declares no executor-level provider
- **Context:** the P05 manifest billed T05 at `provider: tavily`, `cost_credits: 1`, written before
  any search existed. T05 needs news articles; T02 already retrieves them, ranks them, tiers them by
  publisher and meters Tavily in credits (ADR-033, ERROR_LOG R8).
- **Options considered:** (a) T05 calls Tavily itself; (b) T05 calls `WebSearchTool` and the executor
  also charges Tavily for T05; (c) T05 calls `WebSearchTool` and charges nothing itself.
- **Selected option:** (c). `provider: null`, `cost_requests: 0` in the manifest; the one credit is
  spent by the Tavily adapter inside the search, so a call costs exactly one (pinned in
  `tests/component/test_news_sentiment_component.py`). The P05 manifest test is updated to say so.
- **Reason:** (b) bills one search twice and would exhaust the 1,000-credit pool at half speed; (a)
  duplicates T02's provider chain, tiering and date handling. Scoring is local and spends nothing.
- **Trade-offs:** T05 depends on T02's contract; the T02 chain order, not T05, decides whether an
  answer came from Tavily, and T05 reports `partial` when it did not.
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-046 - One sentiment model per call: FinBERT (lazy) with VADER as the whole-batch floor
- **Context:** "Local FinBERT (if resources allow; lazy load) with VADER fallback." FinBERT is ~440
  MB and seconds of `torch` import; VADER is instant but built on social-media text and, observed,
  scores "misses delivery targets as profit plunges" as +0.25.
- **Options considered:** (a) VADER only; (b) FinBERT only; (c) FinBERT with per-article VADER
  fallback; (d) FinBERT with a whole-batch VADER fallback and a finance lexicon over VADER.
- **Selected option:** (d). Both models are put on one signed `[-1, 1]` scale (FinBERT
  `P(pos) - P(neg)`, VADER compound) but are *not* the same quantity, so a call is scored by exactly
  one: if FinBERT cannot load or run, every article is rescored with VADER, `model_fallback` is set,
  the call is `partial` with a 0.10 penalty and a disclosure naming the reason. `settings
  .sentiment_backend` can select VADER only. A 50-word finance lexicon (`config/sentiment_lexicon.yaml`)
  repairs the observed misreadings; each entry is tested.
- **Reason:** a mean over a mix of two scales is not interpretable, and "resources allow" is only
  knowable by trying, so the load is attempted lazily and its failure is the signal.
- **Trade-offs:** the lexicon is hand-chosen and unvalidated (TD-055); a token lexicon cannot read
  phrases ("fall short of estimates" stays neutral); FinBERT's resource needs are not probed in
  advance (TD-059).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-047 - What `news_sentiment` removes, it counts and says; what it cannot judge, it flags
- **Context:** PRD error handling: few articles -> low-sample flag; non-English filtered; duplicate
  syndication. Each is a place to quietly shrink or skew the sample.
- **Selected option:** non-English is removed only when *confident* (a stop-word heuristic that
  answers `unknown` for short text, which is kept); syndicated copies collapse to the best-tier copy
  with a `syndicated_copies` count, so one wire story is one vote in the mean; articles outside the
  window are dropped; every count is in `dropped` and a disclosure. Fewer than 5 survivors sets
  `low_sample` and `partial` but still reports the statistics with their `n`; zero survivors raises
  `DataQualityError`, since an empty success has no provenance and would be cached and replayed as
  `ok`. If only undated results exist the window cannot be enforced; the call says so
  (`lookback_enforced: false`) and keeps undated articles out of the trend rather than dating them.
  A page that cannot be read is scored on its excerpt or headline, labelled, not dropped.
  Model summaries are kept only with a verbatim quote and supported numbers (the ADR-044 rule).
- **Reason:** a sentiment figure is easy to move by deleting inconvenient articles; every deletion is
  therefore visible, and the thresholds are data in one place.
- **Trade-offs:** the thresholds (5 articles, Jaccard 0.8, flat band 0.10, two per trend half) are
  policy defaults, not measurements (TD-060).
- **Date:** 2026-10-05
- **Status:** Accepted

## ADR-048 - `company_profile` cross-checks SEC against FMP, dates every value, and never settles a disagreement
- **Context:** the prompt asks for cross-verified fields, an origin and as-of date on all of them, and
  "return both with provenance" where sources disagree. SEC (tier 1) carries identity and filings but
  no market data; FMP (tier 2) carries market data and a free `key-executives` list; neither is a
  complete or current officer list, and they disagree for real (Apple's proxy of 2026-01-08 names
  Tim Cook CEO, FMP on 2026-10-06 names John Ternus).
- **Options considered:** (a) prefer one source per field and drop the other; (b) merge officer lists
  into one; (c) return each source's records with their own origin and flag the disagreement.
- **Selected option:** (c). Identity is SEC's and market facts FMP's; where both state one fact the
  SEC value is the field and the difference is a `Conflict` carrying both sides. Executives are
  returned **per person per source**; conflicts are detected on people (surname + initial, nicknames
  mapped) and five core roles, never on title strings, and silence about a role is not disagreement.
  Every value is a `Sourced` pair so a field without an origin is unrepresentable; an undated FMP
  value is dated by retrieval and says so. FMP is used only if its CIK (or, with none, its legal
  name) matches SEC's for the ticker. The executor-level provider is unset: FMP's four requests are
  metered by the adapter and SEC by its client (ADR-033).
- **Reason:** an officer list is a claim about a date; collapsing two dated claims into one would
  hide exactly the change a reader needs to know about. The 8-K Item 5.02 filings made after the
  earlier source are linked, not parsed, because *which* source is right is a judgement the tool
  cannot make from structured data.
- **Trade-offs:** a profile is larger (two executive records for one CEO); officer parsing covers two
  layouts (TD-062); heuristics and tolerances are policy defaults (TD-064).
- **Date:** 2026-10-06
- **Status:** Accepted

## ADR-049 - Listing status comes from SEC's filing index; a ticker SEC does not list is not found
- **Context:** FR-009 needs a new-IPO path and a private-company path. SEC's ticker file lags a
  listing, so a very new company, a private one and a typo are indistinguishable from the registry.
- **Selected option:** the registry is the entity guard: a ticker it does not list is
  `EntityNotFoundError` (naming all four possibilities, guessing none) and FMP is never asked. For a
  listed company, `recent_ipo` means the first SEC filing is under 365 days old, or there is no
  annual report (10-K, 10-K405, 20-F, 40-F) and a 424B4/8-A12B exists. The first filing can be a
  confidential draft registration (ACCV's, 2026-06-30, preceded its listing by 97 days), so the
  earliest 424B4/8-A12B is reported beside it and the reasons say so. First filing date uses the
  index's archive `filingFrom` dates, so it is correct without downloading older index pages.
- **Reason:** verified on a real IPO (ACCV, priced 2026-10-01): no 10-K, a DRS, an 8-A12B, and FMP
  answering its profile but HTTP 402 on three endpoints. The profile is `partial` and says which
  fields are absent and why.
- **Trade-offs:** the 365-day threshold is a policy default (TD-065); no FMP fallback for a listing
  too new for SEC's file.
- **Date:** 2026-10-06
- **Status:** Accepted

## ADR-050 - `peer_comparison` composes T08, T04 and T01, and scores peers on SEC's SIC; it does not enumerate by SIC
- **Context:** the prompt asks for peers chosen by "SIC code + market-cap proximity + LLM-suggested peers validated against SEC list", with a recorded rationale and a user override. Probed 2026-10-06: SEC's SIC browse returns corrupted entries; building a SIC index from every filer's submissions is ~10,000 requests; FMP's `company-screener` and `batch-quote-short` are HTTP 402 on the free plan; FMP's `stock-peers` and `market-capitalization-batch` are free (the batch only for a few large symbols, the peer list carrying a `mktCap` for all).
- **Options considered:** (a) build and cache a SIC universe; (b) take FMP's peer list as the answer; (c) treat FMP's list, model suggestions and caller-named peers as *candidates*, read each one's SIC from SEC, and score.
- **Selected option:** (c). A caller-named set overrides selection and is never filtered (but a different industry is noted). Candidates in a different SIC major group are not selected. Score = 0.6 x SIC match + 0.4 x size proximity, with **no size evidence counted as zero proximity** (found live: dropping the term let three unsized matches beat a sized one). A model's suggestion is accepted only if SEC lists the ticker *and* its name agrees. The selection record keeps every candidate with its evidence and verdict. The executor-level provider is unset: T08, T04 and T01 meter their own providers and the adapter meters FMP's two (ADR-033).
- **Reason:** SIC is the only industry fact SEC states, so it is what scores; FMP's list is a black box and must not be the answer; a model's list is a hypothesis SEC can check.
- **Trade-offs:** peers are only as good as the candidate sources (TD-070); all weights, spans and thresholds are policy defaults (TD-067); FMP's free plan serves few mid-cap companies, so their figures come from SEC XBRL (TD-071).
- **Date:** 2026-10-06
- **Status:** Accepted

## ADR-051 - Fiscal misalignment is flagged with its gap in days and never adjusted; derived metrics wait for the calculation engine
- **Context:** a matrix of "latest fiscal year" across June, September and December year ends compares different twelve-month spans (Microsoft FY2026 ends 181 days after Alphabet's FY2025 and 276 after Apple's). The prompt asks for "adjustments or flags". Calendarising needs quarterly data and arithmetic; growth rates and margins are PRD section 42's calculation engine (P14), which does not exist yet.
- **Selected option:** flag, do not adjust. Each company's period end and its distance from the subject's are published; more than 45 days apart makes the matrix `misaligned` with a note naming each company and saying no calendarisation was applied. Derived metrics are *skipped with the dependency named* (`skipped_metrics`, `depends_on: calculation_engine`, status `partial`) rather than computed here; `tools/peer_derived.py` defines the two operations (`growth`, `ratio`) an engine must provide, so wiring P14 in is passing it.
- **Reason:** a second implementation of "growth" in a second tool is how two reports come to disagree about one number; a flag stops a reader comparing unlike periods without ARA-1 inventing a calendarised figure.
- **Trade-offs:** the matrix is less convenient than an adjusted one; the contract is mine, so P14 may need an adapter (TD-069); ranking is also done here although PRD section 42 lists "peer rankings" under the engine.
- **Date:** 2026-10-06
- **Status:** Accepted

## ADR-052 - Segment comparison is configured, parsed from the 10-K's own table, and carries its comparability on every cell
- **Context:** Challenge 4 compares AWS, Azure and Google Cloud, but Azure is not a reported segment, companies draw segment boundaries differently, and SEC's structured data (`companyfacts`) carries no segment-dimension values.
- **Selected option:** `config/peer_segments.yaml` maps each company to the disclosed segment that stands in, how its table is laid out, which labels to read, its comparability (`reported_segment` or `proxy`) and its caveats. The figures are read from the segment note T01 returns (header-then-rows or heading-then-rows layouts, years from the table's own header, unit from "in millions"). A proxy member's cells carry `comparability: "proxy"` and the caveat; `like_for_like` is false whenever any member is a proxy or unavailable; the caveats are rendered per member and for the group; market share is a disclosed absence.
- **Reason:** comparability is the whole point of the methodology note the challenge requires, so it travels with the number instead of living in a footnote. A layout the parser does not know fails for that member with what was not found; the others are still compared.
- **Trade-offs:** two layouts from three companies' filings (TD-068); the mapping is reviewed data that must be extended per company; Microsoft's Azure growth percentage (in MD&A) is not extracted.
- **Date:** 2026-10-06
- **Status:** Accepted

## ADR-053 - One deterministic engine: Decimal in a trapped context, results as fractions, failure as `CalcError`
- **Context:** PRD section 42 forbids language-model arithmetic; T09 already needs growth and ratio, T04 owes derived figures, and the verifier (P31) must recompute numbers. A second implementation anywhere is how two reports disagree about one figure.
- **Options considered:** (a) float arithmetic; (b) `Decimal` with the default context; (c) `Decimal` in a 34-digit context with `InvalidOperation`, `DivisionByZero` and `Overflow` trapped; (d) a symbolic/units library.
- **Selected option:** (c). Every formula is a function over a `Calc` working state that records steps as it computes; inputs are validated and normalised first (names, unit family, currency, scale, percent, periods, finiteness); fractions are returned as `ratio` fractions (0.125 = 12.5%) with a percentage step; quotients and powers keep 12 decimal places, sums and differences stay exact. Anything undefined raises `CalcError` (class QUALITY, never retried).
- **Reason:** exactness where floats are not (0.3 - 0.2), no silent NaN/inf, and an audit trail that is a by-product of the arithmetic rather than a second description that can drift. The context is entered per call with `localcontext`, so there is no module-level mutation.
- **Trade-offs:** a negative growth base, zero interest expense, zero denominators and non-positive EPS/EBITDA/equity are errors rather than "n/a" numbers, so callers must disclose the gap; 12 places is a presentation choice; a units library would catch more but adds a dependency.
- **Consequences:** `CalcType.RATIO` added; `CalcRecord` gains `version` and per-input `input_evidence`; schemas regenerated.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-054 - Formula documentation is data, loaded and cross-checked against the registry
- **Context:** CLAUDE.md section 0.4 requires independent verification of formulas and ERROR_LOG requires the findings; the prompt requires every formula documented and tested.
- **Selected option:** `tools/formulas.yaml` holds, per formula, the formula text the record carries, a definition, inputs, guards, references and a verification record (method, date, the source-text claim where there was one). `load_formula_docs()` fails if a registered formula is undocumented, documentation names no formula, a calculation type disagrees, or documented inputs differ from the declared ones. A meta-test fails if a registered formula has no Hypothesis property test.
- **Reason:** "documented and tested" becomes an invariant. References not retrieved are labelled "named reference; not retrieved" rather than presented as evidence.
- **Trade-offs:** references are secondary web sources for several formulas (primary standards are textbooks); the YAML was generated once and is maintained by hand.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-055 - `peer_comparison` uses the engine by default through `DecimalCalculator`, on plain numbers
- **Context:** ADR-051 left derived metrics waiting for the engine and said P14 might need an adapter (TD-069).
- **Selected option:** `DecimalCalculator.compute(operation, inputs)` runs the same `growth_yoy` and `ratio` formulas and returns `None` where the tool would raise; `PeerComparisonTool.create()` wires it by default. T09 keeps its own ranking and statistics (not reconciled in P14; TD-069 narrowed).
- **Reason:** one definition of growth; T09's cells keep their own evidence (accession, URL, tier), so the adapter needs no evidence ids.
- **Trade-offs:** the adapter receives bare numbers, so unit and period checks stay with T09's comparability logic (TD-075); two component tests that asserted "skipped, engine does not exist" now assert computed cells re-derived independently.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-056 - Semantic memory: records in Chroma, statements in SQLite, a protocol between `tools` and `memory`
- **Context:** PRD §24/§28 want verified findings persisted and recalled by metadata then similarity, and statements kept as JSON retrieved by metadata. Blueprint §13 makes `tools` and `memory` independent layers, but T06/T07 are tools over a memory service.
- **Options considered:** (a) tools import `memory`; (b) a protocol and shared models in `ara`, implementation injected; (c) tools talk to Chroma directly.
- **Selected option:** (b). `ara/models/recall.py` and `ara/memory_api.py` carry the contract; `memory.semantic.SemanticMemory` implements it. Prose chunks go to a Chroma collection bound to its embedder; statement periods to a small SQLite table (`memory/structured_store.py`), because embedding a table of figures retrieves by topic and not by which figures. A record is stored as content + filter columns + full record JSON.
- **Reason:** keeps the import contract intact (lint-imports) with no allowlist; makes the memory replaceable in tool tests; keeps statement recall exact.
- **Trade-offs:** two stores to keep consistent (they share one record model and the same dedupe rules); the filter exists twice (Chroma `where` and a Python predicate), kept in agreement by a test over 12 filters.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-057 - Write policy and fallback rules of semantic memory
- **Context:** PRD §24 requires dedupe by hash and cosine > 0.95, supersede on restatement, TTL and a verified flag; Blueprint T06/T07 list the fallback chains.
- **Selected option:** exact hash → supersede (explicit id, or same `chunk_key` from a different filing) → near-duplicate update (same ticker, source type and chunk type) → create. Verification is monotone. A failed write is retried once and then queued in a JSONL write-ahead log. Recall drops only non-identity filters (`ticker` and `verified_only` are never relaxed, enforced at policy load), then BM25, then a disclosed empty result; each step costs confidence from `config/fallbacks.yaml`. Expired news and web pages are withheld; other expired records are returned flagged. The similarity floor is per embedder.
- **Reason:** a restatement must not be overwritten silently nor coexist as current; one company must never answer for another; a degraded recall must say so.
- **Trade-offs:** restatement detection depends on writers supplying a stable `chunk_key`; near-duplicate "newer text wins" trusts the source date; cosine floors separate thinly for e5 (TD-079).
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-058 - `fact_checker` verdicts: two independent origins to verify, one is never enough
- **Context:** source A4.3 says "at least one independent source", A7.1 says "at least 2" (ERROR_LOG R5); P16 requires single-source claims never to be "verified" on one non-primary source.
- **Options considered:** (a) one primary source suffices; (b) always require two origins; (c) one primary source verifies, two non-primary ones are needed.
- **Selected option:** (b), the stricter reading of R5. `verified` needs `min_independent_origins` (2) agreeing and none against; one origin gives `unverifiable_single_source` with confidence capped at 0.75 (primary) or 0.5 (other). A contradiction by one origin is capped the same way, so one aggregator cannot strongly refute a filing. Support plus contradiction is `sources_disagree`, never verified.
- **Reason:** option (a) would let a mis-extracted XBRL tag verify itself; one rule is easier to audit than a rule per tier.
- **Trade-offs:** a claim true per the audited 10-K alone reads "unverifiable" until a second origin answers; the cap (0.75) still tells the reader the single source was primary.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-059 - Independence is counted by origin, defined in `config/source_origins.yaml`
- **Context:** Blueprint §8 says aggregator mirrors must not be counted twice; the prompt asks for independence accounting through that file.
- **Options considered:** (a) every distinct tool/provider is a source; (b) collapse every aggregator into the SEC origin (they derive from it); (c) origin = originating pipeline, with relays of one pipeline sharing an id.
- **Selected option:** (c). SEC XBRL, FMP, Yahoo and Alpha Vantage are four origins; Yahoo's API and finance.yahoo.com are one. An unlisted host is its own `domain:<host>` origin. `news.yahoo.com` is not Yahoo Finance.
- **Reason:** (a) double-counts mirrors; (b) makes the acceptance case (a figure confirmed by SEC and FMP) impossible and treats each provider's own extraction as worthless, which a disagreement between them shows it is not.
- **Trade-offs:** agreement between aggregators and SEC corroborates extraction, not the accounts (TD-089); the verdict wording avoids "audited".
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-060 - The model reads the claim, deterministic validators decide what it said
- **Context:** PRD §43 puts deterministic checks first; an LLM-extracted number is the classic way a verifier launders an error.
- **Options considered:** (a) trust the model's structured output; (b) regex-only parsing; (c) model proposes, validators confirm.
- **Selected option:** (c). The figure must appear in the sentence at the stated scale (and as a percentage only if written as one); the metric must be a T04 canonical name with a compatible unit; a missing fiscal period is rejected, not defaulted; a negative sign needs a loss word; the caller's ticker overrides the model's. Qualitative judgements must quote the passage verbatim or are discarded.
- **Reason:** the failure to prevent is a model silently changing 245.1 to 281.7 or choosing the nearest period; arithmetic against the sentence catches the first and refusing to default catches the second.
- **Trade-offs:** some valid phrasings are rejected (spelled-out numbers, "calendar 2024" for a fiscal filer, TD-091); the rejection is a visible verdict.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-061 - The report AST extends `ReportSectionNode` with blocks; grounding is enforced at render
- **Context:** P17 asks for sections -> blocks (paragraph / table / chart / callout) -> statements with kind, ids and confidence. `ReportDoc`, `ReportSectionNode` and `Claim` already existed (P04) and are consumed by the verifier design.
- **Options considered:** (a) a second AST inside the tool; (b) change `ReportSectionNode`; (c) add an optional `blocks` field to `ReportSectionNode` and a lightweight `Statement`, keeping every existing field.
- **Selected option:** (c). `Statement` is separate from `Claim` (no numeric payload or period; a `claim_id` links them). Grounding is **not** a constructor validator on `Statement`, because a draft passes through the verifier with gaps by design; it is checked at render, which is the last gate before a reader, and the renderer raises listing every violation.
- **Reason:** extends the interface without breaking callers; one AST; a draft can still be represented and verified, but cannot be shipped ungrounded.
- **Trade-offs:** an ungrounded `Statement` can exist in memory; the guarantee lives in the renderer and its tests, not the type.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-062 - Sections about the run are written by the renderer; markers are the evidence ids; gaps are disclosed
- **Context:** Data Limitations, Sources and Confidence & Verification Notes state facts about the run, and a model writing them could reassure falsely. The prompt also requires stable citation numbering and "Not completed" for a missing section.
- **Selected option:** The three sections are generated from degradation notes, verification results, the citations actually used and what length control dropped; a caller who supplies them is refused. Inline markers are the evidence ids (`E12` is `[E12]`), so they never renumber when blocks move or are dropped; the bibliography lists only what is cited, sorted numerically. A required section without content renders from its `DegradationNote` (or states that no reason was recorded); an optional one is absent. With no verification results the report says every statement is an unverified draft.
- **Reason:** the evidence id already is the stable handle (PRD §45); nothing in these sections can be more favourable than the record.
- **Trade-offs:** markers are not consecutive (`[E1]`, `[E7]`), which reads less tidily than 1, 2, 3 but cannot drift from the evidence store.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-063 - Length control drops low-priority blocks only; charts are deterministic; `DocType.REPORT`
- **Context:** Page targets must be met without cutting what matters, and CS-4/CO-1 reward a report that is complete and of the right length.
- **Selected option:** Every block has a priority 1-5. While over the template's page maximum (words / 500), the lowest-priority, latest block of priority 4-5 is dropped and the report re-rendered; priorities 1-3 and a section's last block are never dropped; each drop is disclosed. Charts are drawn on matplotlib's `Figure` (no pyplot state), fixed style, no embedded version or timestamp, and named by a hash of the spec, so rendering is idempotent and a dropped chart is never drawn. `DocType.REPORT` (exempt from the URL/accession rule, like calculations) types the tool's provenance.
- **Reason:** the alternative of truncating prose would cut mid-claim; deterministic charts allow golden-file tests and cache-free re-rendering.
- **Trade-offs:** a report of only essential blocks can stay over length (it is warned, not cut); byte-identical PNGs hold for a given matplotlib version, not across versions.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-064 - Token estimation is a disclosed heuristic, not tiktoken
- **Context:** the prompt allows "tiktoken or provider counts; fallback heuristic disclosed". ARA-1 routes to Groq (gpt-oss, qwen) and Gemini; no one tokenizer matches them, and `tiktoken` fetches its vocabulary over the network on first use, which the offline test policy forbids.
- **Options considered:** (a) tiktoken with a bundled vocabulary; (b) each provider's own count endpoint per call; (c) a characters-per-token heuristic, calibrated from the usage providers already report.
- **Selected option:** (c). `HeuristicCounter` (3.5 chars per token, below prose's ~4 because financial text is dense) is the default and is named on every `ContextPrompt`; `CalibratedCounter` learns from `(chars, provider tokens)` pairs and never falls below 80 % of the heuristic. The counter is a protocol, so (a) or (b) can replace it.
- **Reason:** no new dependency or network use; an error towards over-counting only costs context, an error the other way costs a rejected request.
- **Trade-offs:** unmeasured against the providers (TD-098).
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-065 - Summaries are verified, and the only loss is a recorded eviction
- **Context:** Blueprint §7: "never summarize away numbers without evidence IDs"; the prompt wants a deterministic check that a summary retains the pinned numeric facts.
- **Options considered:** (a) trust a model's summary; (b) ask the model to be careful and spot-check; (c) record every figure with its ids, accept a summary only if each reappears, and fall back to an extractive summary built from the original sentences.
- **Selected option:** (c). A `FactRef` is a figure (value in base units, percentage or not) plus the ids in its sentence; `missing_facts` requires the same value and *all* ids in one sentence. A model summary is retried once with the lost facts named, then replaced by the extractive one. Pinned findings are not summarised at all. A figure with no id is refused when a step is recorded. If even the minimal summary exceeds the budget, the oldest facts leave the prompt one at a time and are **recorded** (`omitted_facts`, snapshot) rather than silently lost.
- **Reason:** the guarantee is checkable and does not depend on model behaviour; the budget can still be honoured without hiding what was left out.
- **Trade-offs:** equal value is not equal precision (`$5.0 billion` keeps `$5 billion`); bare integers are not facts (TD-097); the extractive summary is longer than a model's.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-066 - The trigger measures history; the digest is a budgeted view
- **Context:** PRD §23 summarises at 60 % of the budget and splits tokens 40/30/20/10. If the evidence digest counted towards the trigger, ordinary evidence growth would summarise the history every step.
- **Selected option:** the **history** (query, assumptions, plan, pins, step summaries, rolling summary, tool-schema reservation) is compared with 60 % of the budget and compacted to 40 % (hysteresis). The digest takes what the history leaves of the input budget (budget less the 10 % generation reserve), split 40:30 between sources of tier <= 2 and the rest, unused room passing to the other side; with a 20 % history this is exactly the PRD split. Selection takes one source at a time so no source crowds out the others.
- **Reason:** summarisation is the tool for history; the digest is already bounded by its own selection.
- **Trade-offs:** the 20 % "prompt + tools" share is nominal (exceeding it warns and shrinks the digest); the shares are measured against the budget of one call.
- **Date:** 2026-10-07
- **Status:** Accepted

## ADR-067 - The long-term memory service is a layer over P15, and a substitute is judged by the cache's clock
- **Context:** P19 asks for `recall_for_plan`, `recall_before_call`, an incremental write, `finalize_session`, substitution counters and a contamination filter, in `memory/recall.py` with freshness "by source type (`config/ttl.yaml`)". `memory/recall.py` is already P15's `Recaller` pipeline (342 lines, imported by `SemanticMemory` and its tests), and the two lifetimes in the repo answer different questions: `config/memory.yaml` `ttl_days` is how long a *record* is current evidence; `config/ttl.yaml` is how long a tool *result* is reused.
- **Options considered:** (a) put the service into `recall.py` (over the ~400-line limit, and mixes pipeline with run semantics); (b) a new `memory/service.py` over `SemanticMemory`, with `recall.py` untouched; (c) a second freshness table in `memory.yaml`.
- **Selected option:** (b). `config/recall.yaml` maps each source type to a `ttl.yaml` cache class; a record may replace a call only if its age since it was **written** is within that lifetime, so memory never serves older data than the cache would. A source type with no mapping, or mapped by `ttl.yaml` to `null`, is not substitutable, and a mapping to an undefined class fails at load (otherwise `TtlConfig.for_class` would fall back to 24 h and silently lengthen it). Confidence for a substitute decays from the write date; confidence in plan recall decays from the document date (PRD §24). Memory stands in only for tools it can answer exactly (10-K section for a stated year, a transcript of at least 3 passages, a profile); every returned hit is re-checked in the service against ticker, source type, period, section, freshness and confidence, independent of the store's filter.
- **Reason:** one source of truth for lifetimes; the substitution rule is the cache's rule; the filter is not the only defence against cross-company contamination.
- **Trade-offs:** the prompt's file name (`memory/recall.py`) is not followed; `financial_data_api`, `web_search` and `news_sentiment` are never substituted; a transcript answered from 3 stored passages is not the whole document and is disclosed as such.
- **Date:** 2026-10-08
- **Status:** Accepted

## ADR-068 - AB-4 counts calls avoided, over calls made
- **Context:** AB-4 is "memory hits / total external API calls" (PRD §62; ERROR_LOG E1 fixed the operator). A "hit" can mean a record returned, a passage used, or a call replaced; the denominator can include or exclude the avoided calls.
- **Options considered:** (a) records returned / calls made (a store that returns 8 passages scores 8x); (b) records used in the report / calls made; (c) external calls replaced by memory / external calls made.
- **Selected option:** (c), counted once per call replaced however many passages answered it, when the substitution is handed out (`decline()` takes it back if the call is made anyway); the denominator is the calls actually made, fed by the executor. `None` when no call was made. The distinct records used are kept beside it for the audit trail.
- **Reason:** the metric then measures what the project cares about - quota not spent - and cannot be raised by returning more passages. A hit that was merely shown to the planner is not a hit.
- **Trade-offs:** if the specification meant "total calls the plan needed" (made plus avoided) the ratio differs; the snapshot carries both counts so either can be recomputed. Evaluation (P37+) owns the final definition.
- **Date:** 2026-10-08
- **Status:** Accepted

## ADR-069 - Episodic lessons are rules over the trace, recomputed from stored episodes
- **Context:** PRD §25 wants "evidence-backed lessons only"; the prompt allows optional LLM phrasing "but facts must come from the trace", wants a support count and episode ids on each lesson, and compaction after N episodes into derived rules.
- **Options considered:** (a) a model reflects on each run and writes lessons; (b) incremental counters updated as episodes arrive; (c) pure rules over the stored episodes and events, re-run for the query type on every write.
- **Selected option:** (c), three rules (`avoid_first`, `prefer_early`, `raise_budget`) with thresholds in `config/episodic.yaml`. A lesson's text is a template filled with numbers the rule computed; no model is involved. Because lessons are re-derived from the stored episodes, writing the same episode twice cannot inflate support, and compaction (same rule and tool in at least 2 query types once the store holds N episodes) is rebuilt on every write, so a generalisation is withdrawn when its pattern ends. Compacted originals are flagged and hidden, never deleted. Similarity of a request to a lesson is the best supporting episode's, structural plus an optional embedding cosine.
- **Reason:** a lesson that cannot state its evidence is not usable by a planner or checkable by a reviewer; recomputation is idempotent and simple to test; the data is small (episodes, not documents).
- **Trade-offs:** `prefer_early` is co-occurrence of a tool with high quality, not a causal claim (the lesson text says "scored", not "caused"); recomputing costs O(episodes of the type) per write; the thresholds are defaults (TD-106); no model phrasing (TD-107).
- **Date:** 2026-10-08
- **Status:** Accepted

## ADR-070 - The model proposes a query reading; rules and the SEC table dispose
- **Context:** P21 wants "LLM structured output" for the query profile, ticker resolution "via SEC company-tickers file (real data), never LLM guess" (PRD §14), and one repair retry then a deterministic fallback. A model that is fluent but wrong about a company, a ticker or the kind of request would put a wrong identifier at the root of every later step.
- **Options considered:** (a) trust the model's profile after schema validation; (b) rules only, no model; (c) model proposal, with every field it can get wrong checked by a deterministic rule, and the rules alone as the fallback.
- **Selected option:** (c). Entities are validated against the real SEC table *and* the query text (a model cannot add a company the request never names, nor supply an identifier; its ticker only cross-checks the name). The type is replaced when it contradicts the entities (a comparison needs two, a company type needs one), complexity when it is more than 1 from the rule value, and ambiguity is bounded by the rule score + 0.25 so a model cannot manufacture a clarifying question or hide one. A deterministic scan adds what the model forgot. Every override is a named flag in the result.
- **Reason:** the model is good at reading a sentence and bad at being an authority on identifiers; the table is the reverse. Bounding the model's ambiguity score keeps PRD §15's ask rule (>= 0.75 *and* diverging plans) in the rules' hands. The rule path also means the whole analysis still works, and is testable, with no model at all.
- **Trade-offs:** the rule path is conservative (exact names only), so the fallback misses a bare "Palantir" or a lower-case name (TD-112); a correct but unusual model reading (e.g. a comparison of one company against its own segments) is overridden. The cue lists and weights are reviewed defaults, not measurements (TD-110).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-071 - `QueryProfile` gains four optional fields; a time-sensitive profile must carry an as-of date
- **Context:** P21 requires `requested_sections`, an "as-of requirement" for temporal sensitivity (FR-010) and a flag for unidentified entities. `QueryProfile` (P04) had none of them, and the planner and report generator (P23, P17) read the profile, not the analysis result.
- **Options considered:** (a) keep the extras in `AnalysisResult` only; (b) add optional fields to `QueryProfile`; (c) a new profile subclass.
- **Selected option:** (b): `requested_sections`, `unresolved_entities`, `temporal_signals` (all empty by default) and `as_of_date`. A validator rejects `temporal_sensitivity` without an `as_of_date`. No existing caller sets `temporal_sensitivity`, every older construction still validates, and the schemas and `docs/data_models.md` were regenerated (`export_schemas.py --check` is current). The audit trail (flags, method, resolutions) stays in `AnalysisResult`, which is not state.
- **Reason:** the planner must see an unresolved company and an as-of requirement without importing the analyzer's result type; an as-of flag with no date is exactly the unstamped claim FA-3 exists to catch.
- **Trade-offs:** the profile grows by four fields; `as_of_date` is the analysis date, not a statement about any source's freshness (P26 checks that after retrieval).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-072 - Depth scaling only reduces a configured cap, and the format/urgency factors are assumptions
- **Context:** P21 asks for "budgets by urgency/format (depth scaling)". The source fixes the SLAs (4 h / 1 h / 30 min, ledger B-16 OK) and names four formats and three stakeholders; it does not say how depth scales or which stakeholder wants which format. `budgets.yaml` already caps logical calls per report type (ADR-007).
- **Options considered:** (a) one cap per type regardless of format or urgency; (b) raise caps for demanding requests; (c) scale the type's cap *down* by a format factor and an urgency factor, with a floor.
- **Selected option:** (c). `calls = min(cap, max(6, ceil(cap x format x urgency)))`, tokens likewise from the 25,000 allowance (floor 6,000), attempts keep the 2x multiplier, the deadline is the request's own. A config check rejects any factor above 1, and a test shows a cap below the floor stays a ceiling. The stakeholder -> default-format map applies only when the caller gives no format.
- **Reason:** an urgent executive brief cannot use the call budget of a full report within its SLA, so it should degrade by design rather than at the deadline; and ADR-007's ceilings stay true.
- **Trade-offs:** the factors (1.0 / 0.6 / 0.5 / 0.5 and 1.0 / 0.75 / 0.5) and the stakeholder map are our assumptions, not the source's (TD-114); a 6-call floor may still be too many for a 30-minute SLA on free tiers - P24's executor decides what is actually affordable.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-073 - Ask only when no reading is a sensible default
- **Context:** PRD §15 says ask iff ambiguity >= 0.75 AND the interpretations diverge in tool plan, else assume; and its own worked case, "What is happening with the banks?", resolves to a default assumption set (US large-cap banks, last two quarters plus 30 days of news ...), i.e. to *assume*. The bare rule does not reproduce that: the four readings of that query (large-cap, regional, global, failures) need different entities and, for the last, different tools, so they diverge, and ambiguity is 1.0.
- **Options considered:** (a) the bare rule (the banks query would ask); (b) never ask; (c) the rule plus a guard: if one reading has probability >= `dominance` (0.5) it is a default, assume it and disclose the rest.
- **Selected option:** (c). Asking requires ambiguity >= 0.75, no dominant reading, and divergence (tool distance >= 0.34 or entity distance >= 0.5 between readings above 0.10). At most one question is ever asked; a non-interactive run or an already-asked question always assumes.
- **Reason:** it reproduces the PRD's worked example and the Challenge 6 expectation ("reasonable assumptions ... no clarification loop deadlock"), while still asking when the readings are genuinely split ("the markets": 0.40 / 0.30 / 0.30).
- **Trade-offs:** an addition to the PRD's stated rule, so it is flagged in the generated document; the 0.5 is a default and the pack priors that feed it are ours (TD-115), so which side of the line a request falls on depends on judgement written in YAML.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-074 - Assumption packs are reviewed data of names and priors, and historical facts need an opened source
- **Context:** the disambiguator needs readings, priors and default assumptions, and a historical-context hook, but CLAUDE.md forbids hardcoded financial values and unverified source facts (the source's own example of temporal disambiguation was wrong: E3).
- **Options considered:** (a) readings and tickers in code; (b) a model enumerates readings each time; (c) YAML packs of company *names* and priors, resolved through the SEC table at run time, plus `reference_facts.yaml` admitting only facts with a source that was opened and read.
- **Selected option:** (c). Packs hold no tickers (a test checks this) and an unresolvable name is disclosed in the reading's note. Reference facts carry URL, verification date and audit reference. Two facts qualify (SCAP results 7 May 2009; Dodd-Frank approved 21 July 2010, both read on 2026-10-09); the EBA date stays only in the audit registry because EUR-Lex could not be read.
- **Reason:** reviewable and changeable without a release; deterministic and testable without a model; the hook cannot repeat E3 because it can only say what a fact says, and says "no verified fact covers <year>" otherwise.
- **Trade-offs:** coverage is small (two packs and three bare names; two facts) and an unseen ambiguous request gets generic defaults with no alternatives (TD-118, TD-116); priors are unmeasured.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-075 - Edge-case policies are pure functions of evidence passed in, and only subtract
- **Context:** private company, recent IPO, thin history, rapid change and incomplete results each change what a run may claim. Some evidence (listing status, data gaps) exists only after tools have run.
- **Options considered:** (a) the policies call tools themselves; (b) the planner embeds the rules; (c) pure handlers taking the evidence as arguments and returning notes (effects + disclosure).
- **Selected option:** (c). Effects can only exclude tools, prefer existing ones, exempt a metric with a disclosure, cap confidence (lowest wins) and require as-of stamps; they cannot add a source. A private company is recognised only from a company the SEC table cannot identify, never from a guess, and the model's "private" claim is kept as an unverified hint in the wording.
- **Reason:** testable on real recorded data (ACCV, Microsoft, the real SEC table), usable at plan time and again after the profile tool, and incapable of fabricating a filing by construction.
- **Trade-offs:** the callers (P23, P25, P26) must supply `histories` and `gaps`; the confidence ceilings (0.5 / 0.7 / 0.8) are defaults (TD-115).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-076 - The model proposes a plan; the validator and deterministic adjustments dispose
- **Context:** PRD §16 wants an LLM planner whose plans are validated (DAG, tool existence, budget fit, coverage) before execution; P23 adds up to two repair passes and then a deterministic default plan. A model asked to honour tool availability, an edge-case exclusion, an episodic hint, a recalled record and a call budget at once will sometimes get one wrong.
- **Options considered:** (a) accept a validated model plan as written; (b) make the model satisfy every constraint and reject otherwise; (c) let the model choose the shape and apply the constraints that are facts (policy exclusions, episodic order, open circuits, memory marking, the budget) deterministically to every plan, then validate.
- **Selected option:** (c). Policy, hints, circuits, memory and the budget are applied identically to a model plan and to the default plan; the validator then repairs only what a model must fix (structure, unknown tools, uncovered sections, unsupported claims). A model's memory claim is overwritten from the recalled records, not trusted. The default plan is a recipe in `config/planning.yaml` and is always flagged.
- **Reason:** facts the system already holds should not depend on a model remembering them; the two paths cannot diverge on policy; and the planner stays useful, and testable, with no model at all.
- **Trade-offs:** the deterministic steps can override a model's deliberate choice (it may have wanted web search first, so a `tool_rationale` field exists); the recipes are generic (TD-122); live plan quality is unmeasured (TD-120).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-077 - A plan over budget is pruned by priority and the loss is declared, not rejected
- **Context:** P23 requires "budget fit failure triggers step pruning by priority". Sending an over-budget plan back to the model wastes tokens and may never converge; silently dropping steps would leave required sections empty.
- **Options considered:** (a) reject and repair; (b) truncate the tail; (c) prune the least important steps, protect the sole producers of required sections, and declare every section left uncovered as a gap.
- **Selected option:** (c). Priority 1 is the most important; a removed step takes its dependents; the report step is never removed; steps already done in a replan are never removed and cost nothing; memory-answerable steps count as zero calls (ADR-067's promise to try memory first), so a failed substitution can exceed the estimate (TD-124).
- **Reason:** the report discloses a smaller plan (the gaps are in the plan and the quality record); the budget (ADR-007) stays a hard ceiling; the outcome is deterministic and testable.
- **Trade-offs:** priority is the model's or the recipe's judgement; pruning can drop a step a human would keep; the protection rule counts one producer per section, not their usefulness.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-078 - Planning-time memory marking uses the same confidence rule as the runtime substitution
- **Context:** `LongTermMemory` judges a substitute on how long ago a record was *written* (ADR-067: a 10-K filed a year ago and fetched yesterday has not become less certain), but planning-time recall decays confidence by the age of the *document* (PRD §24). Testing the planner on the real recall path showed a year-old fetched 10-K would be refused at plan time and accepted at run time.
- **Options considered:** (a) mark with the document-aged figure (under-marks old filings, reserves budget for calls memory would have answered); (b) ignore confidence at plan time (over-marks); (c) record the runtime figure on the recalled hit.
- **Selected option:** (c): `MemoryHit.held_confidence`, set by `plan_recall` with the service's own `_held_confidence`, additive and optional. `supporting_hits` uses it, falling back to the document-aged figure when absent.
- **Reason:** one rule at both stages; the plan's promise matches what the executor will do.
- **Trade-offs:** touches the P19 service and model (additive; schemas regenerated; the P19 tests pass unchanged); a hit built elsewhere without the field falls back to the stricter figure.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-079 - The executor is a bounded ReAct micro-loop whose guards run before memory, budget and tools
- **Context:** PRD §17 allows at most 3 Thought-Action-Observation iterations per step; §56/§57 require circular-reasoning and premature-termination guards; ADR-007 makes the logical-call budget the cost ceiling.
- **Options considered:** (a) let the model self-police repeats; (b) check the guards after the tool layer; (c) deterministic guards in front of every call: duplicate fingerprint, then memory lookup, then budget, then the tool.
- **Selected option:** (c). A duplicate returns the cached observation and logs `duplicate_call` without touching memory, budget or tools; the second blocked repeat in a session requests a replan. A finish with no observation is turned back once, then the step gives up.
- **Reason:** the rules are cheap, deterministic and testable; a duplicate can never spend budget or reach a tool.
- **Trade-offs:** the replan threshold (2) and rejection count (1) are defaults (TD-126); a legitimate re-fetch of the same arguments is blocked and must use different arguments.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-080 - A repeat of a failed call is blocked, and tool arguments travel as a JSON string
- **Context:** the model must choose arguments for tools with differing input models, but the provider's strict structured-output mode needs closed objects with every field required. Separately, retrying an identical failed call wastes budget.
- **Options considered:** (a) one union schema per tool; (b) a free-form object (not strict-compatible); (c) `tool_args_json` as a string, decoded and validated by `parse_turn` against the tool's own input model; repeats of failed calls blocked like any duplicate.
- **Selected option:** (c). Malformed output gets one repair prompt listing the problems (never echoing values), then the step fails with a disclosed error. The model is steered to a fallback tool instead of repeating a failure.
- **Reason:** keeps one provider schema, validates against the real tool contracts, and honours the one-repair rule.
- **Trade-offs:** a transient failure cannot be retried with identical arguments by the model; transport retries stay inside the tool layer (P08).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-081 - Blocked calls are traced as GUARD spans, not tool calls
- **Context:** AB-1 counts `tool_call` spans as tool usage; a blocked duplicate is not a call.
- **Options considered:** (a) emit a `tool_call` span with a flag; (b) emit nothing; (c) add `SpanKind.GUARD`.
- **Selected option:** (c), an additive enum value; ledger and trace counts stay truthful and the guard activity is still visible.
- **Reason:** evaluators can separate calls made from calls prevented.
- **Trade-offs:** consumers that enumerate span kinds must accept the new one (schemas regenerated).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-082 - The graph state is the Blueprint state plus a documented set of control fields
- **Context:** Blueprint §3 fixes 38 research fields (tested for completeness), but the Blueprint §2 edges also need facts that are not research products: replan count, degrade reason, the planning context a replan must reuse, the analyzer's and disambiguator's records, per-step run records, verification status.
- **Options considered:** (a) add them to `ResearchState` (changes a normative, tested model); (b) keep them in the runtime object (lost on resume); (c) a subclass `GraphState(ResearchState)` in `graph/state.py`.
- **Selected option:** (c). The 38 fields are untouched; 15 control fields are added, all checkpointable Pydantic models or plain values; `step_runs` merges by step id so a re-run replaces its record.
- **Reason:** control state that decides routing must survive a crash, and the normative model should change only by a decision about the research, not about the router.
- **Trade-offs:** two state definitions to keep consistent (a test pins the control field set and that the base fields are a subset).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-083 - The executor node is the micro-loop; the gap checker is a minimal pure function until P26 (gap checker extended by ADR-088)
- **Context:** Blueprint §2 draws `tool_runner`, `evidence_normalizer` and `memory_write_incremental` between the executor and the gap checker. In this implementation every tool call already goes through `ToolExecutor` inside the P24 ReAct loop, with memory consulted first.
- **Options considered:** (a) split the loop across graph nodes (one tool call per superstep); (b) one `executor` node per step, `evidence_normalizer` kept as a node for the P27 hand-off; (c) as (b), and a minimal `check_gaps` for now.
- **Selected option:** (c). The loop stays bounded and testable as a unit; the normalizer keeps its place in the graph (a placeholder); `graph/gap.py::check_gaps` is a pure function that honours the executor's replan request and the budget, and replans a coverage gap only when a failed step still has an untried registered tool.
- **Reason:** per-call supersteps would multiply checkpoint writes and make the iteration bound a graph property instead of a loop property; a pure gap function is a table test.
- **Trade-offs:** the gap checker cannot propose new steps (TD-131, P26); a crash mid-step repeats that step (its tool calls come from the cache).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-084 - Dependencies for the graph and CLI, and an allow-listed checkpoint codec
- **Context:** P25 needs a SQLite checkpointer (`langgraph-checkpoint-sqlite`), a command-line parser (`typer`) and progress output (`rich`). LangGraph 1.2's default deserialiser rebuilds any importable type found in a checkpoint and warns that this will be blocked.
- **Options considered:** (a) write our own SQLite saver; (b) the official saver with the default codec; (c) the official saver with `JsonPlusSerializer(allowed_msgpack_modules=...)` listing the project's models and enums.
- **Selected option:** (c). Ranges (`langgraph-checkpoint-sqlite>=3.1,<4`, `typer>=0.27,<1`, `rich>=15,<16`) follow ADR-010 and were taken from the versions installed and exercised on 2026-10-09. The allow-list is built from the project's own packages, so a tampered checkpoint cannot instantiate other classes. A test asserts a full run round-trips with no unregistered-type warning.
- **Reason:** the maintained saver and a closed codec; no new code path to secure.
- **Trade-offs:** a model added outside the scanned packages would be refused on resume (the failure is loud, not silent).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-085 - Offline replay is explicit, labelled, rules-driven, and lives in `scripts/`
- **Context:** the P25 validation run must work on cassettes with no network and no key, but `tests/cassettes` states that no production package may import it (a replayed response must not be reportable as live), and the executor needs a model.
- **Options considered:** (a) import the cassette engine from `graph/`; (b) record model outputs and replay them; (c) pool the cassettes in `scripts/offline_replay.py`, drive the executor with a rules-only driver, and label the mode everywhere.
- **Selected option:** (c). `--live` or `--offline-replay` must be chosen (no default touches the network); the mode is stored in the state, printed on the summary banner and in the trace; the rules driver (`agent/rule_reasoner.py`) uses only values the plan holds and abandons what it cannot form arguments for; failure-path cassettes are excluded by name; unrecorded requests behave like an unreachable network and are listed.
- **Reason:** replay stays out of the library layers; there are no recorded model outputs to replay (that would be fabrication); the run shows what the system does with no model rather than pretending.
- **Trade-offs:** replay needs a source checkout; recordings are single-use per process; rule-driven steps are shallow (TD-140).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-086 - A placeholder returns a disclosure and nothing else; verification has three states
- **Context:** the skeleton wires nodes whose implementation is later (P27-P41). CLAUDE.md §0.2 forbids fake results; a pass-through that returned `passed` would be one.
- **Options considered:** (a) leave the nodes out until built; (b) pass-throughs that return neutral values; (c) pass-throughs that return only a `not_yet_implemented` `DegradationNote`, and a `verification_status` of `not_run | passed | failed`.
- **Selected option:** (c). `PLACEHOLDERS` is the single table (node, replacing prompt, debt id, affected section); a test checks every placeholder is a node and is in the debt register. The router corrects only on `failed`, so `not_run` reports without pointless loops.
- **Reason:** the topology, routing, bounds and trace are exercised end to end now, and no stage can be mistaken for done.
- **Trade-offs:** every run carries seven disclosure notes until the stages exist.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-087 - Degradation is always disclosed, and progress is never reset
- **Context:** wiring the graph exposed three defects: a replan could leave a step whose only tools were unregistered (invalid plan), a replan removed a failed step a finished step depended on (invalid plan), and an invalid revised plan was planned again from scratch, resetting finished steps to pending.
- **Options considered:** patch each locally; or state the rules.
- **Selected option:** rules: (1) `Planner.replan` drops candidates that are not registered and keeps, unchanged, a failed step a finished step depends on; (2) the validator skips steps already run; (3) an invalid plan after any step has run degrades instead of re-planning; (4) a planner re-entry sets a status only for step ids that have none; (5) every degrade writes a `stopped_early` note, with or without an uncovered section; a failed step's recorded error is the cause of its section's gap note.
- **Reason:** a run must terminate with its history intact and its losses stated.
- **Trade-offs:** a mid-run plan fault ends research early rather than trying again (TD-131 revisits with P26).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-088 - The gap checker is a pure coverage core plus small modules, and it records its route
- **Context:** PRD §57 and Blueprint §2 give `after_gap_check` four inputs the P25 skeleton ignored (change signals, new entities, a self-reflection pass, the temporal re-check) and a revision limit of 3. The P25 edge re-derived its decision from the state, so the reason for a route was not on record.
- **Options considered:** (a) grow `check_gaps` into one large function; (b) keep `check_gaps` as the coverage-and-bounds core and add `gap_signals`, `gap_confidence`, `gap_reflect`, `gap_steps`, `gap_temporal` plus an async `gap_checker` node that composes them; (c) a second graph node per concern.
- **Selected option:** (b). `check_gaps(extra_replan=...)` applies `max_replans` to every reason alike; `routing.decide_gap_route` maps the outcome to `continue | replan | refresh | synthesize | degrade` with a reason; the node stores `route` and `route_reason` in the state and `after_gap_check` follows them (and still derives a route from the state when none was recorded). `max_replans` is 3 (PRD §57 / P26), was 2.
- **Reason:** each concern is a pure function or an injected service and therefore a table test; one node keeps the superstep count per step unchanged; the route and its reason are in the trace for every visit.
- **Trade-offs:** the node is long (it composes five modules); the replan budget is shared by every reason, so a run with many cues can use all three revisions before the reflection pass.
- **Consequences:** `graph.state.GraphState` gains nine control fields (`route`, `route_reason`, `replan_steps`, `signals_handled`, `reflected`, `reflection`, `section_confidence`, `temporal_checked`, `temporal_stamps`); a new node `temporal_recheck` and one new conditional target on `gap_checker`. A replan that leaves nothing runnable degrades at once (`nodes_front._replan`) instead of re-asking until the bound: found by the offline-replay smoke run, where a step the rules driver abandoned with no tool call was 'retryable' forever.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-089 - Change signals are cues read from real tool results, and the response is a rule-built step
- **Context:** a restatement, a realigned segment structure or an acquisition can make the plan wrong while every step still succeeds. No tool emits a "segment changed" field, and there are no `Evidence` records yet (P27).
- **Options considered:** (a) wait for the normalizer; (b) ask a model to judge each result; (c) cue phrases and the structured `restated` flag from T04, configured in `config/gap.yaml`, with discovered companies resolved only through the SEC ticker table.
- **Selected option:** (c). A cue is evidence that something *may* have changed, never a fact: it adds one step (config `responses`: confirm against the latest filing, re-establish the segments, profile the new company) subject to rules - the tool is a producer of the section, registered, circuit closed; the step is not already in the plan; at most `max_new_entities` companies per run. A cue that cannot be investigated is disclosed as a `data_limitations` note, never dropped. A signal is acted on once (`signals_handled`).
- **Reason:** deterministic, auditable, free; the model is not needed to notice a phrase, and an unresolved name is not guessed (PRD §14).
- **Trade-offs:** English substring cues have false positives and negatives (TD-142); new-entity discovery needs the table (`GraphRuntime.name_resolver`) and is off without it.
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-090 - Self-reflection: the model proposes, rules dispose, once per run
- **Context:** PRD §57 lets a self-reflection pass (source A7.2) trigger extra research within budget; an unbounded pass is a loop.
- **Options considered:** (a) none; (b) model-only; (c) model proposes gaps and extra steps, rules decide; rules alone when there is no model or it fails.
- **Selected option:** (c). A proposal survives only if its section is researchable in the template, its tool is a producer of that section, registered, circuit-closed and not already successful for it, it is not a duplicate, and the extra-step cap (`reflection.max_extra_steps`, the remaining steps and calls) allows it; every rejection is recorded with its reason. The pass runs when the plan has nothing left to run and not before, at most once per run (`reflected`), is skipped (with the reason) when `min_calls_remaining` / `min_steps_remaining` are not met, and its tokens are charged to the run budget. Versioned prompt `gap_reflection/v1`, pinned by a fingerprint test.
- **Reason:** the model adds judgement about what is thin; the rules keep it inside the registry, the budget and the template.
- **Trade-offs:** one extra model call per run; model-path tests are scripted (TD-145).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-091 - The temporal re-check repeats volatile calls through the executor, once, and stamps what it did
- **Context:** FR-010 requires every fact of a rate-of-change query to carry the date it was true; the cache may serve minutes-old news, and the duplicate-call guard (PRD §56) would block an identical call.
- **Options considered:** (a) add refresh steps to the plan; (b) a node that calls the tool runner directly; (c) a node that calls a new `StepExecutor.refresh` (budget guard, tool pipeline, `bypass_cache=True`, a normal `ToolCallRecord` with `step_id="temporal_recheck"`).
- **Selected option:** (c), after the last step and before synthesis, only when the analyzer flagged the query, only for `temporal.volatile_tools`, only for calls at least `min_age_seconds` old or served by the cache, at most `max_refreshes`. Every volatile observation gets a `TemporalStamp` (as-of date, retrieved-at, refreshed-by, `changed` when the payload hash differs). A budget that ends the re-check, or a degraded run that skips it, is disclosed in `data_limitations`.
- **Reason:** the deliberate repeat is explicit and auditable instead of defeating a guard; it costs logical calls like any other call.
- **Trade-offs:** a refresh re-sends the recorded (redacted) arguments, so a call whose arguments were masked cannot be repeated and is stamped "not re-checked"; only a payload hash is compared, not a diff (TD-144).
- **Date:** 2026-10-09
- **Status:** Accepted

## ADR-092 - Normalisation reads the tool's JSON, builds drafts, and gives a record its identity from what it is
- **Context:** P27 must turn eight tools' outputs into `Evidence`. `synthesis` is a sibling of `tools` in the import contract, evidence ids are a run-wide citation counter, and a repeated call must not double every record.
- **Options considered:** (a) import each tool's result classes and build `Evidence` directly; (b) read `ToolResult.data` through lenient per-tool views, build id-less `Draft`s with a content key, and let one normalizer assign ids and de-duplicate; (c) normalise inside each tool.
- **Selected option:** (b). The key hashes entity, metric, period label and convention, scope, origin (provider), value, unit, currency, filing date and accession, and never the retrieval time. The same call twice, or a replay within one process, yields the same records (a resume in a new process starts a fresh collector: TD-158); two providers' figures for one period are two records. Whatever cannot be turned into evidence is a counted rejection with a code from `REJECTION_CODES`.
- **Reason:** (a) breaks the layer contract; (c) spreads one policy over twelve tools. A payload that changes shape becomes a `malformed` count, not a crash.
- **Trade-offs:** the views duplicate field names of the tools' models (a payload test per extractor over real output catches drift); a changed field is found by a test, not by the type checker.
- **Date:** 2026-10-14
- **Status:** Accepted

## ADR-093 - Periods are labelled from the calendar and the dates, and comparability is decided by label and compatible convention
- **Context:** PRD §36 asks for Gregorian, April-March, October-September and 52/53-week years, fiscal-calendar mapping and as-of versus period-of-record. Real data showed the tools disagree: the transcript tool calls Apple's FY2026Q3 `fiscal_oct_sep` with month-end dates, `financial_data_api` calls it `fiscal_52_53_week` with the real date (27 June).
- **Options considered:** (a) one convention per company from the year-end month; (b) the convention of each *period* from its dates, with comparison tolerant of the 52/53-week rendering; (c) refuse any convention mismatch.
- **Selected option:** (b). `label_period` names a period from the SEC `fiscalYearEnd` and the end date (a year is named for the calendar year it ends in; an end in the first six days of a month belongs to the month before); a period end that is not a month end is 52/53-week. `compare_periods` accepts the same label under a 52/53-week and a month-based convention when the ends are within the 7-day slack, and refuses every other convention pair (a calendar Q1 is not NVIDIA's Q1). `TemporalStamp` keeps period of record, as-of and filing date apart.
- **Reason:** (a) would label Apple's 27 June quarter by the month-end convention and hide that the end is not a month end; (c) would make every Apple cross-source check fail on a labelling difference between two correct tools.
- **Trade-offs:** `fiscalYearEnd` is nominal for a 52/53-week filer (TD-155); `tools.fin_normalize` keeps a private copy of the labelling rule, held equal by a test (TD-047).
- **Date:** 2026-10-14
- **Status:** Accepted

## ADR-094 - A figure in prose is numeric evidence only when the sentence ties it to one metric, the whole company and one period
- **Context:** Running a first rule extractor over NVIDIA's real fiscal Q2 2026 release produced a dozen figures, several wrong: Data Center revenue as the company's revenue, a `$180 million` release as diluted EPS, every amount of a list pinned to the same quarter, "a favorable impact of 1.1%" as gross margin.
- **Options considered:** (a) extract every figure near a metric; (b) extract only what a sentence ties to a metric, a company-wide scope, a current period and a period cue, and keep the rest as text; (c) leave figures to a model.
- **Selected option:** (b), with a model as an optional *proposer* checked by `verify_proposal` (verbatim quote, the amount inside it, a registered metric, a fitting unit). A metric takes one figure and a figure serves one metric; only linking words may stand between them; a capitalised qualifier ("Data Center") scopes the metric to a part of the business; a figure after *from / versus* is a comparison; forward-looking and hypothetical sentences are guidance; a quarter cue maps to the call's quarter and a year cue only for a fourth-quarter call; a later different value for the same metric and period in a document is dropped. Confidences 0.6 (rules) and 0.7 (verified model) are policy defaults.
- **Reason:** a wrong figure beside the right one is worse than a missing one, and structured sources carry the same numbers. After the rules the NVIDIA release yields one figure, the correct headline revenue.
- **Trade-offs:** recall (TD-151); the word lists are English and unmeasured (TD-146); the model path has not run live (TD-153).
- **Date:** 2026-10-14
- **Status:** Accepted

## ADR-095 - One canonical quantity form; scale is settled from evidence or refused; currency is never silently converted
- **Context:** Source A4.2's "unit confusion": the same digits are thousands, millions or billions, and a margin is 69 in one source and 0.69 in another. T04 already reports margins as ratios and money in base units.
- **Options considered:** (a) assume a scale by magnitude; (b) settle it from a stated word, a statement header or a trusted reference value, otherwise refuse; and for fractions choose percent or ratio as canonical.
- **Selected option:** (b), canonical = base units and **ratio** (18.5% is `0.185`, 150 bps `0.015`), `canonical_quantity` idempotent, `as_reported` kept. Currency stays in its own unit with a note; `convert_currency` needs an explicit dated `FxRate`. A headcount or market cap (a point in time) is a textual record with a `quantity` and `as_of`, a sentiment score a `SENTIMENT` record whose quantity is a signed ratio, because numeric evidence requires a period (TD-149).
- **Reason:** a number guessed across a thousand-fold range is worse than a gap; matching T04's ratio form means margins from text and from a provider compare without a conversion step.
- **Trade-offs:** no FX source (TD-156); the point-in-time forms borrow fields.
- **Date:** 2026-10-14
- **Status:** Accepted

## ADR-096 - Registries are data cross-checked against the tools; the sink is the single citable source; the memory write is incremental and unverified
- **Context:** The metric names, entity dictionary and tier rules are three hand-edited tables that change what the agent believes; the executor already tracks coverage by evidence ids; P19 offers an incremental memory write.
- **Options considered:** (a) hard-code the tables; (b) YAML validated at load, with tests tying each to the table the tools already have; for evidence ids, keep both the context chunk ids and the normalised ids or credit only the sink's; for memory, write at close only or as each call is normalised.
- **Selected option:** (b). `config/metrics_registry.yaml` (every FMP / XBRL / Yahoo / Alpha Vantage field `tools/fin_metrics.py` maps must resolve to the same canonical name and unit - tested), `config/entity_dictionary.yaml` (no executive: those come from `company_profile` per run), and a `doc_types` section in `config/source_tiers.yaml` (fixed or declared; a weight that increases with the tier number is refused, so E2 cannot return). The executor credits a step with the sink's ids when a sink is wired (`agent/exec_io.py`); new records are offered to `LongTermMemory.write_incremental` as each call is normalised, unverified, and a failed write is recorded and survived.
- **Reason:** the cross-check is what keeps two tables of one mapping from drifting; crediting raw chunk ids would put ids in a report that are not normalised, tiered records.
- **Trade-offs:** the context's raw chunks are still written to memory at close (TD-152).
- **Date:** 2026-10-14
- **Status:** Accepted

## ADR-097 - Comparability is checked before any conflict is declared, and what fails it is a finding, not a conflict
- **Context:** PRD §35 defines a conflict as a difference beyond tolerance within (entity, metric, period). Real evidence shows how often two records share that key but are not the same thing: a consolidated and a segment figure, GAAP and non-GAAP EPS, a calendar Q1 and an October-September Q1, USD and EUR.
- **Options considered:** (a) group by the PRD key and flag every difference; (b) check scope, basis, unit, currency and period convention first, and report a pair that fails as a `ComparabilityFinding` with a reason, keeping both values; (c) convert where possible (FX, GAAP bridge).
- **Selected option:** (b). A pair is a conflict only if it measures the same thing. `None` scope is consolidated; an unstated basis joins the only explicit basis present and then lists *definition* as a candidate cause; period comparability is `compare_periods` (P27), so a 52/53-week and a month-based rendering of one fiscal year are compared and a calendar and a fiscal quarter are not. Scope and basis findings are reported only when the values differ.
- **Reason:** Blueprint §8 step 1 says exactly this. (a) would tell the reader the sources disagree when they do not; (c) needs rates and bridges that nothing supplies (TD-156).
- **Trade-offs:** a record with an unstated basis beside two explicit bases stays apart, and is neither compared nor reported as a finding beyond the basis one.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-098 - Two thresholds, an audited reference, and a tolerance that widens to the figures' own rounding
- **Context:** PRD §35 gives 1% (statement-derived figures) and a 5% cross-source flag (source A4.3, ledger A-27); the prompt asks for a flag threshold "per audited value". Real data: NVIDIA FY2023 EPS is 0.17 from one provider and 0.174 from another, a 2.3% gap that is one provider rounding to cents.
- **Options considered:** (a) one threshold; (b) 1% to decide a conflict and 5% to flag it, measured against the best-tier (audited) value, otherwise the larger magnitude; (c) (b) plus a tolerance widened to the rounding the printed or stored precision allows.
- **Selected option:** (c). Precision is read from the printed form (`$60.9 billion` -> +-50M) or, when unknown, the stored decimals (`0.17` -> +-0.005); a value stored with no decimals gets no allowance. The two thresholds are config, validated (`flag_threshold >= tolerance`), and a test holds them equal to T04's reconcile constants (ADR-035). Every pair in a bucket is compared, so a chain of values each within 1% of its neighbour but 1.5% across is a conflict.
- **Reason:** 1% and 5% answer different questions; measuring against the audited value is what "per audited value" means; the allowance removed two false conflicts in real data.
- **Trade-offs:** the allowance is generous at low precision ($1.2B and $1.3B are not a conflict); it is a stated choice, tested at the boundary.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-099 - Detection lists cause candidates from evidence signals; a stance needs a verbatim quote
- **Context:** The `Conflict` model carries `cause_candidates`; resolution (P29) must rule the reconcilable causes out before preferring a tier. Qualitative conflicts need a language model to read text, but a model that can name a position without showing it can invent one.
- **Options considered:** (a) detection only says "conflict" and resolution diagnoses; (b) detection lists candidates, each with the signal in words; for stance, the model proposes and a rule verifies (the P27 span pattern, ADR-070); (c) a model classifies stance freely.
- **Selected option:** (b). Candidates: restatement (distinct filing dates or accessions with a changed value, or a `supersedes` link), unit/scale (a power-of-ten ratio), definition (unstated scope or basis), temporal (differing as-of dates), and `true_disagreement` only when nothing decisive was found. A stance is kept only if the record was one the model was sent, the label is defined, and the quote occurs verbatim in that record's text; a failing, absent or refused classifier is recorded in `DetectionResult.notes` and surfaced as a degradation note. Conflict ids are derived from the members, so detection is idempotent.
- **Reason:** (a) pushes signals the evidence already shows into a later stage that cannot see why; (c) would let a model's opinion become evidence.
- **Trade-offs:** candidates are not a diagnosis (P29 decides); the stance window and band are unmeasured defaults (TD-160); the `Conflict` model gained `kind`, `topic`, `flagged` and `notes`, and `period` became optional (schemas regenerated, additive for readers).
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-100 - Resolution follows the six steps, with positive evidence tried before an unstated definition, and never produces a number

- **Context:** PRD §38 gives the order identify, tiers, temporal, restatement, tier rule, document, extended with a scope/definition and unit check before the tier rule. P28 hands over cause *candidates*; some are positive evidence (a filing was reissued with a changed value; two values differ by a power of ten) and some are only doubts (a record did not state its scope or basis). The `Resolution` model forbids the tier rule for a reconcilable cause.
- **Options considered:** (a) run the rules in the literal order, so an unstated definition always wins over a restatement; (b) try positive evidence (units with a tie-breaker, temporal when no restatement, restatement) first, then the definition doubt, then the tier rule and the range; (c) pick the tier winner and mention the doubt in the text.
- **Selected option:** (b). Units set a record aside only if the evidence says which side is wrong (a better tier or more independent origins behind the other value); otherwise nothing is corrected by guessing and the case falls through. An as-of difference is not a separate timing when a restatement explains it. An unstated definition keeps the figures apart and labelled (`scope_separated`) instead of letting the tier rule hide the doubt. The resolver never produces a figure: chosen values are members' values, a range is the lowest and highest member values.
- **Reason:** a restatement or scale slip is a fact in the data; an unstated label is not. (a) would show a restated filing as an unresolved definition question; (c) breaks the model rule and the intent of PRD §38.
- **Trade-offs:** a record with an unstated basis beside an audited one is not ranked even when it is probably the same measure; the cost is a visible, labelled pair. The temporal rule keys on the source's as-of date while the tier tie-break uses the record's own `as_of` first (the spec names `as_of` in the tie-break only), so the tie-break is reached when only the record-level date differs.
- **Consequences:** every conflict member is chosen, rejected or superseded exactly once (property-tested); the rationale lists every step that ran.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-101 - Confidence is tier x extraction x corroboration - penalties over independent origins, and a calculation is its weakest input

- **Context:** Blueprint §8 step 5 gives the shape of confidence but no coefficients; PRD §39 defines independence as the originating dataset. `config/source_origins.yaml` already existed for the fact checker (T11), whose class lives in `tools`; `synthesis` may not import `tools` (Blueprint §13).
- **Options considered:** (a) copy the origin map into `synthesis`; (b) move it to `ara/origins.py` and re-export from `tools.fc_config`; (c) count records, not origins. For calculations: (d) multiply input confidences, (e) average them, (f) take the minimum.
- **Selected option:** (b), counting origins, so FMP's API and website are one origin; and (f). A weakest-link minimum cannot be raised by a strong input; the product punishes a calculation for having more inputs; an average hides the weak one. An input with no score gives 0.0. Fallback evidence carries the tool's penalty on `Provenance.confidence_penalty` (additive field, set by the normalizer from `ToolResult.confidence_penalty`).
- **Reason:** one copy of "which sources are the same" for both consumers; monotonicity (better tier, more corroboration never lowers; a penalty never raises) is testable and tested.
- **Trade-offs:** the coefficients are defaults (TD-165). Staleness is the age of retrieval, not of the data (a fiscal-year figure is naturally old).
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-102 - Triangulation outcomes are derived from the counts, HIGH needs two agreeing independent origins, and detection, resolution and triangulation share one agreement rule

- **Context:** PRD §39: two independent sources that agree make a figure HIGH; all disagreeing is a range; fewer than two is single-source and capped. The existing `Triangulation` model had counts but no outcome and nothing to say what the range was.
- **Options considered:** (a) store an `outcome` field; (b) derive `outcome` from the counts (property) and add `low` / `high` for a range; (c) triangulate every group including lone non-critical figures.
- **Selected option:** (b); lone figures are triangulated only for critical metrics (`config/resolution.yaml`). The agreement rule is `synthesis/conflict_compare.py::Comparator`, extracted from the detection engine so rounding is judged identically in all three places. Clusters are seeded by the best-ranked origin and not chained.
- **Reason:** a stored outcome could contradict the counts; a shared rule cannot drift.
- **Trade-offs:** `agreeing_count` counts origins, not records; the critical-metric list is a policy choice.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-103 - Calculations are requested through an injected hook, and only from settled values

- **Context:** PRD §42 and the prompt: the model never does arithmetic; growth and margins come from the calculation engine (T12) and count as original calculations (AD-3). `synthesis` may not import `tools` (Blueprint §13). P29 can leave a figure as a range, a separated scope or an unresolved disagreement.
- **Options considered:** (a) compute growth in `synthesis` with `Decimal`; (b) import the tool; (c) a `CalculationProvider` protocol in `synthesis`, adapted to T12 in `agent/synth_calc.py`; and for inputs (d) any record, (e) only a settled value.
- **Selected option:** (c) and (e). Only the figure P29 resolved to, or the best-tier record where sources agree, feeds a calculation; an unsettled group is skipped and named. Calculations already in the state are reused, so only new ones count as original.
- **Reason:** (a) would put arithmetic outside the audited engine and duplicate its guards; (b) breaks the layering; (d) would produce precise-looking growth rates from figures nobody could settle.
- **Trade-offs:** a metric with an unsettled year loses its growth for that year; the notes say which.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-104 - Insights are rule-generated interpretations with listed premises; threads cite every sentence; a model may only propose one verified sentence

- **Context:** PRD §40-§41 and the prompt: insights labelled INTERPRETATION with premises listed; a thesis grounded in cited evidence with a model constrained; every sentence traceable. Free-text insight generation would put a model's opinion in the report.
- **Options considered:** (a) a model writes theses and insights from the evidence; (b) deterministic templates filled from records, with a model allowed to add one summarising sentence that is verified; (c) templates only.
- **Selected option:** (b). Insight rules are code (divergence, growth against risk text, guidance against risk, inflection) over word lists in config; each states its premises as ids that must resolve; threads are cited units; a model sentence is kept only if its ids are the thread's own, its figures appear in the thread and it contains none of the configured recommendation or prediction wording. The composer drops any thread or insight that does not trace.
- **Reason:** the same pattern as spans and stances (ADR-070, ADR-099): the model supplies wording at most, the records supply the content. (a) cannot be audited; (c) would leave the constrained-model requirement unmet.
- **Trade-offs:** the rules have limited recall (word lists), so the absence of an insight proves nothing; templated prose is plain.
- **Consequences:** `Insight` gained `label`, `premises`, `rule`; a new `InsightPremise`; an interpretation without premises is refused by the model.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-105 - Cross-source instances are counted by kind of source, and the alignment demonstration states its synthetic part

- **Context:** AD-2 counts cross-source synthesis; the acceptance asks for at least five instances and an alignment insight on a recorded MSFT/AAPL/TSLA set. The recorded set has no company with both sentiment and fundamentals, and Tesla's recorded sentiment is neutral under the band.
- **Options considered:** (a) loosen the neutral band until Tesla diverges; (b) fabricate Tesla fundamentals; (c) keep the real data as it is and add clearly labelled synthetic news about Microsoft, whose fundamentals are real, to demonstrate the rule.
- **Selected option:** (c). A cross-source instance is a thread or insight whose evidence spans at least two kinds of source (`narrative.source_types`: regulatory filing, structured data, management commentary, news, web, profile). The synthetic items are test-only and named in the test and the docs.
- **Reason:** (a) tunes a threshold to the answer; (b) invents financial data. (c) shows the machinery on real growth figures without a claim about the real coverage.
- **Trade-offs:** the alignment finding is a demonstration, not a result (TD-171).
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-106 - Verification passes are stateless; the loop carries only the accumulated repairs

- **Context:** Blueprint §10 draws verifier -> corrector -> verifier with at most two corrections, and `claims` is a deduplicating (first-wins) reducer, so a corrected claim cannot replace the drafted one in the state. The prompt: deterministic first, correction loop bounded at 2, unresolved failures removed, never shipped.
- **Options considered:** (a) the corrector rewrites `claims` and `draft_report` in place and the verifier re-reads them; (b) a pass keeps its own memory of what it removed and corrected; (c) every pass re-reads the drafted claims and the draft and applies the accumulated repairs (`claim_fixes`), so a pass depends only on its inputs; the corrector only folds proposed repairs into `claim_fixes` and counts the round.
- **Selected option:** (c). The bound is `routing.max_corrections` (config/graph.yaml, 2), passed to the pipeline by the node, so the router and the pipeline cannot disagree; at the bound every unresolved failure is removed. The draft is replaced once, by the final pass.
- **Reason:** (a) fights the reducer and makes a pass depend on the previous one's side effects; (b) hides state. With (c) a repair that introduces a new problem is caught by the next pass from scratch, a checkpoint replay is idempotent, and the pass is a pure function the tests drive directly.
- **Trade-offs:** each correction round re-runs every claim (cheap: no network, no model on the numeric path); the repair history is a field that must be kept in the state.
- **Consequences:** new state fields `claim_fixes`, `pending_fixes`, `verified_claims`, `verification_appendix`; `verifier` and `corrector` left `PLACEHOLDERS`; the corrector no longer emits a `not_yet_implemented` note.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-107 - A finding has a severity; a claim is corrected only when the evidence leaves no choice

- **Context:** Blueprint §10: "fix from evidence if unambiguous; else remove". PRD §55: removal, not softening. Different findings call for different responses: advice is never repairable, a wrong number sometimes is, a missing second source is not an error in the claim at all.
- **Options considered:** (a) every failure removes the claim; (b) the pipeline guesses the closest evidence value; (c) each finding code has a configured severity (`block`, `fix`, `downgrade`), a `fix` finding carries an explicit repair (text edit, dropped id, period) only when exactly one cited figure could be meant and the token to replace is written in the sentence, and a `fix` without a repair is a removal.
- **Selected option:** (c), table in `config/verification.yaml`, validated complete at load (a missing code is a `ConfigError`).
- **Reason:** (a) throws away claims a one-token repair would save and hides the cause; (b) is the failure the verifier exists to prevent. The severity table is reviewable data and the repair is a small edit, never a rewrite.
- **Trade-offs:** two cited figures that could both be meant, or a period label not written as `FY2023` or `fiscal 2023`, remove the claim even though a human could repair it.
- **Consequences:** the real recorded-data run corrects mutated figures back to exactly the sound text (30/30 for number, scale and period).
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-108 - A single-source figure is downgraded, not removed; corroboration is searched in the whole store, by origin

- **Context:** The prompt lists "single-source numeric" among the errors to catch. ERROR_LOG R5: ARA-1 requires two independent origins (the stricter of the source's two statements). `fact_checker` already caps a one-origin figure at `unverifiable_single_source`.
- **Options considered:** (a) remove every single-origin figure; (b) ignore it; (c) keep it, mark the claim `downgraded` with a disclosure and cap its confidence (0.75 for a primary origin, 0.5 otherwise), counting independent origins (`config/source_origins.yaml`) among all store records that state the same figure for the same entity, metric and period - not only among the ids the claim cites.
- **Selected option:** (c).
- **Reason:** the figure is sourced, so removing it would delete true content (a net-income figure that only the SEC XBRL feed carries); the reader needs to know it is uncorroborated. A claim cites the figure the synthesis stage settled on while the agreeing providers sit elsewhere in the store, so cited ids alone would call every settled figure single-source.
- **Trade-offs:** a figure with a stale or absent second provider is shown with a lower confidence rather than hidden; two mirrors of one origin never corroborate each other.
- **Consequences:** on the 30 real recorded claims, 28 are corroborated and 2 are downgraded as single-origin; the appendix reports the count.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-109 - Calculations are rerun through the engine from current evidence, only where the record allows

- **Context:** Blueprint §10: "derived numbers recomputed via calculation_engine". A `CalcRecord` keeps inputs, result, formula text and the evidence each input came from, but not every parameter the engine was run with (the margin kind and the years of a CAGR are not stored).
- **Options considered:** (a) trust the stored result; (b) recompute in `verification` with `Decimal`; (c) rerun the real tool with operands taken from the current evidence, inferring the variant by matching the record's formula text, and rerun only the calculation types whose variant is readable (growth, margins, returns, leverage, coverage, efficiency, basis-point delta, ratio); the others are reported as not rerun.
- **Selected option:** (c), adapter `graph/wiring_verify.py::ToolRecomputer` behind a `Recomputer` port; the engine gets its own `IdFactory` so reruns never consume the run's `C<n>` ids.
- **Reason:** (a) is what the verifier exists to avoid; (b) duplicates the audited arithmetic outside it; (c) also detects altered inputs, because the operands are re-read from the evidence store and not from the record. Honest about the gap: a calculation that cannot be rerun downgrades its claim and says so (`recompute_unavailable`).
- **Trade-offs:** all 47 calculations on the recorded set are reproducible today; CAGR and DCF records would not be until the record stores its parameters (TD-174).
- **Consequences:** a stored result the engine does not reproduce, or inputs the engine refuses, remove the claim.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-110 - Unregistered sentences are swept and refused; the verifier says `not_run` when nothing was drafted

- **Context:** the hallucinated number is usually in the prose, not in the structured field; and the drafter is a placeholder until P37, so today no run produces a draft.
- **Options considered:** (a) verify only the registered claims; (b) sweep the draft: figures in every claim's text, and every statement without a claim, turned into a claim when valid and removed when not; (c) pass the node trivially when there is nothing to check.
- **Selected option:** (b), and for an empty input the node returns `verification_status = "not_run"` with a degradation note (never `passed`).
- **Reason:** (a) lets an unregistered sentence carry any number; (c) would let an unverified report read as verified.
- **Trade-offs:** the sweep is deterministic and misses figures written as words (TD-173).
- **Consequences:** `routing.after_verification` still sends `not_run` to the reporter; the P25 skeleton test now expects "no draft report and no claims to verify" instead of a `not_yet_implemented` note.
- **Date:** 2026-10-15
- **Status:** Accepted

## ADR-111 - The classification table lives in `ara`, the dispatcher in `agent`, and the table is data

- **Context:** The prompt puts the classifier in `agent/error_handler.py` and wants the detection rules in `config/error_policy.yaml`. The tool executor (`tools`) must consult the same table when it records an attempt, and Blueprint §13 forbids `tools` from importing `agent`. Before P32 the executor held its own exception-to-outcome type table.
- **Options considered:** (a) classify in `agent` and have the executor take a callback; (b) keep two tables (one in the executor, one in `agent`); (c) put the table loader and classifier in `ara/error_policy.py` (the bottom layer, like `ara/resilience.py`, ADR-020) and keep what *acts* on a classification (dispatch, records, AB-2 reconciliation) in `agent/error_handler.py`.
- **Selected option:** (c). `ara.error_policy.ErrorPolicy.classify*` returns a `Classification`; `agent.error_handler.ErrorHandler` decides the recovery and builds `ErrorRecord`s.
- **Reason:** (a) makes the executor depend on a callback nobody can inspect; (b) is exactly the drift the prompt exists to end. With (c) one table answers "what is this failure" for the executor, the step executor, the LLM layer (P33) and the breaker (P35), and the file the prompt asks for is the single source.
- **Trade-offs:** the module the prompt names (`agent/error_handler.py`) holds the dispatcher, not the table.
- **Consequences:** `ToolExecutor` and `failure_result` take an optional `ErrorPolicy` (the shipped one by default); the executor's `_OUTCOME_BY_ERROR` and `_classify` are gone; a test requires the policy's class to equal the class every exception in `ara.errors` declares.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-112 - `ErrorKind` is finer than `ErrorClass`; `ErrorClass` is not extended

- **Context:** The prompt lists eight classes (transient, quota, permanent-auth, malformed, stale, missing, contradictory, reasoning). `ErrorClass` has five values (PRD §46) and is read by `AraError.transient`, the retry policy, `ErrorRecord`, `AttemptRecord` and the JSON schemas.
- **Options considered:** (a) grow `ErrorClass` to eight values; (b) leave it and add a finer `ErrorKind`, one per Blueprint §9 row, each belonging to exactly one class.
- **Selected option:** (b). The PRD's five classes decide *whether a retry may happen*; the kind decides *which recovery*. 21 kinds: the 12 Blueprint rows (rate limit and quota are one row with two kinds) plus the extensions the code already raises.
- **Reason:** (a) would change a model every earlier prompt depends on for a distinction (auth versus malformed versus stale) that is a recovery question, not a retry question; the Blueprint matrix is organised by recovery.
- **Trade-offs:** two vocabularies; the loader refuses a kind whose class contradicts `class_defaults` and a retried non-transient kind, and a test checks every exception.
- **Consequences:** `ErrorRecord.error_kind` and `AttemptRecord.error_kind` are additive and optional (schemas regenerated).
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-113 - A failed tool call is an error record; "recovered" needs a later success and a named method

- **Context:** AB-2 is recovered errors over total errors (Phase 5 target >= 90 %). Before P32 only a failed *step* produced an `ErrorRecord`, so a tool call that failed and was answered by another tool was invisible to the metric, and nothing marked an error recovered.
- **Options considered:** (a) record only terminal failures; (b) record every failed call and mark it recovered when the call is retried, or any later call in the step succeeds; (c) (b), with the method named and memory counted, settled once at the end of the step.
- **Selected option:** (c). A later success of the same tool is `retry:<tool>`, of another `alternative:<tool>`, memory answering is `memory`; otherwise the error stays unrecovered. The record model already refuses `recovered` without a method and an undisclosed unrecovered error.
- **Reason:** counting only terminal failures would make AB-2 trivially high; counting recovery on optimism would too. The honest definition is mechanical and visible per record.
- **Trade-offs:** coarse: a success that follows an unrelated failure counts as its recovery. Chain-level accounting (retry inside the tool, fallback served) arrives with P33-P34 (TD-180).
- **Consequences:** `StepRun.errors`; the executor node emits every call error plus the step error; the run summary prints "Errors: n recorded, r recovered".
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-114 - The retry policy is tenacity plus three decisions of ours; eligibility comes from the error policy, timing from `config/retry.yaml`

- **Context:** PRD §47 says "tenacity-based wrapper"; the prompt allows "or equivalent". Backoff, jitter and `Retry-After` need an injected sleeper, random generator and clock (no real sleeps in tests), and the policy must know *what* is retryable without a second copy of the Blueprint §9 table.
- **Options considered:** (a) a hand-written loop; (b) tenacity's stock `wait_exponential_jitter` and `retry_if_exception_type`; (c) tenacity's `AsyncRetrying` with our own `retry`, `wait` and `sleep` callables.
- **Selected option:** (c) in `ara/retry.py`. The `retry` callable asks the error policy (a transient kind, within that kind's `retries` and the operation's `max_retries`) and the run's budget; the `wait` callable is `max(backoff, Retry-After) + jitter`; `sleep` is the injected sleeper. tenacity is a declared dependency that nothing used before (ADR-010 forbids unused ones).
- **Reason:** (a) re-implements tenacity and leaves it a dead dependency; (b) cannot express "honour `Retry-After` when larger", "decline a retry the deadline cannot fit" or "classify by our table". The seam (`RetryPolicy`) is unchanged for callers; `run_recorded` is added for the attempt trail.
- **Trade-offs:** the policy decides per failed attempt and caches its plan so the random draw is made once; a call that finally fails raises the original exception with the trail attached as an attribute (a wrapper exception would have broken every `except` clause and classification).
- **Consequences:** `ara/attempts.py` builds attempt records for both the retry policy and the executor's single-attempt path; `RetryRun` and `AttemptGate` join `ara/resilience.py`; `TaskBudget` satisfies `AttemptGate` with a new non-spending `can_attempt()`.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-115 - A retry is another request: it is charged, paced and budgeted like the first attempt, and the per-call ceiling is six

- **Context:** ADR-007 separates logical calls from physical attempts; the provider governor counts requests and credits (ADR-006); the limiter paces (PRD §51). Source A4.3 allows "5 retries", and `max_attempts_per_call` was 5 with a comment saying "ERR-001 allows at most 5 attempts per call".
- **Options considered:** (a) retry inside the tool call as one metered request; (b) charge only the first attempt; (c) check the provider quota, wait for a limiter permit, consume the allowance and count the attempt for every retry; and read "5 retries" literally as six attempts.
- **Selected option:** (c). `ToolExecutor._invoke` consumes the provider's allowance in a `finally` for every attempt, re-checks the quota and re-acquires a permit before each retry; the policy asks the budget (`can_attempt`) before waiting and counts attempts 2 to n (`begin_attempt`). `max_attempts_per_call` is 6.
- **Reason:** (a) and (b) let retrying out-run the pacing and the free-tier allowance (a 429 still moves the provider's own counter); the prompt's own test shows the delays 1, 2, 4, 8, 16, which are five retries, so a ceiling of five attempts made the fifth retry impossible.
- **Trade-offs:** a flaky tool can now spend six attempts of the run-wide attempt budget (still bounded by `attempt_multiplier`); a retry whose quota is spent is refused before it reaches the provider and is recorded as a `budget_exhausted` attempt.
- **Consequences:** `config/budgets.yaml` and `ara/config.py` default to 6; the circuit breaker still hears once per logical call (TD-183).
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-116 - Per-tool connect and read timeouts travel through a context variable and an HTTP request hook

- **Context:** PRD §50 asks for per-tool connect and read timeouts. Tools share one `httpx.AsyncClient`, built once with a single timeout; the manifest already had one `timeout_s` per tool, enforced around the whole attempt by `asyncio.wait_for`.
- **Options considered:** (a) pass timeouts into every tool and every `client.get`; (b) build one client per tool; (c) keep one client, set the timeouts per attempt in a context variable and let a request hook stamp them on each request.
- **Selected option:** (c). `ara.http.request_timeouts(connect, read)` is a context manager; the client's request hook reads it. `ToolSpec` and the manifest gained `connect_timeout_s` (default 5 s) and `read_timeout_s` (default: the per-call ceiling); both are clamped to `timeout_s`.
- **Reason:** (a) touches every tool and a forgotten call silently keeps the shared default; (b) multiplies connection pools and breaks the shared limits. (c) needs no tool change, applies to any request made inside the attempt and is a no-op outside a tool call (LLM and SEC clients keep their own).
- **Trade-offs:** an HTTP call a tool makes outside its attempt (a background task) is not covered; the hook overrides a tool's own explicit per-request timeout.
- **Consequences:** the request-extension values are asserted in tests through a mocked transport.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-117 - A fallback chain is executed as same-tool variants; a served fallback costs the larger of two penalties

- **Context:** PRD §52 and Blueprint §6 give every tool a fallback chain, some links of which are other tools (T01 -> web_search on sec.gov), some alternative endpoints inside a tool, and one memory. The walker must return the same output model, record what it did, charge confidence once and never fake a recovery. Two penalty tables existed (`config/error_policy.yaml` per failure kind, `config/fallbacks.yaml` per step; TD-178). The evidence normalizer extracts by `ToolCallRecord.tool` and expects that tool's shape.
- **Options considered:** (a) call another registered tool and translate its output into the primary's model, with one adapter per pair; (b) call the *same* tool again with other arguments (another provider, no document download), which already returns the primary's output model; (c) both; and for the penalty (i) the sum of the step and the failure, (ii) the larger of the two, (iii) the step alone.
- **Selected option:** (b) and (ii). `agent/fallback_chains.py` executes only variant steps; memory is the step executor's pre-call gate, internal steps are the tool's own and `unimplemented` steps are declared with their debt and never run. A served fallback has `status=fallback`, the primary's tool name, `served_by="<tool>:<step>"`, a `disclosure`, `material` when quality is materially lower, and a penalty of `max(step.penalty, failure.penalty, served.penalty)`.
- **Reason:** (a) means an adapter per pair whose drift would put a wrong-shaped payload under the primary's name where the normalizer would silently read it as something else - the kind of unlabelled substitution CLAUDE.md §0.2 forbids; the variants cover the providers that actually exist (FMP/SEC XBRL/Yahoo/Alpha Vantage; Tavily/DuckDuckGo/GDELT; the transcript's three sources). (i) charges one substitution twice (a timeout that forced a 0.05 step would cost 0.10); (iii) ignores that an outage is worse than a 429; (ii) charges the worse of the two once.
- **Trade-offs:** Blueprint links that need another tool are `unimplemented` (TD-185) and the memory step is not re-run after a failure (TD-186); the chain therefore states what is not built instead of claiming it. The walker is outermost so an injected fault (Challenge 8) is a real failure to it. A *run* budget that is exhausted stops the walk (every later call would be refused identically); a *provider* quota that is exhausted is one more failure and the walk goes on to a different provider. Each variant is a logical call against the run budget.
- **Consequences:** the one re-fetch of a malformed response (Blueprint §9) is executed by the same walker before the chain (TD-184 closed); `ToolResult` gained `disclosure` and `material`; `ErrorHandler.recovered_in_call` records the failures a successful call recovered from (AB-2, `retry:` or `fallback:`); `graph.gap_confidence.call_is_weak` treats a `material` result as weak, so its section carries a `DegradationNote`; `ChainFallbackHook` is the real `FallbackHook`.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-118 - A step is skipped when it would repeat what was already tried, and a missing entity is tried once elsewhere

- **Context:** A chain written as data must not re-ask the source that just failed: `web_search` already tries Tavily, DuckDuckGo and GDELT in one call, and a transcript call already lists all four sources. Separately, a ticker that does not exist fails identically everywhere, but a company FMP lacks may be on SEC (TD-071).
- **Options considered:** (a) walk every step regardless; (b) hard-code which tools have internal chains; (c) describe a variant as an override plus `minus_tried` list arguments, and skip it when what remains is empty or the call is identical; cap variants per failure kind.
- **Selected option:** (c). `minus_tried` removes from the step's list the values the original call or an earlier step used; `requires` names arguments that must be non-empty (XBRL facts need `concepts`); `walk.max_steps_by_kind: {missing: 1}` and `walk.skip_actions` (run stops, replans, reasoning and synthesis failures) bound the walk.
- **Reason:** (a) spends quota and budget on certain repeats; (b) puts config in code. The skip is recorded as an event (`outcome=skipped`, with the reason), so the log shows the chain was considered.
- **Trade-offs:** `missing: 1` means a company that only the third provider carries is not found by the chain; the planner can still name it (`providers`). The caps are judgement (TD-188).
- **Consequences:** `ChainWalker.events` and one `fallback` span per link considered are the record.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-119 - The breaker is per tool, judged per logical call, with a single probe and a cascade rule

- **Context:** PRD §53 / Blueprint §9: CLOSED to OPEN after 3 consecutive failures or more than 50 % of the last 10 calls, a 30 s cooldown, one probe in HALF_OPEN, state in the run and persisted per session, a global signal when many tools fail. The executor already consulted a `CircuitBreaker` seam before the budget and the limiter (P05) and the error policy already says which failure kinds count (`breaker: true`, P32).
- **Options considered:** (a) per tool name; (b) per provider (the discriminator inside a tool's arguments); (c) count attempts or count logical calls; (d) for the ratio rule, judge any number of calls or only a full window.
- **Selected option:** (a), (c) logical calls, and (d) a full window. `CircuitBreakerRegistry` (`agent/circuit_breaker.py`) implements the seam; thresholds are in `config/breaker.yaml` with optional per-tool overrides. `allows` performs the OPEN to HALF_OPEN transition and grants exactly one probe (a lock makes it single under threads and tasks; a probe that never reports is abandoned after `probe_timeout_s`); `state` is a read-only view. `cascade()` is active when at least three different tools are not closed, and the executor node then sets `degrade_reason` once and a `DegradationNote`.
- **Reason:** (a) is what the PRD says and what the planner's `circuit_state` map is keyed by; (b) needs tool-specific knowledge of which argument selects a provider. Counting logical calls means a call that retried its way to success is a success and the retry policy and the breaker do not both punish one outage. (d) with fewer than ten calls "more than half failed" is three early failures, which the consecutive rule already covers.
- **Trade-offs:** a breaker per tool refuses a healthy provider of the same tool (TD-190, TD-187); a restart in the same session keeps the remaining cooldown by recomputing it from wall time; a state file that cannot be read or written is ignored with a warning, never fatal.
- **Consequences:** an open circuit costs no quota, no logical call, no attempt and no retry (the check precedes them); `ResearchState.circuit_state` is published after every step and read by the planner's tool catalog; a transition is a log line and a `breaker` span; the chain walker does not try variants of an open tool.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-120 - The degradation protocol is a report built from what the run recorded; the gap rule is enforced by the verifier

- **Context:** PRD §54 and source A4.3: state which sections are incomplete and why, use the best information available, suggest actions, never fabricate; Data Limitations, completeness flags and confidence downgrades. The gap checker (P26) already wrote one generic note per uncovered section; the report tool (P17) already renders `Not completed` sections and a Data Limitations section from degradation notes. The drafter and reporter nodes do not exist yet (P37).
- **Options considered:** (a) improve the gap checker's notes in place; (b) a model writes the explanation of each gap; (c) a pure function over the recorded state producing a `DegradationReport` (notes, flags, banners, caveat, gap sections, drafter rule), with the texts in `config/degradation.yaml`, applied once at the synthesizer, and a verifier check that removes any claim assigned to a gap section.
- **Selected option:** (c). `agent/degradation.py::build_degradation` classifies each incomplete section (ten gap types, first match wins) from the plan, step statuses, the calls and their error kinds, the circuit states and budget cut-offs; writes the note from the configured text with the tools tried and how each ended; adds, per failed tool, a place a person can look; flags `missing` as `disclosed_gap`; adds a banner per section and an executive-summary caveat when a critical section is incomplete; caps the confidence deduction. `verification/gaps.py` blocks any non-UNCERTAINTY claim in a gap section.
- **Reason:** (a) puts classification in the graph with no access to errors or circuits; (b) a model explaining a failure can invent a cause or a figure, which is the thing to prevent: every word the reader is told is a statement about the run. The enforcement lives in the verifier because a prompt rule alone is a request, and the verifier is the component that already removes unsupported claims (PRD §55).
- **Trade-offs:** the report is a *view*: the state's `degradation_notes` stays the raw event log and the generic notes the protocol replaces are only left out of `DegradationReport.notes`; a replan can remove the step that made a call, so calls are attributed to a section through the producer table (TD-193); a run with no evidence at all makes the executive summary a gap too, because a summary of nothing is invention.
- **Consequences:** `ToolResult`-independent; `report_generator` gained `banners`; `GraphState.degradation`; the run summary prints the report's notes; a new fault profile `all_down` drives the seeded acceptance run.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-121 - The drafter is deterministic: every sentence quotes or restates a record and is registered as a claim

- **Context:** Blueprint §10 says structured claims are emitted *by the drafter* with evidence ids; PRD §44-45 require every statement tagged and cited; CLAUDE.md §0.2 forbids invented figures. Until P37 the `drafter` node was a pass-through, so the verifier (P31) verified nothing in a real run (TD-134, TD-175).
- **Options considered:** (a) a language model writes each section from the evidence, the verifier cleans up; (b) a model writes only connective prose and code writes every figure; (c) code writes every sentence as a quotation or a restatement of one evidence, calculation or synthesis record, with the sentence and its claim made from the same arguments.
- **Selected option:** (c). `agent/drafter.py` (with `draft_facts.py`, `draft_synth.py`, `draft_summary.py`) builds a `ReportDoc` and the registered `Claim`s through one ledger (`agent/draft_book.py`): `ClaimBook.state` refuses an id the run does not hold and takes confidence from the synthesis stage's map (the weakest cited id), never a constant. Figures are written by `agent/draft_format.py` from the recorded `Quantity` in the digits the verifier's tolerance expects. A section the degradation protocol disclosed as a gap gets no block (the structural form of `drafter_rule`, which the node also writes to the trace); a section the run holds nothing for is left empty and, if required, gets a note. Depth scales with the template's page maximum (`config/drafter.yaml`, TD-195).
- **Reason:** (a) and (b) put a model between the record and the reader, which is where a number is misread or invented; with (c) the verifier's job is to check the drafter against the records and a mutation that corrupts a figure is caught (tested). The sentence forms are plain, which costs readability (TD-194) and buys a report that cannot say what the run does not hold.
- **Trade-offs:** the prose is formulaic; trend threads and insights are the synthesis stage's own sentences (P30), split into cited units, not rewritten; qualitative claims stay `unverifiable` when no entailment model is available (offline replay), and the report says so.
- **Consequences:** the real verifier now runs on real drafts (TD-175 closed) and found a defect in P30: the trend-inflection insight stated a difference "in points" that no calculation record held; the verifier removed it and the insight text no longer states it (docs/synthesis.md). A model-written narrative can replace the sentence forms later without touching the ledger.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-122 - Scope and methodology are run records written from recorded state, not claims

- **Context:** PRD §44 lists Scope & Assumptions and Research Methodology as report sections; P37 requires the methodology to name the tools used, fallbacks and memory hits. These sections state facts about the *run*, which no evidence record supports, so a FACT tag (which needs evidence ids) would be a lie and an untagged paragraph would break CLAUDE.md §0.8.
- **Options considered:** (a) tag them UNCERTAINTY so they pass the tag rule; (b) manufacture an evidence record per tool call; (c) treat them like Data Limitations and Sources, which the renderer already writes from recorded state, as verbatim text with no tag because they make no claim about the company.
- **Selected option:** (c). `ReportGeneratorArgs.run_records` (only for `scope_and_assumptions` and `research_methodology`) carries text written by `agent/draft_record.py` from the query, the entities, the disclosed assumptions, each tool's calls and outcomes, the evidence each produced and the report cites, fallbacks with their disclosure, memory hits, failures and the budget. A section supplied both as blocks and as a record is refused; a record for a section the template lacks is refused. `company_profile` gained `research_methodology` (required) so Challenge 1 shows its tools and memory use.
- **Reason:** (a) mislabels; (b) inflates the evidence counts the metrics read. (c) is honest about what the text is, and the same modules that write the other derived sections show the pattern.
- **Trade-offs:** run records are not verified as claims (they hold no figure about the company; their counts are read from the state); the short formats (brief, table, alert) have no methodology section by their templates.
- **Consequences:** the P36 `partial_report_args` report still renders them as `Not completed` unless records are supplied; the reporter supplies them.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-123 - The reporter renders only the verified document; anything else becomes the disclosed-gap report

- **Context:** The verifier returns a corrected document and verdicts; Blueprint §2 puts the reporter after it. An unverified draft must never read as a verified report (P31), and the report generator refuses ungrounded content (P17).
- **Options considered:** (a) render the draft whatever the verifier said; (b) render the verified document, and if verification did not complete or the generator refuses it, render a report with no drafted content and say why; (c) fail the run.
- **Selected option:** (b). `graph/nodes_report.py::reporter` takes `draft_report` only when `verification_status` is `passed`, restores each statement's verified confidence, passes citations, calculations, degradation notes, banners, run records and verification results to `report_generator`, writes `report.md` into the output directory (the runner adds `trace.jsonl`, a copy of the span log, and `state.json`), and publishes `final_report` and `cited_evidence` (AB-1's input; `ToolCallRecord.cited_in_report` cannot be updated because the state reducer keeps the first record, TD-198). A refusal or an unverified draft yields the report with every required section `Not completed` and a note naming the cause. Two changes to the generator came with it: the bibliography groups records that share a document and description (a statement table cited thirty rows of one API response), and the verification section lists claims removed from the draft, which are not in the report but are in the appendix.
- **Reason:** (a) breaks the rule that nothing unchecked ships; (c) loses the audit record of a run that otherwise worked.
- **Trade-offs:** the report counts only the claims it contains, so a block dropped for length leaves verified claims outside it (disclosed under "Omitted for length"); the length control drops thread prose before the table that already shows it (priority 4).
- **Consequences:** the checkpoint allow-list now includes the `verification` models (a read-back state had returned the appendix as a dict); `RunOptions` gained `output_dir` and `seed` (the failure injector's seed, the only randomness in a run); `scripts/run_challenge.py` and `config/challenges.yaml` (the eight queries, verbatim from the challenge prompts) are the runner for P42-P49.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-124 - The evaluation framework is data plus a runner with injected engines; a missing metric is a gap, never a number

- **Context:** PRD §61-§63 and P38: 22 metrics specified with every field, a per-challenge 700-point matrix, the Research Quality Board's 40/35/25 weights, the badge rules, and a runner over a run directory. The source gives the matrix, the weights and the badge sentences but not how metrics feed either; the automated engines are P39 and the judge P40.
- **Options considered:** (a) hard-code metrics and scoring in Python; (b) specifications and scoring as validated YAML with the source's own totals re-added by the loader, engines injected into the runner; (c) compute the cheap automated metrics now.
- **Selected option:** (b). `evaluation/metric_specs.yaml` (loaded and guarded by `specs.py`, including the Error Audit E1 guard: AB-4 stays a ratio), `evaluation/scoring.yaml` (matrix, board, mapping, badge rules) with `scoring_config.py`, `scoring.py`, `badges.py`, and `run_eval.py`, which takes `engines`, a map from metric id to a function `(spec, run) -> MetricResult`. A metric without an engine is `pending` with the prompt that delivers it and `value=None`; an engine result is refused if it is for another metric or outside the expected range; an engine that raises is `not_available` with its reason. Scores average only the metrics that have a value, name the rest and are marked provisional; a dimension with no value has no score; a badge whose data is missing is `not_evaluable`, and a certain failure (one hallucination) is decisive.
- **Reason:** (a) buries the source's numbers in code and makes the mapping unreviewable; (c) is P39's job and would make that prompt vacuous (CLAUDE.md §0.1: one prompt at a time). A silent zero for a pending metric would read as a measured failure; a silent one would read as a pass.
- **Trade-offs:** on a P37 run every metric is pending (the prompt's acceptance sentence expects automated values; they are P39, TD-202). Attainment rules, the metric-to-dimension and panel mapping, and the badge measurability choices are ours, not the source's (TD-201).
- **Consequences:** P39 and P40 add engines without changing the runner, scoring or badges; the `evaluator` graph node stays a placeholder until the engines exist (TD-137); the E1 formula is guarded in the specification, the audit registry and a test.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-125 - The automated metrics read the run's files and decide only from recorded records

- **Context:** P39: deterministic engines for FA-1..5, CO-1..4, AD-2..4, CS-2, CS-4, AB-1, AB-2, AB-4, AB-5, each returning a `MetricResult` with an inputs reference, on hand-built runs and on the P37 output. `evaluation` may import only `ara` (Blueprint §13), so it cannot reuse the verifier's figure reader or the synthesis and tool packages.
- **Options considered:** (a) relax the import contract so engines call the verifier; (b) engines read the run's JSON files with a small figure reader of their own; (c) engines run inside the graph on typed state.
- **Selected option:** (b). `run_view.py` indexes `state.json`; `figures.py` is a deliberate small duplicate of the verifier's reader (TD-206) kept because the evaluator should be an independent check on the verifier, not a reuse of it; thresholds, the document-type to source-type map and the local-tool list are in `metric_config.yaml` (TD-204). An engine that finds nothing to measure returns `None` with the reason. FA-1's independent re-fetch and CO-4's embedding matcher are injected protocols; without them the sample is not taken and the lexical matcher is used, and the result says so.
- **Reason:** (a) weakens a boundary the whole project relies on; (c) would make evaluation depend on the graph and prevent evaluating a finished run later. Independence matters: a metric that shares the verifier's code shares its blind spots.
- **Trade-offs:** several checks are approximations bounded in the specification and TD-205 (support by overlap, usefulness by tool, entities by structure); a heuristic's threshold is a policy default.
- **Consequences:** `run_eval` evaluates a run with all 18 engines from the command line; the judge (P40) adds its engines to the same map; on the Challenge 1 replay 16 metrics are computed, 2 say why they cannot be (no 10-K risk text, no outlook section) and 4 judge metrics are pending.
- **Date:** 2026-10-16
- **Status:** Accepted

## ADR-126 - The judge is a port in `evaluation`, an adapter in `scripts`; a review never changes an automated value

- **Context:** P40: rubric-based judging for AD-1, CS-1, CS-3, AB-3 and the judge parts of FA-3, CO-4, AD-4, CS-2, CS-4, at temperature 0 with the median of three samples, from a model family other than the generator's where possible, cached, with the system identity hidden and the report text treated as untrusted. `evaluation` may import only `ara` (Blueprint 13), so it cannot call the LLM router.
- **Options considered:** (a) let `evaluation` import `agent` (breaks the layering contract); (b) a synchronous `JudgeModel` port in `evaluation`, implemented over the router in `scripts/judge_router.py`; (c) blend each judge review into its auto+judge metric's value.
- **Selected option:** (b), and not (c). Sample `i` goes first to candidate `i` of the `judge` route so the median is across models; a failed sample falls through to the next candidate and the answering model is recorded. The review of an auto+judge metric is attached to the outcome and shown beside the unchanged automated value. Text reaches the judge with the identity redacted, inside one `<document>` block with tags neutralised; an instruction-like phrase is flagged on the verdict, not acted on. AD-1 counts only quotes found in the text. Judgments are cached by rubric, prompt, first-choice model and sample.
- **Reason:** (a) weakens the boundary the evaluator's independence rests on; (c) would invent a weighting between a count and a 1-5 opinion that nothing supports (TD-209).
- **Trade-offs:** a fall-through can put two samples on one model (seen in 4 of 7 verdicts on the first live run, TD-208); a review has no effect on the score yet; exact-quote checking drops paraphrased observations (TD-210).
- **Consequences:** `python -m scripts.evaluate_run <run> --challenge 1 --judge` computes 20 of 22 metrics on the Challenge 1 replay, 2 saying why not; a repeated evaluation reads the cache and makes no call; the gold benchmarks (P41) calibrate the judge.
- **Date:** 2026-10-17
- **Status:** Accepted

## ADR-127 - Gold benchmarks are authored by a person and validated; the system never fills them

- **Context:** P41: a benchmark comparison needs human-written gold summaries (PRD §66), which were not supplied. Writing them from the system's own output, or from memory of the filings, would make the benchmark measure the system against itself or against the model's recollection.
- **Options considered:** (a) generate gold summaries from the evidence store; (b) generate them with an LLM and ask the user to confirm; (c) ship validated empty stubs, a template, a README and a checklist, and make every gold metric `NOT_AVAILABLE` until a person authors them.
- **Selected option:** (c). A `NOT_AUTHORED` stub must carry no content (enforced by the model); an `AUTHORED` summary must have an author, a date, enough facts, themes and risk headings, and an SEC accession number on every numeric fact; a file that breaks a rule is refused with every problem listed. The pairwise judge shows the report in both positions (four samples) and needs both.
- **Reason:** (a) and (b) are circular and would fake the yardstick (CLAUDE.md §0.2); (c) keeps every gold-based number traceable to a person reading a filing.
- **Trade-offs:** the benchmark metrics are empty until the user writes three summaries (about two hours each); the thresholds in `rules.yaml` (5 facts, 3 themes, 3 risks, 0.5 % tolerance) are policy defaults (TD-212); a fact is matched by company, metric name and fiscal label, so a gold metric named differently from the evidence store's does not match (TD-213).
- **Consequences:** the dashboard, report and `--benchmark` run today and show NOT_AUTHORED; the first authored summary turns on BM-1..BM-5 for that company and lets the P40 judge be calibrated (TD-207).
- **Date:** 2026-10-17
- **Status:** Accepted

## ADR-128 - Challenge 1 live-run fixes: token budget, planner rules, memory answers reach the report
- **Decision:** (1) `task_token_budget` rises from 25,000 to 120,000 (revises ADR-007). (2) The planner prompt (now `planner/v2`) must cover every item the request names and fetch at least three fiscal years. (3) A step answered from memory publishes its evidence records and its `MemoryHit` (with `satisfied_step`) to the graph state; the `memory_hits` reducer lets a hit that replaced a call supersede the planning-time recall of the same record. (4) The drafter recognises a company-profile record by document type as well as by tool name. (5) A step that names no company is told, in its step notes, which companies the run is about. (6) The report generator re-checks its page limit after the charts are written.
- **Context:** the first live Challenge 1 runs spent 30,551 tokens in two of nine steps; memory answered a step but AB-4 stayed 0 and the Company Overview was empty ("no evidence"), because substituted records never reached `state.evidence` and the drafter looked only for `source.tool == company_profile`; a calculation step answered "no company was provided".
- **Options considered:** (a) cut steps to fit 25,000; (b) raise the budget and say so; for the scope problem, (c) put tickers on every plan step, (d) tell the model in the prompt only.
- **Selected option:** (b) and (d). (c) was tried first and rejected: it changed the offline rules driver, which reads the `Companies:` line, so a calculation step re-called `financial_data_api` with the same arguments and the duplicate-call guard (correctly) stopped it, degrading three replay reports.
- **Reason:** nothing was faked to pass: memory evidence is the same stored record, shown with its stored provenance (`source.tool` stays the memory tool). AB-4 rose from 0 to 0.4 on the live run only because memory really replaced a call.
- **Trade-offs:** one live run now uses over half of Groq's 200,000-token day (TD-004); a profile record is recognised by `doc_type`, so a profile stored under another type would still be missed.
- **Consequences:** tests added for the reducer, the prompt scope note and a memory-served profile in the drafter; prompt pin updated to `planner/v2`.
- **Date:** 2026-10-19
- **Status:** Accepted

## ADR-129 - Challenge 1 rework: a stored profile stands in only if it holds officers; text records keep their scope
- **Decision:** (1) Memory may replace a `company_profile` call only when a kept passage carries the `executive_officer` scope (`recall.yaml` `must_include_scope`); otherwise the live tool runs. (2) A text record is stored with its scope in the chunk type (`evidence_text:<scope>`) and recalled with that scope restored. (3) `ara.figures.extract_numbers` no longer treats the start of a text as following a currency symbol.
- **Context:** run 9 answered `company_profile` from memory without officers, and the duplicate-call guard then blocked the live call, so no executives reached the report. Run 10 recalled officers but the drafter builds its executives table from `scope == executive_officer`, which memory dropped, so one officer was printed as the "company description". Run 11 crashed: a recalled officer text starting with a number gave a figure with empty text (`"" in "$€£¥"` is true).
- **Options considered:** (a) lower the memory TTL; (b) have the drafter recognise officers by their wording; (c) keep the scope on the record.
- **Selected option:** (c) with (1). (a) hides the defect; (b) infers a role from prose.
- **Reason:** run 12 delivered five officers from the 10-K, each cited. Nothing was faked: the officers are the live tool's records.
- **Trade-offs:** earlier text records have no scope, so a profile stored before this change is not reused once and is re-fetched (AB-4 was 0 on run 12 for that reason, and latency rose); the first run after a change pays for it.
- **Consequences:** tests added (scope round trip, officerless profile refused, leading-number figure). TD-219.
- **Date:** 2026-10-20
- **Status:** Accepted

## ADR template
ADR ID · Decision · Context · Options considered · Selected option · Reason · Trade-offs · Consequences · Date · Status

## ADR-130 - Challenge 2 rework: fiscal quarters from SEC's year end, planner v3, an earnings drafter
- **Context:** Run 1 reported FY2025 annual figures; the quarter table, when first built, labelled Apple's June quarter FY2026Q4 because `derive_label` inferred the fiscal year-end month from the newest quarter's end. There was no consensus, guidance or call section, and the 8-K stand-in for the paywalled transcript was not disclosed.
- **Options:** (a) infer the year end from the data; (b) read `fiscal_year_end` from SEC submissions; (c) parse press consensus into numbers to compute a beat or miss.
- **Selected:** (b), planner v3 (earnings requests fetch quarterly statements), and `agent/draft_earnings.py` configured in `config/drafter.yaml`. Consensus is quoted, not parsed (c is rejected: `extract_web` reads no figure from a snippet because it gives no period, so a computed beat or miss could not be tied to the quarter).
- **Trade-offs:** no numeric beat or miss; every gap (consensus, guidance, transcript, quarterly figures, year end) is stated as an UNCERTAINTY.
- **Consequences:** TD-220 closed, TD-222 opened. The `earnings_transcript` unlock (`unlock_after: {challenge: 2}`) was already in the manifest for progression mode (ADR-012), so no new entry was needed.
- **Date:** 2026-10-20 - **Status:** accepted.

## ADR-131 - Challenge 3: a risk register drafter, engine ratios, risk-factor scope
- **Context:** Challenge 3 run 1 quoted raw excerpts, had no taxonomy or register, no quantification (AD-3 0), no executive summary. Later runs showed that the model-written executor read only the filing outline or 5,000 characters of the risk section, sent `metrics: []` to `financial_data_api`, and that the audit report and accounting notes carried risk cues.
- **Options:** (a) let the model write the register; (b) a deterministic drafter over recorded evidence and calculation records; (c) parse severity from text.
- **Selected:** (b). Categories come from configured keyword cues on each factor's heading sentence (method and limits stated in the report); severity is the count of independent signals (dated news about the same risk, engine indicators for its category), labelled INTERPRETATION with its assumptions; ratios are requested from the calculation engine in `synthesis/derived.py`; risk-factor chunks carry `scope=risk_factors`; the planner prompt names the section and size. (a) and (c) would write claims no record supports.
- **Trade-offs:** keyword mapping can misplace a factor; indicators are attached by category, not by causal link; the number of factors retrieved still depends on the executor (12 in run 6, 1 in run 5, 0 in run 2).
- **Consequences:** TD-223 opened; planner prompt versions v4-v8 (the prompt is at its length ceiling of 2,500 characters).
- **Date:** 2026-10-21 - **Status:** accepted.

## ADR-132 - Challenge 4: segment comparison from filed segment notes
- **Context:** Challenge 4 runs 1 and 2 stopped at a `calculation_engine` plan step that called no tool, a segment looked like the whole company to the engine, only one fiscal year of a segment was available (no growth), and the title named "AWS".
- **Options:** (a) let the model write the comparison; (b) a deterministic segment drafter over filed segment figures, with growth and margin from the engine; (c) estimate Azure revenue from MD&A growth percentages.
- **Selected:** (b). Separate `SegmentRevenue` and `SegmentOperatingIncome` metrics, the prior-year figure from the same segment note, `agent/draft_segments.py`, planner v9 (no engine step: derived calculations run in synthesis). Market share is quoted from third-party pages and never computed; (c) is rejected because Azure is not a disclosed segment and an estimate would be an invented number.
- **Trade-offs:** Microsoft's comparable is Intelligent Cloud, which is wider than Azure, and its year ends six months later; both are stated in the report. Market-share sources disagree and are shown together, tier 5.
- **Consequences:** TD-224 opened; planner prompt fingerprint re-pinned.
- **Date:** 2026-10-21 - **Status:** accepted.

## ADR-133 - Challenge 5: test both halves of a premise; claim ledger and conflict log from records
- **Context:** Challenge 5 run 1 had no sentiment evidence (the sentiment model was reloaded on every retry), no revenue or net income (so an empty executive summary), no test of the "struggling" claim, and cross-source text that paired growth with unrelated quotes. Later runs showed the alignment of tone and figures printed as a bare period label, and the verifier removing sentences that stated a derived mean score.
- **Options:** (a) let the model write the investigation; (b) a deterministic drafter that tests premise 1 against engine growth records and premise 2 against dated news claims and the tone of scored coverage; (c) lower the alignment rule's neutral band so the engine reports a divergence.
- **Selected:** (b). Claims are news sentences containing configured cues; operating claims are tested, market claims are logged as not testable from filings with a cause class and rule; coverage tone is counted, with the mean in a table only. (c) is rejected: a threshold chosen to produce a finding would be an invented result.
- **Trade-offs:** cue matching is crude (a bullish "price prediction" headline can be classed as a valuation claim); cause classes are assigned per dimension, not discovered; aggregate statements cite many records, which FA-2 scores harshly.
- **Consequences:** TD-225 opened; planner prompt v10; the template plan's `calc` step lists `financial_data_api` first; `FinBertScorer` loads once across retries.
- **Date:** 2026-10-21 - **Status:** accepted.

## ADR-134 - Challenge 6: the assumed reading supplies the entities; a many-company plan is fitted to the token allowance
- **Context:** "What's happening with the banks?" is decided correctly (assume the six US large-cap banks, five assumptions disclosed), but the decision never reached the run: state held one sector entity, so the model plan researched a company called "Banks" and later runs gave only one bank any figures. JPMorgan also resolved to its note ticker `AMJB`, because the cache wrote the SEC ticker table with sorted keys and the "first listed ticker" rule then picked `AMJB` over `JPM`. A plan of one step per bank spent the whole 120,000-token allowance on four banks.
- **Options:** (a) raise the token allowance for many-company requests; (b) cap the scope by a plan-time estimate of token cost, drop the least important steps and say which; (c) let the run exhaust the allowance and disclose the shortfall.
- **Selected:** (b). The assumed reading's resolved companies replace a bare sector placeholder in state; the ticker table is cached as an ordered list; the validator rejects a plan whose financial step covers more than two companies (a company with no step is a named warning, since a budget cut may have dropped it); `fit_budget` estimates tokens (`planning.yaml: token_estimate`, 15,000 overhead + 13,000 per step, measured on live runs) and prunes lowest priority first, last company first, naming each pruned step. (a) is rejected because the free tiers cap the day (Groq 200,000 tokens, Gemini quota); (c) is what runs 2 and 4 did.
- **Also:** `financial_data_api` no longer rejects metric names the statement lacks (`eps`, `operatingMargin`): it fetches the known names, or the whole statement when none is known, and a note says so. The model repeated the rejected names five times in a row and lost every figure. The `disambiguated_analysis` template now requires the sections the analyzer config lists (risk assessment required, company overview optional).
- **Trade-offs:** the token estimate is a measured constant, not a prediction; with 120,000 tokens the plan covers news, regulatory and four banks, and the other two are named in the pruning record.
- **Date:** 2026-10-22 - **Status:** accepted. P47 itself is BLOCKED (see TD-226).

## ADR-135 - Challenge 7: memory is a source of evidence; the sector is decided by SIC code; the seed corpus is verbatim filing extracts
- **Context:** "Based on the companies you've already researched ... the technology sector" names no company. Run 1 produced empty sections: `vector_db_search` output was not evidence, the sector entity had no ticker, and a stale "web and news only" assumption was applied.
- **Options:** (a) list technology tickers in config; (b) take every ticker memory holds; (c) take the held tickers whose SEC SIC code is in configured ranges, disclose what was left out. For the seed corpus: (d) have a model summarise filings; (e) store verbatim extracts.
- **Selected:** (c) and (e). Recalled passages become evidence with their original source, date and tier, and are never written back (`from_memory`). The scope is capped at 8 companies, researched ones first; adjacent SIC codes (3711, 5961) are included and labelled with the reason. A scripted recall step (no model call) searches each company on three topics with the ticker as a hard filter. Themes are keyword-cue matches that need support from at least two companies; stance cues give divergences. The seed corpus is 10-K business, risk-factor and MD&A text fetched by ARA-1's own SEC tool, `corpus=seed`, `verified=false`: no model writes it, so it cannot be invented.
- **Also:** `scope_of` and `TEXT_CHUNK` moved to `ara.models.recall` so `synthesis` need not import `memory` (layering contract).
- **Trade-offs:** keyword themes are transparent and cheap but shallow (AD-1/AD-2 stay 0); the SIC ranges and adjacent list are reviewed defaults (TD-227); seeded evidence is long and slows verification (TD-228).
- **Date:** 2026-10-22 - **Status:** accepted.

## ADR-136 - Challenge 8: the injector is a gate inside each attempt, and a stale failure with no data walks the fallback chain
- **Context:** `FaultInjector` wrapped `ToolExecutor`, so an injected fault bypassed retry and the circuit breaker; P49 requires retries with backoff, breaker trips and fallbacks to be exercised by the injection. Run 1 also showed a stale failure with no payload ended a call (the policy action "use it, flagged" had nothing to flag), leaving Financial Analysis empty.
- **Options:** (a) keep the outer wrapper and call retry from it; (b) wrap each tool in the registry; (c) a `FaultGate` protocol the executor consults inside its attempt.
- **Selected:** (c) (`tools/fault_gate.py`, `ToolExecutor(faults=...)`). One RNG draw per physical attempt, so the rate configured is a per-attempt rate; a cache hit never reaches the gate. The `challenge_8` profile adds the 10% baseline (ledger B-17) on the other network tools. The fallback walker walks when the action is "use flagged" and the failed result has no data. The report lists each failure and a fallback's confidence reduction. The failure log is counted from the trace.
- **Trade-offs:** injected auth, malformed and stale faults are not retried by policy, so retries engage for about half of what is injected; fallback variants of a struck tool are struck too, so a 50% rate can exhaust a chain. Both are properties of the experiment, reported as such. `tools/executor.py` was 603 lines (over the 600 hard stop) and was trimmed to 597 with the change.
- **Date:** 2026-10-22 - **Status:** accepted.

## ADR-137 - Stress and admission: a bounded priority queue, provider billing at the start of an attempt, one memory writer at a time, per-task logs, a replay farm
- **Context:** P50 asks what happens when a request arrives while another runs and whether five tasks stay apart. A probe of five simultaneous offline runs of one request gave five different reports (15.5k-17.5k characters) with SEC calls failing as `ConnectError`: each run opened its own global HTTP patch (they unpatched one another as they finished), shared recordings are served once, and every run reconfigured one process-wide log stream. Tests then showed two defects in shared resources: the quota governor checked an allowance at admission but billed after the tool returned (with two requests left, five callers all passed and five reached the provider), and five tasks writing one passage to memory stored one record but four were told `created`.
- **Options:** for admission: (a) unbounded concurrency; (b) a semaphore; (c) a bounded line with priority, refusal when full, a wait limit. For the quota: (d) a lock around the pipeline; (e) bill in the step that checks. For memory: (f) per-hash locks; (g) one writer at a time. For logs: (h) one file for all runs; (i) route by task context.
- **Selected:** (c), (e), (g), (i). `agent/run_queue.py`/`config/scheduler.yaml`: five run slots (NFR-005), a line of ten, most urgent first then arrival order, nothing running is preempted, a full line gets `QueueFullError` at once and a wait over 600 s gets `QueueTimeoutError` (both transient `AdmissionError`s). The executor bills an attempt (`consume`) in the same synchronous step as `check` (the first attempt in `_check_budget`, a retry in the attempt itself), so overlapping callers cannot share an allowance; a failed attempt is still billed. `SemanticMemory._write` runs under one `asyncio.Lock`. Log lines are routed to the current task's `run.log` through a context variable (`ara.logging.routed_to`), and the offline replay installs one patch with a private recording pool per run (`replay_farm`). `--progression --completed N` turns on the registry's progression mode, which existed but could not be reached.
- **Trade-offs:** the queue sizes and the wait limit are my defaults (the source gives none). Billing at the start over-counts an attempt that the limiter or the deadline then refuses (conservative; no refund). One memory writer at a time serialises writes; they are few and short. Progression gates the tools an agent can choose, not the calculation engine that the synthesis stage calls directly (TD-233).
- **Consequences:** TD-230..TD-233 opened. The replay is deterministic, so a concurrent run equals the same request run alone (tested).
- **Date:** 2026-10-23 - **Status:** accepted.

## ADR-138 - The architecture specification is a checked artefact: diagrams and appendices generated from the code, counts and names verified by a script
- **Context:** A hand-written architecture document drifts from the code it describes; the Blueprint already did (it still describes the evaluator as a graph stage, and the node count and module list changed many times). P54 requires the final document to match the code.
- **Options:** (a) write the document by hand and review it; (b) generate the whole document from the code; (c) write the narrative by hand and generate everything that is a list or a count, then check the rest with a script.
- **Selected:** (c). The two diagrams are Mermaid sources generated by `scripts/build_architecture.py` from `graph.build` (the edge tables), `graph.nodes`, `tools/manifest.yaml`, `config/budgets.yaml` and the file system, rendered to SVG and PNG with the Mermaid CLI. The decision index, configuration index and module index are regenerated between markers. `scripts/check_architecture.py` fails when a module, tool, node, span kind, configuration file or decision is not named, an appendix is stale, a stated count (nodes, tools, metrics, error kinds, span kinds, decisions) is wrong, a diagram source is stale or a rendering is missing, or the text is under 5,000 words; `tests/unit/test_architecture_doc.py` runs it in the suite. `graph/build.py` gained `CONDITIONAL_EDGES` as the single source of the conditional topology, used by the builder and guarded by a test against the compiled graph.
- **Trade-offs:** the narrative can still be wrong in ways a name-and-count check cannot see; the module check proves a module is named, not that it is described correctly. The document states the evaluator placeholder (TD-137) rather than the Blueprint's version.
- **Date:** 2026-10-23 - **Status:** accepted.

## ADR-139 - The trace gallery is chosen by rule from recorded spans; a behaviour no trace shows is reported as missing
- **Context:** P52 asks for 5-8 annotated traces of eight behaviours. Choosing them by hand invites picking the prettiest run, and a gallery that always has all eight behaviours would have to invent the one the runs never produced: no recorded run tripped the circuit breaker (TD-229).
- **Options:** (a) pick by hand and write the annotations; (b) pick by rule from the spans and compute every annotation, with only the commentary drafted; (c) as (b) but fill an empty criterion with the closest trace.
- **Selected:** (b). `scripts/trace_select.py` scores each trace for each behaviour from its spans and gives the behaviour its best trace (a tie goes to a trace not yet chosen); one trace may show several behaviours and is then shown once. `scripts/build_trace_gallery.py` renders the Thought -> Action -> Observation timeline, the summary table and the key spans, each with span IDs, and writes a redacted copy of each trace to `results/traces/curated/` (the raw traces stay uncommitted). A criterion no trace satisfies is listed as such. Output passes the central redaction filter and then a key-pattern check that stops the build. Commentary is generated from trace facts and marked `DRAFT - USER REVIEW REQUIRED`.
- **Trade-offs:** the scores are my definitions (for example "good tool selection" needs at least five tools the agent itself chose, all steps done, no failed fallback chain, no duplicate call, and ranks by evidence per chosen call). The `thought` span records the chosen tool and whether memory was checked first, not free-text reasoning, so the timeline shows decisions, not reasons. The gallery has 6 traces and 7 of 8 behaviours; the breaker trip is absent. The "poor decision" section quotes the optimization log but does not claim that the trace and the logged defect are the same event.
- **Consequences:** TD-234 opened. The gallery rebuilds from the committed curated copies in a fresh clone (`load_traces` falls back to them); `--check` fails when the document is stale.
- **Date:** 2026-10-23 - **Status:** accepted.

## ADR-140 - Optimization pass: narrow the executor's tool list to the step's candidates, reuse entailment answers within a run, split the executor
- **Context:** P51 asks for measured improvements without gaming. The saved runs show the executor spends 92% of the recorded tokens, a verification pass re-asks the entailment model about unchanged claims, and `tools/executor.py` sat at 597 of 600 lines (TD-231).
- **Options:** (a) shrink tool descriptions by hand; (b) list only the step's candidate tools in the system prompt; (c) route the executor to a cheaper model; for the verifier: (d) judge claims concurrently, (e) stop at the first supporting passage, (f) reuse answers to repeated questions.
- **Selected:** (b), (f) and the executor split. (a) risks losing the enum choices that fixed live failures; (c) changes quality in ways the saved runs cannot show; (d) cannot beat the provider's rate limit; (e) would stop looking for a contradiction after the first support, which lowers verifier strictness and is refused (P51 rule 4).
- **Trade-offs:** (b) assumes the model only needs the tools it may use; the prompt already says so, and none of 83 recorded choices left the candidates, but a model that ignored the rule would now have no description for an out-of-candidate tool. (f) assumes the same question gets the same answer, which a temperature above zero would not guarantee; the pipeline still verifies the quote on every use. The live evidence is one run of one challenge.
- **Consequences:** TD-231 closed for the executor (456 lines); TD-235 opened. `scripts/prompt_size.py` and `scripts/compare_runs.py` reproduce the numbers.
- **Date:** 2026-10-23 - **Status:** accepted.

## ADR-141 - The final evaluation report is generated from the metrics files, evaluates the badges across challenges, and reports gaps as gaps
- **Context:** P53 asks for all 22 metrics for all 8 challenges, targets against actuals, scores, badges with evidence, honest failures, every number traceable. `run_eval` computes metrics and scores per run, but the badges are cross-challenge and `metrics.json` carries them empty; three challenges also lacked judged metrics because the judge was rate-limited.
- **Options:** (a) write the report by hand from the dashboard; (b) generate it from the metrics files and call `evaluate_badges` over the eight evaluations; (c) as (b) and re-score the three challenges whose judged metrics are missing.
- **Selected:** (c). `scripts/build_final_report.py` (rendering) and `scripts/final_report_data.py` (loading, badges, tool evidence) write `docs/evaluation_report_final.md`; a test compares every matrix cell with its metrics file and the committed document with a rebuild. Challenges 3, 5 and 8 were re-scored on the same runs.
- **Trade-offs:** Full Stack counts a tool only if an executor `tool_call` span shows it returning data, so `vector_db_store`, `calculation_engine`, `report_generator` and `fact_checker` (used by the pipeline stages, not chosen by the agent) leave the badge not awarded; the source's wording ("the agent successfully uses all 12 tools") could be read either way and the choice is the author's (TD-236). Re-scoring lowered three challenges' matrix points; the earlier higher numbers excluded metrics that could not be computed. The judge is not deterministic (Challenge 3's AB-3 moved 3 to 4).
- **Consequences:** TD-236 opened. The Memory Master badge is not awarded (AD-2 is 0 in both Challenge 7 runs); Resilience and Insight Generator are not evaluable on provisional scores.
- **Date:** 2026-10-23 - **Status:** accepted.

## ADR-142 - Close the audit's gaps: the evaluator runs in the graph, long test modules share a support module, a fast test subset, blueprint entry points
- **Context:** The P56 audit found the `evaluator` graph node a placeholder (TD-137), 17 files over the 600-line hard stop, an offline suite of about 26 minutes against the PRD's 5, the blueprint's named test and schema paths missing, stale traceability rows, and a live test that the repository's own socket guard blocks.
- **Options:** for the evaluator: (a) leave it a separate script; (b) run the automated engines in the node on in-memory artefacts; (c) also run the judge and the benchmark there. For long test modules: (d) delete tests; (e) split them with a shared support module; (f) leave them. For the 5-minute target: (g) fewer tests; (h) a marker for the slow ones and a fast subset.
- **Selected:** (b), (e), (h). `graph/nodes_eval.py` reads the report file, the state as the state file would hold it and the spans so far, runs `automated_engines()` through the new `evaluate_artifacts`, and publishes `state['metrics']`; the memory writer stores them in the episode. A test shows the values equal those `scripts/evaluate_run.py` computes afterwards. The judge (a model call per sample), the benchmark and the cross-challenge badges stay outside the run: (c) would spend free-tier quota on every run. Sixteen test modules were split mechanically (helpers and fixtures to `<name>_support.py`, tests over `<name>.py` and `<name>_more.py`) with the collected test ids checked equal before and after. `agent/plan_validator.py` gave `fit_budget` to `agent/plan_fit.py`.
- **Trade-offs:** the evaluator sees the trace up to itself, so its own and the memory writer's spans are not counted (the values were identical on the offline replay). The in-run metrics are the automated ones only; AD-1, CS-1 and CS-3 stay for the script. Importing fixtures from a support module needs ruff's F811 off for tests. Thirty-one production files still exceed 400 lines (TD-237); only the hard stop is met.
- **Consequences:** TD-137 closed, TD-231 closed for the executor, TD-236 narrowed (badges remain cross-challenge by nature), TD-237 opened. `make test-fast` runs the offline suite without the `slow` and `stress` groups.
- **Date:** 2026-10-23 - **Status:** accepted.

## ADR-143 - Submit with the partial challenge results accepted as documented limitations; README leads with measured results and a trace-drawn animation
- **Context:** After P57 the audit still lists Challenge 8's acceptance (AB-2 0.9, 15-20 pages, a statistically measured failure rate), partial acceptance on Challenges 2, 3, 4 and 6, latency under five minutes, and the 400-line guideline as unmet. Closing them needs more live free-tier runs and new data work. The author decided on 2026-10-23 to submit now and improve later with a better model. The README began with a prose description and no results, and its license section was a placeholder.
- **Options:** (a) keep working until every REQUIRED item passes; (b) submit with the gaps recorded as accepted limitations; (c) hide or soften the gaps in the README.
- **Selected:** (b), with the opposite of (c). The gaps stay in `FINAL_AUDIT_REPORT.md` as FAIL and PARTIAL, in `docs/TECHNICAL_DEBT.md` (TD-238), and in a plain "did not reach its target" paragraph at the top of the README. The author's acceptance is a recorded waiver, not a PASS: the audit's verdicts are unchanged. The README now opens with a GIF drawn from a real committed trace (`scripts/make_demo_gif.py`, so it can be regenerated, not a mock-up), a results table whose every row cites its file, and the author and status line; the license section states that no open-source license is granted (all rights reserved) until the author adds a `LICENSE` file.
- **Trade-offs:** the PRD's acceptance ("all REQUIRED items PASS") is not met, so P57 is marked COMPLETED under the waiver and the project is described as submitted with limitations, not as complete. The GIF shows node order and counters from the Challenge 1 run, whose trace pre-dates the in-graph evaluator (it shows the evaluator node as a no-op).
- **Consequences:** TD-238 opened. Improving the partial challenges later needs live quota and is not scheduled.
- **Date:** 2026-10-23 - **Status:** accepted.
