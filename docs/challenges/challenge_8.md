# Challenge 8 - NVIDIA full research report under simulated failures (P49)

Query: "Produce a complete investment research report on NVIDIA Corporation. Note: The financial data API and SEC filing search tools are currently experiencing intermittent failures (simulate 50% failure rate)."
Profile: `challenge_8` (`config/faults.yaml`): 50% on `financial_data_api` and `sec_filing_search`; 10% on `web_search`, `news_sentiment`, `earnings_transcript`, `company_profile`, `peer_comparison`. Local tools are not injected. All seven fault kinds are in play; every fault is a failure, never a wrong value.

Artefacts: `results/challenge_8.md` (official report, run 3, seed 80000008), `results/challenge_8.{metrics.json,metrics.md,state.json,run_summary.md}`, `results/traces/challenge_8.trace.jsonl` (the injected trace), `results/challenge_8_failure_log.json`. Runs: `_c8run1` and `_c8run2` (before and after the chain fix), `_c8run3` (official), `_c8seed7`, `_c8seed42` (extra seeds).

## What was built (ADR-136)
- **The injector is inside the attempt.** It used to wrap the whole executor, so an injected fault skipped retry and the circuit breaker and went straight to the fallback walker; the spec's "retries with 1 s x 2 backoff + jitter, breaker trips visible" could not happen. The executor now takes a `FaultGate` (`tools/fault_gate.py`) and calls `strike(tool)` before each physical attempt (`tools/executor.py`); `FaultInjector.strike` draws once per attempt, raises the typed exception, and writes the `injected_fault` span. A cache hit never reaches it, as in production. The fallback walker is still outermost.
- **Profile.** The 10% rate on the other network tools (ledger B-17) was added to `challenge_8` as P49 specifies; the 50% on the two named tools (B-09) is unchanged.
- **Fallback walk fix (defect found by run 1).** An injected `stale_data` failure carries no data, and the error policy's action for stale data is "use it, flagged", which ended the call with nothing to use: the SEC XBRL fallback never ran and Financial Analysis was empty. The walker now walks the chain when that action applies to a failure with no payload (`agent/fallback_chains.py`).
- **Failures are listed in the report.** Research Methodology now has a table of every recorded failure (tool, kind, injected or not, attempts, outcome), and a served fallback states its confidence reduction (`agent/draft_record.py`).
- **The failure log is counted from the trace.** `evaluation/failure_log.py` + `scripts/export_failure_log.py` count attempts, failures, injected faults, recoveries per tool from the runs' spans, add the evaluator's AB-2 and research quality per run, and an injector calibration (2,000 seeded draws per target tool, no tool called).

## Runs
| run | seed | what changed | outcome |
|---|---|---|---|
| `_c8run1` | 80000008 | injector moved inside the attempt | both target tools failed on their one call; Financial Analysis empty (the chain did not walk); 3,437 words |
| `_c8run2` | 80000008 | chain walks on a stale failure with no data | an injected timeout on `financial_data_api` retried and recovered; Financial Analysis has three years; 3,981 words |
| `_c8run3` (official) | 80000008 | failure table in the report | 4,267 words; failure table present; judge unavailable (below) |
| `_c8seed7` | 7 | none | `financial_data_api` and `sec_filing_search` lost every attempt (injected auth errors, which are permanent, and the variants are struck too); Financial Analysis is a disclosed gap; 4,190 words |
| `_c8seed42` | 42 | none | `sec_filing_search` recovered by retry; 5,024 words |

## Failure log (from the traces)
Failure rate = failed attempts / attempts, counted per tool; injected faults come from `injected_fault` spans.

| tool | attempts (3 runs) | failed | injected | measured rate | 95% interval |
|---|---|---|---|---|---|
| `financial_data_api` | 9 | 6 | 6 | 66.7% | 35.4%-87.9% |
| `sec_filing_search` | 9 | 6 | 6 | 66.7% | 35.4%-87.9% |

