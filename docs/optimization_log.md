# Optimization log

Before/after records of defects found in challenge runs, fixed in code with tests, and re-run. Every run's artefacts are kept under `results/`.

## Challenge 1 (P42), live, 2026-10-17 to 2026-10-19

| run | dir | what changed before it | outcome |
|---|---|---|---|
| 1-5 | `results/_c1run1..5` | first live runs; fixes between them: executor prompt shows enum choices and nested units, metric-name spelling accepted by `financial_data_api`, Gemini adapter, replan declares orphaned sections as gaps | run 5: 9-step template plan, verification passed; AB-4 = 0, AD-2 = 0, CS-4 0.83 |
| 6, 7 | `results/_c1run6`, `_c1run7` | token budget 25,000 to 120,000; planner coverage rules (`planner/v2`) | model plans of 3 steps; Company Overview empty although memory answered step s1 |
| 8 | `results/_c1run8` | memory answers reach `state.evidence` and `memory_hits` | AB-4 0.4 (was 0); quality 0.857 (provisional); Company Overview still empty |
| 9 | `results/_c1run9` | drafter recognises a memory-served profile record; scope note for steps naming no company | Company Overview filled from memory; AB-4 0.5; AB-1 0.83; quality 0.796 (provisional) |

Run 9 scores lower than run 8 because the model-written plan differed (no `financial_data_api` call, so CO-3 = 1 year and AD-3 = 0). The variance is the plan, not a regression in the fixes; both runs are kept and `results/quality_baseline.json` records run 9 (final code) with run 8 beside it. No metric or threshold was changed to improve a score.

Defects fixed (ADR-128): memory-substituted evidence never reached the state; AB-4 counted 0; the drafter ignored profile records whose source tool was the memory tool; a step with no company answered "no company was provided"; the report generator did not re-check its page limit after charts. A first attempt at the last-but-one (tickers on every plan step) was reverted because it made the offline replay duplicate a call and degrade three replay reports.

## Challenge 4 (P45), live, 2026-10-21

| run | dir | what changed before it | outcome |
|---|---|---|---|
| 1 | `results/_c4run1` | first live run | 86 claims, 3 removed; step s5 (`calculation_engine`) failed with no tool called; segment growth missing (one year per segment) |
| 2 | `results/_c4run2` | segment metrics, prior-year figure from the segment note | same s5 failure; quantitative analysis a disclosed gap |
| 3 | `results/_c4run3` | planner v9 | cut off by the harness at memory recall |
| 4 | `results/_c4run4` | planner v9 re-run (official) | complete, 50 of 55 claims verified, 12 calculations, quantitative analysis complete, 319 s |

Run 4 ran on planner v9 before three wording-only edits (the label "Cost-aware order" restored, two phrases shortened to stay under the 2,500-character limit); the rules are unchanged.

Defects fixed (ADR-132): the engine plan step, segment treated as the company, single-year segments, title named a division.

## Challenge 5 (P46), live, 2026-10-21

| run | dir | what changed before it | outcome |
|---|---|---|---|
| 1 | `results/_c5run1` | baseline (no investigation drafter) | executive summary empty; no revenue or net income; `news_sentiment` timed out three times; junk cross-source pairings; 0 conflicts |
| 2 | `results/_c5run2` | FinBERT load shared across retries, planner v10, investigation drafter | premise tables and summary present; a step failed on a repeated call (TD-221), the run stopped early |
| 3 | `results/_c5run3` | none (an executor change was tried and reverted: P24 tests define the replan behaviour) | template plan (TD-218); quantitative section a gap |
| 4 | `results/_c5run4` | coverage-tone test of premise 2 | complete, 6 claims, judge scores obtained; alignment sentences removed by the verifier (stated a derived mean) |
| 5 | `results/_c5run5` | alignment written as a sentence | template plan, stopped early (calc step) |
| 6 | `results/_c5run6` | neutral alignments described | template plan, stopped early (calc step) |
| 7 | `results/_c5run7` | calc step lists `financial_data_api` first | every step ran; stopped at the token allowance; alignment sentences removed again (mean) |
| 8 | `results/_c5run8` | no mean in sentences | complete, not degraded, sentiment-fact sentence kept; official |

Defects fixed (ADR-133): sentiment model reloaded on each retry; no premise test; no ledger or conflict log; empty executive summary; bare alignment label; derived mean in sentences; template-plan calc step never called.

