# ARA-1 — Autonomous Financial Research Agent with Multi-Source Synthesis

ZeTheta Project 1A. ARA-1 plans and runs multi-source financial research (SEC filings, financial
data, transcripts, news, web) and turns the results into cited reports. Every statement is tagged
FACT / CALCULATION / INTERPRETATION / UNCERTAINTY.

> **Status:** repository foundation only (Prompt 01). No research functionality yet; see
> `PROJECT_PROGRESS.md`.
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
| `ERROR_LOG.md` | Audit of the seven deliberate errors in the source document (Prompt 03) |
| `docs/DECISIONS.md` | Architecture Decision Records |
| `docs/REQUIREMENT_TRACEABILITY.md` | Requirement → component → file → test → status |
| `docs/TECHNICAL_DEBT.md` | Debt, placeholders and known limitations |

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

API keys are added in Prompt 02 (`.env.example` lists them). `.env` is gitignored. Never commit it.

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