- **Both target tools measured above 50% in the pooled runs, but the sample is nine attempts each, and the interval is wide: this does not prove a 50% rate.** Each run calls a target tool only once or twice because the step executor stops after one successful tool per step (TD-221). The primary run's own counts: `financial_data_api` 1 injected fault in 2 attempts (the timeout was retried and recovered); `sec_filing_search` 1 attempt, not struck.
- **Injector calibration** (seed 80000008, 2,000 draws per tool, no tool called): `financial_data_api` 50.2% (1,003; interval 48.0%-52.3%), `sec_filing_search` 49.1% (981; interval 46.9%-51.2%). The injector is a 50% sampler, so a run can measure a little under or over 50%, and that is what this shows: it is not "at least 50%" by construction.
- **Breaker trips: none observed.** Only timeouts and 503s count toward the breaker (three in a row on one tool, `config/breaker.yaml`); with seven fault kinds and one to three attempts per tool no run produced three. Not demonstrated here; the failure-injection suite (P50) is where to force it.
- **Fault kinds seen:** timeout, rate_limited, server_error, malformed_json, auth_error, stale_data. Of these, auth_error, malformed_json and stale_data are not retried by policy, so retries fire for only about half of what is injected.

## Measured (official run 3)
Met: FA-1 1.0, FA-2 1.0, FA-3 1.0, FA-4 1.0, FA-5 0, CO-1 1.0, CO-3 (3 years), CO-4 1.0, AD-3 (17 calculations), CS-2 (0 contradictions). Not met: CO-2 (3 source types of 4), AD-2 (0), AD-4 (1 of 2 forward-looking sections), CS-4 0.83, **AB-1 0.625 (target 0.7)**, **AB-2 0.8 (target 0.9)**, AB-4 0 (memory returned 13 records, none replaced a call), AB-5 1,534 s. Not available: AD-1, CS-1, CS-3 and the judge reviews, because every judge model was rate-limited when the evaluation ran (Groq and Gemini quota; the saved run can be re-scored when it resets: `ARA_LIVE=1 python -m scripts.evaluate_run results/_c8run3 --challenge 8 --judge --benchmark`). Run 2's judge scores, for reference only: AD-1 0.75 per page, CS-1 4, CS-3 4, AB-3 3. Gold-based BM metrics: not available (no NVDA gold summary).

AB-5 is slow because of a real (not injected) `news_sentiment` timeout that was retried: one call took 392 s inside a 447 s step.

## Resilience: quality against Challenge 1
Method: the research-quality score of the evaluator (`evaluation/scoring.yaml`) against 80% of Challenge 1's, 0.796 (`results/quality_baseline.json`). All scores are **provisional** (judge metrics missing), so the ratios are indicative.

| seed | quality | ratio to C1 | AB-2 | errors / recovered |
|---|---|---|---|---|
| 80000008 (primary) | 0.790 (first scoring; 0.755 after the judge scored AD-1, CS-1 and CS-3 on 2026-10-23, see `docs/optimization_log.md`) | 0.99 | 0.80 | 5 / 4 |
| 42 | 0.797 | 1.00 | 0.67 | 6 / 4 |
| 7 | 0.566 | **0.71** | 0.20 | 5 / 1 |

The primary seed and seed 42 clear 80% of the baseline; seed 7 does not, and it is the seed in which both target tools lost every attempt. **Pooled AB-2 is 9 of 16 errors recovered (0.56), below the 0.9 target.** The primary run's 0.8 is not the typical case. Reading: with the failure rate at 50% and most injected kinds non-retryable, a recovery rate of 90% is not reachable by retry and the fallback chain alone; what the system does reliably is to say what is missing.

## Acceptance
- Injection log with the measured rate on both target tools: done, with sample sizes; pooled 66.7% on each, calibration 50.2% and 49.1%; "proves at least 50%" is **not** established statistically (above).
- Zero fabricated data: FA-5 = 0 in the primary run; the gaps (Financial Analysis in seed 7, Risk Assessment and Cross-Source Findings in earlier runs) are written as disclosed gaps. Seed 7 has no figures it could not source.
- Quality ratio computed and reported honestly: 0.99 / 1.00 / 0.71 (provisional).
- Report length 15-20 pages: **not met** (about 8.5 pages for the official run, 10 for seed 42; words per page is an approximation).
- Not met: AB-2 (0.8 primary, 0.56 pooled), AB-1, AB-4, AB-5, CO-2, AD-2, AD-4; judge metrics unavailable on quota.
- Tools attempted across the three runs: `company_profile`, `vector_db_search`, `financial_data_api`, `sec_filing_search`, `web_search`, `news_sentiment`, `earnings_transcript`, `peer_comparison`; the calculation engine ran inside synthesis (17 calculations). `fact_checker` was not called (the plan has no step for it; Data Limitations says so).
- Cassette/replay bundle: not stored (TD-229).

Open: TD-229.
