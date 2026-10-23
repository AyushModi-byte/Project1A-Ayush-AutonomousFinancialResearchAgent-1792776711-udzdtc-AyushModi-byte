# Submission checklist

What the PRD (sections 89 and 90) asks to be delivered, where each item is, and what is still the author's to do. Status words are PASS (done and checked), PARTIAL (done, with a stated gap) and USER (only the author can do it). The audit that backs this list is `FINAL_AUDIT_REPORT.md`; the gaps it found and what was done about them are in section 4.

## 1. Deliverables (PRD section 89)

| Deliverable | Status | Where | Note |
|---|---|---|---|
| Repository in the ZeTheta structure | PASS | `agent/ tools/ memory/ synthesis/ evaluation/ results/ docs/ tests/` and root files | Additive packages `ara/ graph/ verification/ config/ scripts/` as the PRD allows; blueprint-named entry points added in P57 (`tests/test_{tools,memory,agent,synthesis}.py`, `tools/schemas/`, root `architecture_diagram.*`) |
| All challenge results | PARTIAL | `results/challenge_1..8.*`, `docs/challenges/` | Eight live runs. Challenge 8 misses AB-2 0.9 and the 15-20 page target; 2, 3, 4 and 6 are met with disclosed gaps |
| Evaluation reports (v1, v2, final) | PASS | `results/evaluation_report.md`, `results/evaluation_report_v2.md`, `docs/evaluation_report_final.md` | Final report: all 22 metrics for the 8 challenges |
| Stress and token reports | PASS | `results/stress_test_report.md`, `results/token_usage_analysis.md`, `results/prompt_size.md` | Stress is offline replay only (TD-230) |
| Trace gallery | PARTIAL | `docs/trace_gallery.md`, `results/traces/curated/` | Six traces; no circuit-breaker trip was ever recorded (TD-234); commentary is a draft |
| Architecture specification and diagram | PASS | `docs/architecture_specification_final.md`, `docs/architecture_diagram.{svg,png}`, copies at the repository root | Held to the code by `scripts/check_architecture.py` |
| README with AI-tool citations | PARTIAL | `README.md` | The AI-tools table and the license are the author's to confirm (section 3) |
| ERROR_LOG with the seven errors | PASS | `ERROR_LOG.md`, `docs/ERROR_AUDIT_LEDGER.md` | E1 to E7, each with evidence and a guard test |
| ADRs, traceability, debt, progress | PASS | `docs/DECISIONS.md` (142), `docs/REQUIREMENT_TRACEABILITY.md`, `docs/TECHNICAL_DEBT.md`, `PROJECT_PROGRESS.md` | |
| `FINAL_AUDIT_REPORT.md` | PASS | repository root | Regenerated after P57 with `python -m scripts.audit_repo` |
| `.zetheta-project.json` | PARTIAL | repository root | Identity is `N/A` (no OAuth ID); the stack list is the template's |
| Viva preparation | PARTIAL | `docs/viva_prep.md` | Drafted from the code with the file behind each answer; the author must read it against the code (source E5.3) |
| Ten-minute Loom video of Challenge 4 | USER | script in `docs/demo_script.md` | PRD section 89 lists it as a user task |
| Repository transfer | USER | | Repository name and the ZeTheta organisation |

## 2. Acceptance criteria (PRD section 90)

| Criterion | Status | Evidence |
|---|---|---|
| All REQUIRED items PASS in the audit | PARTIAL | See `FINAL_AUDIT_REPORT.md`, section 5: what remains is Challenge 8's acceptance, partial acceptance on four challenges, latency (NFR-001), and the 400-line guideline (TD-237) |
| 12 tools functional with real integrations or documented fallbacks | PASS | `tools/manifest.yaml`; `tests/test_tools.py`; fallbacks in `config/fallbacks.yaml` (five blueprint steps declared, not built: TD-034, TD-044, TD-056, TD-061, TD-185) |
| 8 challenge artifacts from real runs | PASS | Eight live runs, session IDs in `docs/evaluation_report_final.md` section 1 |
| 22 metrics computed per challenge | PASS | `docs/evaluation_report_final.md` section 2; 8 cells are not computable and say why (section 8 there) |
| Challenge 8 with logged failures of at least 50% | PARTIAL | Injector calibrated at 50.2% and 49.1% over 2,000 draws; 66.7% measured on nine attempts per tool (`results/challenge_8_failure_log.json`); not proven statistically |
| Test suite green offline | PASS | Full suite: see section 4 |
| No secrets | PASS | No key pattern in tracked files or in any commit; `.env` ignored; redaction tests |