## Challenge 6 (P47), live, 2026-10-22 (BLOCKED: no acceptable run yet)

| run | dir | what changed before it | outcome |
|---|---|---|---|
| 1 | `results/_c6run1` | baseline | the assumption was right but "Banks" was one sector entity: a profile of "Banks", no figures, no news; JPMorgan resolved to `AMJB` |
| 2 | `results/_c6run2` | assumed reading's six banks reach state; ticker order kept through the cache | six banks researched, 18 steps used the whole allowance (125k tokens); no news or figures |
| 3 | `results/_c6run3` | profile and call steps dropped, news first, template aligned with the analyzer config | model plan with three steps for six banks: figures for one bank only |
| 4 | `results/_c6run4` | per-company plan rule (a step may cover at most two companies) | two repairs, then the per-bank template plan; 121k tokens, three of six banks failed |
| 5 | `results/_c6run5` | token-aware plan fit | four banks planned, then the replan was rejected for the two dropped banks (rule made a warning) |
| 6 | `results/_c6run6` | missing company is a warning | four banks run, news step failed; every `financial_data_api` call rejected for guessed metric names, so no figures |
| 7 | `results/_c6run7` | unknown metric names no longer reject the call | 0 tool calls: Gemini daily quota exhausted, every step failed (disclosed in the report) |
| 8 | `results/_c6run8` | quota reset | stopped early: the gap checker's `sig_restatement` step names all six banks and the new per-company rule rejected it |
| 9 | `results/_c6run9` | `sig_` steps exempt from the rule | complete, 14 calls, 101k tokens, 27 of 30 claims verified; official |

Defects fixed (ADR-134): entity handoff, ticker order through the cache, collapsed per-company plans, plan not fitted to the token allowance, metric-name rejection.

## Challenge 7 (P48), live, 2026-10-22

| run | dir | what changed before it | outcome |
|---|---|---|---|
| 1 | `results/_c7run1` | none | memory gave no evidence; empty sections; stale "web and news only" assumption |
| 2 | `results/_c7run2` | recall extractor, SIC sector scope, scripted recall step, analyzer fix | 6 technology companies, recall worked, no themes yet |
| 3, 4 | `results/_c7run3..4` | themes drafter, matrix, profile-only gap, freshness table | first themed reports; judge: repeated interpretations, generic quotes |
| 5 | `results/_c7run5` | generic quotes removed from Financial Analysis; summary names the profile-only gap | unseeded baseline: 55 claims, AB-4 14.5, about 8 pages |
| seed | `results/seed_corpus_report.md` | `scripts/seed_corpus.py` | 1,652 verbatim records, 35 companies, 0 of 105 sections failed |
| 6 | `results/_c7run6` | none (store seeded) | seeded: 8 companies, 83 claims (81 verified), FA-2 0.986, about 10.6 pages, AB-5 1,850 s |

P48 (2026-10-22): recall precision@3 0.679 (`results/recall_precision.md`).

## Challenge 8 (P49), live, 2026-10-22

| run | dir | what changed before it | outcome |
|---|---|---|---|
| 1 | `results/_c8run1` | injector moved inside the executor attempt (ADR-136) | both target tools failed once; Financial Analysis empty; 3,437 words |
| 2 | `results/_c8run2` | fallback chain walks on a stale failure with no data | timeout retried and recovered; Financial Analysis three years; 3,981 words; quality 0.803 |
| 3 | `results/_c8run3` | failure table and fallback confidence cost in Research Methodology | official: 4,267 words; AB-2 0.8; quality 0.790 (provisional); judge unavailable on quota |
| seeds | `results/_c8seed7`, `_c8seed42` | none | quality 0.566 and 0.797; pooled AB-2 9 of 16 |

P49 (2026-10-22): failure log `results/challenge_8_failure_log.json`.

## Optimization pass (P51), 2026-10-23

