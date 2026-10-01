# CLAUDE.md — ARA-1 Standing Protocol (auto-read by Claude Code every session)

Project: ARA-1, Autonomous Financial Research Agent with Multi-Source Synthesis.
Source of truth: `PRD.md` (which encodes the original project document). Architecture: `ARCHITECTURE_BLUEPRINT.md`.

## 0. Non-negotiables
1. Work on ONE implementation prompt at a time. Never jump ahead. Stop at the STOP CONDITION.
2. Never fake anything in production code: no hardcoded financial values, no fabricated citations, no random/hardcoded eval or benchmark scores, no fake memory hits, no fake tool success/failure recovery. Mocks/fixtures are allowed ONLY under `tests/`.
3. If an external API is unavailable, changed, or paid-only: document it in `docs/DECISIONS.md` + `docs/TECHNICAL_DEBT.md`, implement a real fallback, and disclose the reduced capability. Do not pretend.
4. The project spec contains seven deliberate errors. Do not copy formulas, API specs, dates, dimensions or financial claims from the source text into code or docs without independent verification. Record every verified finding in `ERROR_LOG.md`.
5. Free tiers only. Every external call goes through the budget governor + cache (built in Prompt 05/07).
6. Never log or commit secrets. `.env` is gitignored; `.env.example` has placeholders only.
7. The system never gives investment recommendations or price predictions. Scenario analysis is labelled INTERPRETATION with stated assumptions.
8. Every report statement is tagged FACT / CALCULATION / INTERPRETATION / UNCERTAINTY. Unavailable data is disclosed, never invented.

## 1. Mandatory workflow for every task
READ → UNDERSTAND → INSPECT → PLAN → IMPLEMENT → TEST → VALIDATE → DOCUMENT → UPDATE PROGRESS → UPDATE TRACEABILITY → REVIEW → only then mark COMPLETE.

1. Read `PRD.md` (relevant sections), `PROJECT_PROGRESS.md`, `docs/DECISIONS.md`, `docs/TECHNICAL_DEBT.md`.
2. Inspect the repo (`git status`, `git log -5`, tree, relevant modules, current test results). Establish a baseline: run `make check` first and note pre-existing failures.
3. Write a 10-line plan in `PROJECT_PROGRESS.md` under the task before coding.
4. Implement without breaking existing behaviour. Prefer extending interfaces over changing them; if you must change one, update all callers and tests.
5. Run: `make check` (= ruff + mypy --strict on touched packages + pytest -q with coverage on touched packages). All must pass. Also run the task-specific validation commands.
6. Validate integration (import the new module from the graph/registry as applicable; run a smoke path).
7. Update docs: docstrings, relevant `docs/*.md`, `README.md` if user-facing.
8. Update `PROJECT_PROGRESS.md` (see §3) and `docs/REQUIREMENT_TRACEABILITY.md` (files, tests, status per REQ ID). Record decisions in `docs/DECISIONS.md` (ADR) and leftovers in `docs/TECHNICAL_DEBT.md`.
9. Mark COMPLETED only if: implementation exists + tests exist and pass + integration works + docs updated + acceptance criteria satisfied. Otherwise IN_PROGRESS / BLOCKED / NEEDS_REWORK with reasons.
10. Commit with message `P<NN>: <title>` (one commit per prompt, or several with that prefix).

## 2. Engineering rules
- Python 3.11+, full type hints, Pydantic v2 models at every boundary, docstrings, small functions, no file over ~400 lines (hard stop 600).
- Dependency injection for clients (HTTP, LLM, vector store, clock, RNG). No hidden global state. Deterministic tests (seeded RNG, injected clock, no real sleeps).
- Meaningful exception hierarchy (`ara.errors`). Explicit error handling. No bare `except`.
- Structured JSON logging with trace/span IDs; secrets redacted by a central filter.
- No unnecessary abstractions or dependencies; no duplicated logic.
- Layout follows the required ZeTheta repo tree (see `ARCHITECTURE_BLUEPRINT.md §13`); new packages allowed only as documented in the blueprint.
- Network in tests: forbidden by default (`pytest-socket`); live tests carry marker `@pytest.mark.live` and are skipped unless `ARA_LIVE=1`.

## 3. PROJECT_PROGRESS.md update rules
After every task update: Current Phase, Current Task, Overall Completion (% of prompts COMPLETED), the task record (TASK-ID, Title, Status, Started, Completed, Files changed, Tests, Validation, Notes), Files Created/Modified, Tests Added/Passing/Failing, Known Bugs/Limitations, Architectural & API decisions (link ADR IDs), Research Questions, Error Audit Status, Evaluation Status, Challenge Status, Documentation Status, Next Recommended Task, Last Validation (command + result + timestamp), Last Updated.
Statuses: NOT_STARTED, IN_PROGRESS, BLOCKED, COMPLETED, NEEDS_REWORK. Never mark COMPLETED merely because code exists.

## 4. Stop conditions
Stop after the assigned prompt is validated and documented. Report: what was done, validation output summary, decisions made, debt logged, next recommended prompt. Do not start the next prompt.