## 3. Before you submit (the author's)

1. Record the ten-minute Challenge 4 video from `docs/demo_script.md`, or decide with ZeTheta that it is not needed.
2. Read the DRAFT commentary in `docs/trace_gallery.md`; make it yours.
3. Confirm or extend the README's AI-tools table (section 12) and choose a license (section 15).
4. Confirm the three gold summaries (`evaluation/benchmarks/gold/`) are your own work.
5. Decide whether the Full Stack badge should count the four tools the pipeline uses itself (TD-236).
6. Decide the repository name and any transfer to the ZeTheta organisation, update `github_repo_url` and `submission_date` in `.zetheta-project.json` to the real values, and submit the portal form.

## 4. Verify it yourself

```
git clone <repo> && cd <repo>
python -m venv .venv && . .venv/Scripts/activate          # or .venv/bin/activate
pip install -e ".[dev]" && cp .env.example .env
bash scripts/verify_readme.sh                              # README steps from a fresh clone (offline)
make lint type imports                                     # ruff, mypy, import contracts
make test-fast                                             # the offline suite without the long end-to-end tests
make test                                                  # the whole offline suite
python -m scripts.replay_challenges                       # all eight challenges on the cassettes, no network or key
python -m scripts.reproduce_metrics                        # recompute the committed automated metrics and compare
python -m scripts.audit_repo                               # the audit, regenerated
```

Measured on this machine (Windows 11, 16 cores) at the end of P57: see `PROJECT_PROGRESS.md`, "Last Validation".

## 5. Repository hygiene

- **Name.** The folder is `Project1A-Ayush-AutonomousFinancialResearchAgent`, the convention `Project1A-[YourName]-AutonomousFinancialResearchAgent`. `.zetheta-project.json` names the repository you push to, `AyushModi-byte/Project1A-Ayush-AutonomousFinancialResearchAgent`; if it is later transferred to the ZeTheta organisation, update `github_repo_url` to the new address.
- **Tree.** The required directories are present and the blueprint's named paths now exist (`FINAL_AUDIT_REPORT.md`, area A18).
- **`.zetheta-project.json`.** All eleven fields of the source template are present (D4). Filled from what you stated: name, email, `intern_identifier` `N/A` (no OAuth ID), `submission_date`, `duration_days` 25 (29 September to 23 October). The real stack is in `tech_stack`; the date's time of day is still a placeholder.
- **Large and secret files.** The largest tracked file is a 9.7 MB recorded SEC response used as a test cassette; no key pattern appears in any tracked file or any commit (audit area A17). `.env` is ignored.
- **Commit messages.** History uses `P<NN>: <title>` (one commit per implementation prompt, a few with a work-in-progress commit before them). The source asks for `Day-NN: …`; there is no day mapping in the project files, so none was invented. If ZeTheta requires it, `git log --format='%ad %s' --date=short` lists every commit with its date, and the days from 29 September can be assigned from that before squashing or rewording the history; do it on a copy of the repository.

## 6. The seven errors, for the viva

E1 memory metric multiplies where it must divide · E2 reliability tiers 4 and 5 inverted · E3 SCAP dated 2007 and attributed to Dodd-Frank · E4 Indian returns said to use Form 20-F · E5 text-embedding-3-large given as 1024 dimensions · E6 FMP free tier said to include transcripts · E7 challenges require tools unlocked only after them. Evidence and guard test for each: `ERROR_LOG.md`, `docs/ERROR_AUDIT_LEDGER.md`, `tests/unit/test_error_audit_guards.py`.

## 7. What changed in P57 (gaps closed from the audit)

Stale traceability rows corrected; `p.out` removed; blueprint entry points and `tools/schemas/` added; the layers diagram copied to the root; the live report test exempted from the socket guard; 16 test modules and `agent/plan_validator.py` split so that no file exceeds 600 lines; the `evaluator` node now computes the automated metrics inside the run (ADR-142, TD-137 closed); `make test-fast` added. Still open, by decision: the 400-line guideline on 31 production files (TD-237), Challenge 8's AB-2 and length, and the author items in section 3.