Method: find the costliest patterns in the saved runs (`results/token_usage_analysis.md`, traces), state a hypothesis, change one thing, measure, keep or revert. No metric definition, threshold or verifier rule was changed (the verifier's checks and severities are untouched; the existing verification suites pass unchanged). Before: `results/_c1run12` (Challenge 1 official run). After: `results/_p51_c1` (live, same query, same code except these changes). Full table: `results/evaluation_report_v2.md`.

| # | hypothesis | change | measured effect | kept |
|---|---|---|---|---|
| 1 | The executor resends all tool descriptions on every turn, although its prompt already tells the model to pick one of the step's candidates; 92% of recorded tokens are the executor's. | `build_system_prompt(..., only=step.tool_candidates)`: the system prompt lists only the step's candidate tools (`agent/exec_prompt.py`, `agent/core.py`). In the 83 tool choices of the nine saved traces, none was outside its step's candidates. | Offline, over the 114 turns of the nine saved runs: system prompt 349,638 to 111,247 estimated tokens (-68%) (`results/prompt_size.md`; 9 callable tools in the offline registry, so the saving on the 12-tool live registry is larger). Live Challenge 1: executor tokens per turn 3,966 to 1,466 (-63%); the runs differ in plan (see caveat). | yes |
| 2 | A verification pass re-checks every claim, so an unchanged qualitative claim is put to the entailment model once per pass (Challenge 3 ran three passes, 1,185 s in the verifier). | `RouterEntailer` keeps the answer to a (claim, passage) question for the run (`graph/wiring_verify.py`); failures are never kept. | Offline, a run with two passes asks the model 1 time instead of 2 and gives identical verdicts, codes and texts (`tests/unit/test_entailer_cache.py`). **Not observed live**: the live Challenge 1 run made one pass, so the cache had nothing to reuse. Upper bound from the Challenge 3 trace: passes 2 and 3 took 299 s and 266 s of 1,185 s, of which only the model calls would be saved. | yes (harmless when unused; unproven live) |
| 3 | `tools/executor.py` was 597 of 600 lines (TD-231), blocking any change. | Moved the cache access and the result helpers out (`tools/executor_cache.py`, `tools/executor_result.py`); `tools.executor` re-exports its old names. | No behaviour change: 452 tests in the executor, prompt, verification and stress suites pass; `tools/executor.py` 597 to 456 lines. A null performance result by design. | yes |

Caveats, stated rather than hidden:

* The before and after runs are not like for like. Run 12 used a template plan (no planner call, 4 steps, 11 turns); the after run had a model-written plan (8 steps, 18 turns, 4,983 planner tokens), and memory held more runs. Totals (44,737 to 32,101 tokens) are therefore not a clean measure; tokens per executor turn is the fairest single number, and it still mixes the prompt change with a different step mix.
* Accuracy metrics did not regress: FA-1, FA-2, FA-4, FA-5 equal; FA-3 0.889 to 1.0. Other changes follow the different plan (AB-1 0.571 to 0.7, AD-3 10 to 14, CO-2 3 to 4, CS-4 1.0 to 0.833, AB-5 813 s to 754 s). AD-1, AB-3, CS-1 and CS-3 were evaluable in run 12 and not in the after run. The 22-metric table is in `results/evaluation_report_v2.md`.
* The verifier took 64 s against 4 s because the after run drafted 39 claims against 19, not because of the changes. Single runs; no repeat was made (free-tier quota), so run-to-run variance is not estimated.
* The token reports count only nodes that bill through the router per node; the verifier's entailment calls are not in `token_usage`, so the 92% executor share excludes them (TD-235).
* Not done: model routing for cost, chunking and retrieval parameters, tool descriptions. No measured weakness pointed at them in the saved runs.

## Re-scoring with the judge (P53), 2026-10-23

Challenges 3, 5 and 8 had been scored while the judge providers were rate-limited, so AD-1, CS-1 and CS-3 had no value. They were scored again on the same run folders (`results/_c3run6`, `_c5run8`, `_c8run3`) with `evaluate_run --judge --benchmark`, the judge route now led by `gemini-3.1-flash-lite`. No run was repeated and no code or metric definition changed.

| challenge | filled | AB-3 | matrix points | quality (RQB) |
|---|---|---|---|---|
| 3 | AD-1 0.160, CS-1 3, CS-3 2 | 3 to 4 (judge variance) | 64.65 to 59.82 | 0.834 (provisional) to 0.786 |
| 5 | AD-1 0.303, CS-1 4, CS-3 4 | unchanged | 82.46 to 80.46 | 0.855 to 0.821 (still provisional: CO-4 not evaluable) |
| 8 | AD-1 0.586, CS-1 3, CS-3 3 | unchanged | 80.30 to 78.78 | 0.790 (provisional) to 0.755 |

The points fell because the filled metrics joined the dimension means; before, they were left out. The committed `results/challenge_{3,5,8}.metrics.{json,md}` are the second scoring.
