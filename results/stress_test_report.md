# Stress test report

Measured on Windows-11-10.0.26200-SP0, Python 3.13.3, 16 logical CPUs. Every scenario is a real offline-replay run of the whole graph (recorded HTTP, no model key, no memory) started through the scheduler. Live providers were not used: the free-tier model quotas are what a stress test would spend. Fault seeds: 11, 12, 13, 14, 15 (profile `challenge_8`: 50% on `financial_data_api` and `sec_filing_search`, 10% on the other network tools); the other runs are unseeded because replay is deterministic. Each scenario ran once, except scenario 1, which ran twice.

## 1. Five concurrent research tasks

Five requests (the Challenge 1 query three times, Microsoft, Apple) started at once, 2 trials after a discarded warm-up run (10.0 s, which loads the local models). Wall time: concurrent 154.2, 159.6 s, the same five one after another 170.4, 170.2 s: a speed-up of 1.09x. A run alone takes 34 s on average and a run among five takes 143 s, so concurrency buys little throughput on this machine (the cause was not profiled; it is consistent with CPU-bound work sharing one Python process, TD-230), but every one of the five finishes inside the 5-minute single-company target (AB-5) offline. Scheduler: peak running 5, all completed, none failed. **Isolation findings across the trials: 0** (unique session and trace ids; each trace file and run.log holds only its own run; each state holds its own query; identical requests produced identical reports).

| label | seconds | ended | words | tool_calls | ok_calls | errors | recovered | gap_sections | replay_misses | report_digest |
|---|---|---|---|---|---|---|---|---|---|---|
| c0 | 157.7 | report | 2585 | 4 | 2 | 5 | 0 | 1 | 2 | 74ba59a1e637 |
| c1 | 151.0 | report | 2585 | 4 | 2 | 5 | 0 | 1 | 2 | 74ba59a1e637 |
| c2 | 146.1 | report | 2585 | 4 | 2 | 5 | 0 | 1 | 2 | 74ba59a1e637 |
| c3 | 138.8 | report | 2570 | 4 | 2 | 5 | 0 | 1 | 2 | 63dd0ceeed90 |
| c4 | 137.9 | report | 2862 | 4 | 2 | 5 | 0 | 1 | 2 | ad8ee0f30df0 |

## 2. Five concurrent tasks under injected faults

The Challenge 1 query five times, each with its own seed. Wall 142.5 s; isolation findings 0. `fallback_links` counts every chain link considered (served, failed or skipped), not only the ones that served.

| run | seed | attempts | injected_faults | target_attempts | target_injected | breaker_events | fallback_links | errors | recovered |
|---|---|---|---|---|---|---|---|---|---|
| f0 | 11 | 4 | 0 | 1 | 0 | 0 | 1 | 5 | 0 |
| f1 | 12 | 4 | 0 | 1 | 0 | 0 | 1 | 5 | 0 |
| f2 | 13 | 4 | 0 | 1 | 0 | 0 | 1 | 5 | 0 |
| f3 | 14 | 4 | 0 | 1 | 0 | 0 | 1 | 5 | 0 |
| f4 | 15 | 13 | 6 | 9 | 6 | 0 | 4 | 7 | 0 |

## 3. All external APIs failing

Five concurrent runs under `all_down` (every external call fails with a 503): 5 of 5 ended in a report, none crashed, wall 231.4 s, isolation findings 0. Successful tool calls across all runs: 0; sections named as gaps: 20.

| label | seconds | ended | words | tool_calls | ok_calls | errors | recovered | gap_sections | replay_misses | report_digest |
|---|---|---|---|---|---|---|---|---|---|---|
| d0 | 212.3 | report | 1421 | 6 | 0 | 9 | 0 | 4 | 0 | 5563c80f6d7f |
| d1 | 224.8 | report | 1421 | 6 | 0 | 9 | 0 | 4 | 0 | 5563c80f6d7f |
| d2 | 217.1 | report | 1421 | 6 | 0 | 9 | 0 | 4 | 0 | 5563c80f6d7f |
| d3 | 197.5 | report | 1406 | 6 | 0 | 9 | 0 | 4 | 0 | fb9803ea4b58 |
| d4 | 210.4 | report | 1480 | 6 | 0 | 9 | 0 | 4 | 0 | b8dc786d0dcd |

## 4. Provider allowance exhausted mid-run

`fmp` limited to 1 request a day in a copy of the budgets file. The run ended in a report (2451 words, 32.2 s) after 1 refused call(s). Calls served by a fallback: `financial_data_api:sec_xbrl`. The refusal is in the report's failure table (asserted in `tests/stress/test_concurrent_runs.py`).

## 5. A request arriving while others run (queueing policy)

Seven requests at once, three run slots and a line of two: peak running 3, peak queued 2, completed 5, refused (`QueueFullError`) 2, wall 162.8 s. The refused requests got a typed, retryable error at once; the rest ran in arrival order.

| label | seconds | ended | words | tool_calls | ok_calls | errors | recovered | gap_sections | replay_misses | report_digest |
|---|---|---|---|---|---|---|---|---|---|---|
| q0 | 103.5 | report | 2570 | 4 | 2 | 5 | 0 | 1 | 2 | 63dd0ceeed90 |
| q1 | 89.3 | report | 2570 | 4 | 2 | 5 | 0 | 1 | 2 | 63dd0ceeed90 |
| q2 | 91.6 | report | 2570 | 4 | 2 | 5 | 0 | 1 | 2 | 63dd0ceeed90 |
| q3 | 145.3 | report | 2570 | 4 | 2 | 5 | 0 | 1 | 2 | 63dd0ceeed90 |
| q4 | 146.8 | report | 2570 | 4 | 2 | 5 | 0 | 1 | 2 | 63dd0ceeed90 |
| q5 | 0.0 | QueueFullError |  |  |  |  |  |  |  |  |
| q6 | 0.0 | QueueFullError |  |  |  |  |  |  |  |  |

## 6. Maximum context utilisation

| documents | chars_per_document | context_budget_tokens | input_budget_tokens | peak_prompt_utilisation | final_prompt_tokens | summarised | facts_left_out_and_disclosed | evidence_records_stored | seconds |
|---|---|---|---|---|---|---|---|---|---|
| 40 | 60000 | 12000 | 10800 | 0.877 | 9473 | True | 0 | 1449 | 0.24 |

## 7. Defects found by these tests, fixed, with regression tests

- **Provider allowance overshoot.** The governor checked at admission but billed after the tool returned, so concurrent callers all passed one check. With two requests left and five callers at once, five requests reached the provider (observed). Now billed in the step that checks; the same test sends two. `tests/stress/test_quota_concurrency.py`.
- **Duplicate-write report.** Five tasks writing the same passage to memory stored one record (the id is the content hash) but four were told `created` (observed). Writes are now one at a time. `tests/stress/test_memory_concurrency.py`.
- **Runs cross-wrote logs and spent each other's recordings.** One global log stream and one HTTP patch per run: concurrent runs wrote into whichever `run.log` was configured last and unpatched each other as they finished (observed as `ConnectError` on SEC calls, report lengths 15.5k-17.5k characters for one request). Log lines are now routed per task and the replay holds one patch with a private pool per run; five concurrent reports are identical to a solo run.
- **`--progression` did not exist.** The registry supported it; nothing could turn it on. Now `--progression --completed N` reaches the registry.
- **Duplicated sentence in the report** (P49): "Confidence reduced by 0.05." appeared twice for a fallback served by the chain walker. Stated once now.
