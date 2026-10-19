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
