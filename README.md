# ARA-1: Autonomous Financial Research Agent with Multi-Source Synthesis

<p align="center">
  <img src="docs/assets/demo.gif" alt="The 19 nodes of the research graph lighting up in the order they ran on the live Microsoft profile, with tool-call and evidence counters" width="860">
</p>
<p align="center"><sub>One real run, drawn from its own trace: the nodes of the research graph in the order they ran
(live Challenge 1, Microsoft profile). <code>python -m scripts.make_demo_gif</code> redraws it from any trace.</sub></p>

**Author:** Ayush Modi · ZeTheta Project 1A · built 29 September to 23 October 2026 · **Status:** submitted with documented limitations (see [Limitations](#13-limitations) and [`FINAL_AUDIT_REPORT.md`](FINAL_AUDIT_REPORT.md))

ZeTheta Project 1A. ARA-1 takes a research question about a company, a sector or an event, plans the
research, calls twelve tools (SEC filings, financial data, earnings transcripts, news and web search,
company profiles, peer comparison, a calculation engine, a vector memory, a fact checker, a report
generator), synthesises what they return and writes a cited report. Every statement in the report is
tagged **FACT**, **CALCULATION**, **INTERPRETATION** or **UNCERTAINTY**, is tied to a record the run holds,
and has been checked by a verifier. What could not be found is disclosed in the report, never invented.

> **Disclaimer.** ARA-1 produces research output, **not investment advice**. It never issues
> recommendations or price predictions. Scenario analysis is labelled INTERPRETATION with its
> assumptions stated.

## Results at a glance

Every number below is read from a file in this repository; the file is named in the last column.

**The build**

| | |
|---|---|
| Code | 441 production modules, 74,111 non-blank lines of Python; 44 configuration files |
| Tests | 297 test modules; **7,598 passing**, 63 live tests skipped without keys; **93% line and branch coverage**; a fast subset of 7,239 tests runs in 4 min 30 s (`make test-fast`) |
| Architecture | 12 tools, a 19-node LangGraph pipeline, 3 memory layers, an 11-stage verifier, 22 metrics, 62 JSON schemas |
| Engineering record | 143 architecture decision records, 237 technical-debt entries, a 9,550-word architecture specification with generated diagrams |
| Source document | 7 deliberate errors found, each with evidence and a guard test (`ERROR_LOG.md`) |

**What the eight live challenge runs measured** (`docs/evaluation_report_final.md`, generated from the metrics files)

| | Result | Target |
|---|---|---|
| Numerical accuracy (FA-1) | **100%** in 8 of 8 runs | above 98% |
| Untraceable claims (FA-5) | **0** in 8 of 8 runs; Zero Hallucination badge awarded | 0 |
| Section coverage (CO-1) | **100%** in 8 of 8 runs | 100% |
| Citation accuracy (FA-2) | mean 95.2%; target met in 5 of 8 | 100% |
| Claims checked by the verifier | 320 across the eight reports, backed by 845 evidence records and 100 logged tool calls | n/a |
| Score on the source's 700-point matrix | 528.8 (provisional: some metrics could not be computed) | 700 |
| Research quality (board-weighted) | 0.70 to 0.82 | n/a |
| Under 50% injected failures (Challenge 8) | the report was still produced; quality 0.755 against 0.784 for Challenge 1 (96%); error recovery 0.80 | 0.90 |
| Offline replay | all eight challenges run end to end with no network and no key; the automated metrics of every committed run recompute exactly from its artefacts | n/a |
| Optimization pass | executor tokens per turn 3,966 to 1,466 in one live re-run (the plans differed; see `docs/optimization_log.md`) | n/a |

**What did not reach its target, stated plainly:** end-to-end latency is under five minutes in 1 of 8 runs (mean about 13 minutes,
dominated by free-tier rate limits); the insight metrics AD-1 and AD-2 miss their targets in every challenge; Challenge 8 misses its
error-recovery and report-length targets; Challenges 2, 3, 4 and 6 are met with gaps that each report discloses. These are known,
logged (`docs/TECHNICAL_DEBT.md`) and left for a later iteration.

## Contents
1. [What it does](#1-what-it-does) · 2. [Architecture in one page](#2-architecture-in-one-page) ·
3. [Prerequisites](#3-prerequisites) · 4. [Setup from a clean clone](#4-setup-from-a-clean-clone) ·
5. [API keys](#5-api-keys) · 6. [Quick start](#6-quick-start) · 7. [CLI usage](#7-cli-usage) ·
8. [Running the eight challenges](#8-running-the-eight-challenges) · 9. [Tests and checks](#9-tests-and-checks) ·
10. [Repository structure](#10-repository-structure) · 11. [Key documents](#11-key-documents) ·
12. [AI tools used and for what purpose](#12-ai-tools-used-and-for-what-purpose) ·
13. [Limitations](#13-limitations) · 14. [The Error Audit](#14-the-error-audit) · 15. [License](#15-license)

## 1. What it does

- **Plans and executes research.** A hybrid of Plan-and-Execute and a bounded ReAct loop per step: the
  planner covers the question, the executor adapts to each result, and a gap checker decides whether to
  continue, replan or write up.
- **Synthesises several sources.** Evidence is normalised to one form and tiered by source reliability;
  conflicts are detected, explained and resolved by ordered rules, never by averaging.
- **Remembers.** Short-term context management, a long-term vector memory of verified findings, and an
  episodic memory of lessons from earlier runs.
- **Survives failure.** Retries with backoff and jitter, fallback chains, per-tool circuit breakers,
  graceful degradation with disclosed gaps, and a seeded failure injector that tests all of it.
- **Verifies before it reports.** An eleven-stage verifier checks numbers, citations, periods and
  entities, repairs or removes what fails, and removes any investment recommendation.
- **Measures itself.** 22 metrics, an LLM judge, benchmarks and badges (`results/evaluation_report.md`).

All eight challenge scenarios have been run live; their reports, metrics and write-ups are in `results/`
and `docs/challenges/`. Several acceptance targets are not met and are reported with their numbers
(see [Limitations](#13-limitations)).

## 2. Architecture in one page

![Layers of the system](docs/architecture_diagram.png)

A request enters through the `ara` command line or the challenge runner and is admitted by a run
scheduler. A LangGraph graph of 19 stateless nodes drives the run (`intake`, query analysis,
disambiguation, memory recall, planning, a step loop of `executor`, evidence normalisation and gap
checking, then synthesis, drafting, verification, reporting and a memory write). Services are injected
through one runtime object, so the same graph runs live, on recorded HTTP, or against scripted models in
tests. Tools go through one pipeline (validate, cache, circuit breaker, quota, rate limit, timeout and
retry, output check) and fail loudly rather than return a plausible payload.

The full description, with both diagrams, the decision index and the module index, is in
[`docs/architecture_specification_final.md`](docs/architecture_specification_final.md). The research graph:
[`docs/architecture_graph.png`](docs/architecture_graph.png).

## 3. Prerequisites

- **Python 3.11 or newer** (developed on 3.13). Check with `python --version`; on Windows use the `py`
  launcher (`py -3.13`).
- **Git** and about **2 GB of disk**: the virtualenv measures 1.4 GB (PyTorch, Chroma, sentence-transformers); the first live run downloads the local models (embedder, sentiment, re-ranker), which add more.
- **GNU Make** is optional; every `make` target below has the plain command beside it.
- **Network**: needed for installing dependencies and for live runs. Offline replay and the test suite
  need none.
- Optional, to regenerate the diagrams: the Mermaid CLI (`npm install -g @mermaid-js/mermaid-cli`).

## 4. Setup from a clean clone

```bash
git clone <repository-url> ara-1
cd ara-1
python3 -m venv .venv                       # Windows: py -3.13 -m venv .venv
. .venv/bin/activate                        # Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"           # = make install
cp .env.example .env                        # Windows: copy .env.example .env
```

`.env` is gitignored and must never be committed; `.env.example` holds placeholders only. You do **not**
need any key to run the offline replay or the tests. Live runs need the keys in the next section.

`scripts/verify_readme.sh` follows these steps from a fresh clone in a temporary directory with an empty
model cache, runs a quick offline test set and an offline-replay report, and checks the result.

## 5. API keys

Put the values in `.env`. Every limit below was verified on 2026-10-01 and is sourced in
[`docs/API_VIABILITY.md`](docs/API_VIABILITY.md); free tiers drift, so check before a live session
(`ARA_LIVE=1 python scripts/verify_quotas.py`).

| Variable | Needed for | Free tier (verified) | Get one at |
|---|---|---|---|
| `GOOGLE_API_KEY` | Gemini, one of the two LLM providers | per-project limits, not published per model; visible only in AI Studio | <https://aistudio.google.com/apikey> |
| `GROQ_API_KEY` | Groq, the other LLM provider | 30 req/min, 1,000 req/day, 8,000 tokens/min and 200,000 tokens/day per model | <https://console.groq.com/keys> |
| `SEC_CONTACT_EMAIL` | SEC EDGAR (mandatory User-Agent) | free, no key; 10 req/s per IP (ARA-1 uses 5) | your own address |
| `FMP_API_KEY` | financial statements, profile, estimates | 250 req/day, US data, personal use | <https://site.financialmodelingprep.com/developer/docs> |
| `TAVILY_API_KEY` | web search and news (falls back to keyless DuckDuckGo) | 1,000 credits/month | <https://app.tavily.com/> |
| `ALPHAVANTAGE_API_KEY` | optional last-resort market data | 25 req/day | <https://www.alphavantage.co/support/#api-key> |
| `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`, `NEWSAPI_KEY` | optional; accepted by config, no adapter yet | see `docs/API_VIABILITY.md` | n/a |

At least one LLM key (`GOOGLE_API_KEY` or `GROQ_API_KEY`) is required for live runs. Model routing is in
`config/models.yaml`: four task classes (classify, extract, reason, judge) each with an ordered list of
models. On 2026-10-23 Gemini's 3.5 Flash-Lite reached its free-tier limit and `gemini-3.1-flash-lite` became the
first Gemini choice; edit the file to change it.

**Two things to know about the free tiers.** Google states that free-tier Gemini content is "used to
improve our products", so confidential input does not belong there (`docs/API_VIABILITY.md` section 3).
FMP's free plan excludes earnings-call transcripts; ARA-1 replaces them with issuer pages and SEC 8-K and
10-Q text and discloses the substitution in the report.

## 6. Quick start

**Offline replay: no network, no API key.** Answers every HTTP call from recordings made earlier. It shows
that the pipeline works, not what a company earned today, and its report says so on every copy. Needs this
source checkout (the recordings are under `tests/fixtures/`).

```bash
ara research "Create a comprehensive profile of Microsoft Corporation including business overview, financial summary, key executives, and recent developments." \
    --offline-replay --non-interactive --no-memory --output-dir results/runs/quickstart
```

It takes about 30 seconds and writes `results/runs/quickstart/report.md` (the verified, cited report),
`trace.jsonl`, `state.json`, `run_summary.md` (the audit record of the run), `run.log`, `traces/` and a
checkpoint database. Open `report.md` first and read its Data Limitations section.

**Live: real providers, spends free-tier quota.**

```bash
ARA_LIVE=1 python scripts/verify_quotas.py                       # check the keys and remaining quota first
ara research "Analyze Apple Inc.'s most recent quarterly earnings." --live --urgency urgent
ara resume <session_id> --output-dir results/runs/<session_id> --live   # resume an interrupted run
```

Exactly one of `--live` or `--offline-replay` is required; nothing defaults to the network. Without
`--no-memory` the first run downloads the local embedding model from Hugging Face; offline replay keeps the
hub offline and, if the model is not already cached, runs without memory and says so in Data Limitations.

## 7. CLI usage

`ara research QUERY [options]` (also `python -m scripts.cli research ...`):

| Option | Meaning |
|---|---|
| `--live` / `--offline-replay` | Real providers (needs an LLM key) / recorded data (no key). One is required |
| `--urgency standard\|urgent\|critical` | Sets the SLA: 4 h, 1 h or 30 min; scales the budgets |
| `--format full_report\|executive_brief\|data_table\|risk_alert` | Deliverable shape |
| `--stakeholder portfolio_manager\|risk_officer\|client_relationship_manager` | Who is asking; shapes emphasis, never the facts |
| `--non-interactive` | Assume instead of asking the one clarifying question |
| `--inject-faults PROFILE` | A failure-injection profile from `config/faults.yaml` (`off`, `baseline`, `challenge_8`, `all_down`, ...) |
| `--progression` `--completed N` | Unlock tools by challenges completed, using the manifest's `unlock_after` rules |
| `--output-dir DIR` | Where to write the artefacts (default `results/runs/<session_id>`) |
| `--no-memory` | Disable semantic and episodic memory for this run |
| `--quiet` | No progress output |

`ara resume SESSION_ID --output-dir DIR [--live | --offline-replay]` resumes from the last checkpoint.

Other entry points (each has `--help`):

| Command | What it does |
|---|---|
| `python scripts/run_challenge.py --challenge N [--live \| --offline-replay] [--seed S]` | Run challenge N (or `--query`) and write its artefacts |
| `python -m scripts.evaluate_run RUN_DIR --challenge N [--judge] [--benchmark]` | Score a finished run: 22 metrics to `metrics.json` and `metrics.md` (`--judge` makes live LLM calls) |
| `python scripts/build_dashboard.py` | Rebuild `results/dashboard.{md,html}` and `results/evaluation_report.md` from the metrics files |
| `python -m scripts.run_stress` | Real offline stress runs to `results/stress_test_report.md` |
| `python -m scripts.token_usage` | Tokens and time per node and challenge to `results/token_usage_analysis.md` |
| `python -m scripts.build_architecture` / `check_architecture` | Regenerate the diagrams and appendices / check the architecture document against the code |
| `python scripts/verify_quotas.py` | Key presence offline; remaining quota with `ARA_LIVE=1` |

## 8. Running the eight challenges

The queries are verbatim in `config/challenges.yaml`. Offline replay has recordings for the Microsoft
company profile only; the other challenges were run live, and their artefacts are committed.

| # | Challenge | Live command | Committed artefacts |
|---|---|---|---|
| 1 | Microsoft company profile | `python scripts/run_challenge.py --challenge 1 --live` | `results/challenge_1.*`, `docs/challenges/challenge_1.md` |
| 2 | Apple earnings analysis | `... --challenge 2 --live` | `results/challenge_2.*` |
| 3 | Tesla risk assessment | `... --challenge 3 --live` | `results/challenge_3.*` |
| 4 | AWS vs Azure vs GCP | `... --challenge 4 --live` | `results/challenge_4.*`, `docs/demo_script.md` |
| 5 | Palantir contradictory data | `... --challenge 5 --live` | `results/challenge_5.*`, `results/challenge_5_conflict_log.json` |
| 6 | "What's happening with the banks?" (ambiguous) | `... --challenge 6 --live --interactive` | `results/challenge_6.*`, `results/challenge_6_disambiguation.md` |
| 7 | Technology-sector themes from memory | `... --challenge 7 --live` | `results/challenge_7.*`, `results/challenge_7_seeded.*` |
| 8 | NVIDIA full report under simulated failures | `... --challenge 8 --live --seed 80000008` | `results/challenge_8.*`, `results/challenge_8_failure_log.json` |

Each `results/challenge_N.*` set holds the report (`.md`), the run state (`.state.json`), the audit record
(`.run_summary.md`) and the metrics (`.metrics.json`, `.metrics.md`). Challenge 7 needs memory built by
earlier challenges and the seed corpus (`scripts/seed_corpus.py`). Challenge 8 runs with a 50% failure
rate on `financial_data_api` and `sec_filing_search` and 10% on the other network tools. Consolidated
results: `results/evaluation_report.md` and `results/dashboard.md`.

## 9. Tests and checks

```bash
make check          # the full gate: ruff, ruff format --check, mypy, lint-imports, offline tests with coverage
```

Without Make, the same checks: `python -m ruff check .`, `python -m ruff format --check .`, `python -m mypy`,
`lint-imports`, `python scripts/export_schemas.py --check`, `python scripts/check_ledger.py` and
`python -m pytest -q`. The full suite has about 7,600 tests and takes about 25 minutes; `make test-fast` runs the offline
suite without the long end-to-end runs on four workers in under five minutes. For a quick confidence check (about a minute):

```bash
python -m pytest -q tests/unit/test_smoke.py tests/unit/test_cli.py tests/unit/test_error_audit_guards.py
```

| Marker / directory | Meaning |
|---|---|
| `tests/unit`, `component`, `integration`, `e2e`, `faults` | The test pyramid, all offline: network is blocked by `pytest-socket`; HTTP comes from recorded cassettes |
| `tests/stress` | The failure matrix (every tool x seven fault kinds), concurrency, queueing, context limits, progression |
| `-m live` | Real APIs; skipped unless `ARA_LIVE=1`; spends free-tier quota (`make live`) |
| `-m slow` | Whole-graph runs (excluded from `make test-fast`) |

Details: [`docs/testing.md`](docs/testing.md). Import boundaries between packages are enforced by
`lint-imports` (two contracts). No CI service is configured in this repository; `make check` is the gate
every prompt had to pass.

## 10. Repository structure

```
ara/            shared core: models, errors, config, tracing, logging, cache, quota, retry, budget
agent/          query analysis, planning, the step executor, fallbacks, breakers, drafters, LLM router
graph/          the LangGraph topology, nodes, routing, checkpointing, wiring
tools/          the twelve tools, registry and manifest (tools/manifest.yaml), the execution pipeline
memory/         context manager, semantic and episodic memory
synthesis/      normalisation, conflict detection and resolution, confidence, composer
verification/   the eleven-stage verifier and the correction loop
evaluation/     metric engines, judge, benchmarks, scoring, badges, dashboard
scripts/        command line, run drivers, offline replay, recorders, evaluation and stress tooling
config/         every tunable policy as YAML (44 files); secrets stay in .env
docs/           architecture, per-component documents, ADRs, technical debt, challenge write-ups
results/        committed challenge artefacts, metrics, reports (local run output goes to results/runs/)
tests/          unit, component, integration, e2e, stress, faults, fixtures (recorded cassettes)
```

## 11. Key documents

| File | Purpose |
|---|---|
| [`docs/architecture_specification_final.md`](docs/architecture_specification_final.md) | The architecture as built, with diagrams, the 143 decision index and the module index |
| [`docs/evaluation_report_final.md`](docs/evaluation_report_final.md) | All 22 metrics for the 8 challenges, targets against actuals, scores, badges with evidence, known failures (`python -m scripts.build_final_report`) |
| [`docs/submission_checklist.md`](docs/submission_checklist.md), [`docs/viva_prep.md`](docs/viva_prep.md) | What is delivered and what is still the author's to do; module-by-module notes and thirty likely questions with answers from the code |
| [`FINAL_AUDIT_REPORT.md`](FINAL_AUDIT_REPORT.md) | Independent audit: a verdict per audit area and per requirement row, blocking gaps, USER ACTION list (`python -m scripts.audit_repo`) |
| [`docs/trace_gallery.md`](docs/trace_gallery.md) | Six real traces as Thought, Action, Observation timelines with span IDs (`python -m scripts.build_trace_gallery`); the commentary is a draft for the author to review |
| `PRD.md`, `ARCHITECTURE_BLUEPRINT.md` | Requirements and the original plan (the specification above supersedes the plan where they differ) |
| `ERROR_LOG.md`, `docs/ERROR_AUDIT_LEDGER.md` | The seven deliberate errors in the source document, with evidence and guards |
| `docs/DECISIONS.md`, `docs/TECHNICAL_DEBT.md` | Architecture decision records; debt, placeholders and known limitations |
| `docs/REQUIREMENT_TRACEABILITY.md`, `PROJECT_PROGRESS.md` | Requirement to code to test; the progress record |
| `docs/API_VIABILITY.md` | Verified free-tier facts per dependency |
| `docs/challenges/` | One write-up per challenge, and the stress-testing report |
| `docs/graph.md`, `docs/tool_registry.md`, `docs/verification.md`, `docs/error_handling.md`, `docs/memory_*.md` | Component documents |
| `docs/tools/*.md` | One specification per tool |

## 12. AI tools used and for what purpose

Required by the project brief (source section E5.3).

| Tool | Purpose |
|---|---|
| Claude Code (Anthropic) | Implementation assistance: scaffolding, code and tests written to the author's architecture (`PRD.md`, `ARCHITECTURE_BLUEPRINT.md`), running the quality gate, drafting and updating documentation, and analysing run output. |
| Gemini and Groq model APIs | Runtime components of ARA-1 itself (query analysis, planning, extraction, the LLM judge), routed by `config/models.yaml`; not development tools. |

The architectural decisions are the author's. They are recorded as decision records (`docs/DECISIONS.md`),
and each was validated by the author's review, by tests, and by live challenge runs; AI-assisted output was
reviewed against the project requirements, and every external claim from the source document was checked
independently (the Error Audit) rather than copied.

<!-- USER ACTION (P55): confirm or extend this table with any other AI tool you used (for example a chat
assistant for research or writing) and what you used it for. Remove this comment when done. -->

## 13. Limitations

These are open and tracked in `docs/TECHNICAL_DEBT.md`; the architecture document section 16 lists them with
their TD numbers.

- **Free-tier bound.** Model quotas (Groq 200,000 tokens/day, Gemini's daily limit) cap live work and set the
  latency; a metric that could not be computed is reported as unavailable with its reason, never estimated.
- **Not every target is met.** Across the eight challenges, source diversity (CO-2), analytical-depth metrics
  AD-1 and AD-2, report length on some challenges, and error recovery under 50% injected failure (pooled 0.56
  against 0.9) fall short; the numbers are in `results/evaluation_report.md`.
- **Judged metrics are a separate stage.** The graph's `evaluator` node computes the automated metrics in the run;
  the judged ones (AD-1, CS-1, CS-3), the benchmark and the badges come from `scripts/evaluate_run.py`.
- **Offline replay reflects the date of the recording.** All eight challenges run on the cassettes, but the
  recordings cover a few companies, so a challenge about another company runs with most sources missing and says so.
- **Concurrency.** Five concurrent runs stay isolated (tested) but gain only about 1.09 times throughput; stress
  tests are offline (TD-230).
- **Policy numbers** (confidence penalties, queue sizes, tolerances) are reviewed defaults, not measurements.
- **Not investment advice;** reports reflect the data the tools could reach on the run date.

## 14. The Error Audit

The source document warns that it contains seven deliberate errors. All seven were found, checked against
primary sources, corrected in the design, and guarded by tests that fail if they are reintroduced. See
[`ERROR_LOG.md`](ERROR_LOG.md) (the seven, with evidence) and
[`docs/ERROR_AUDIT_LEDGER.md`](docs/ERROR_AUDIT_LEDGER.md) (all 127 checked claims).

## 15. License

Copyright 2026 Ayush Modi. Submitted for the ZeTheta Project 1A assessment. No open-source license is granted; all
rights are reserved unless a `LICENSE` file is added at the repository root.
