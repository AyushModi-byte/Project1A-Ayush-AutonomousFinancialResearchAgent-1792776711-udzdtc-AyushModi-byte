# Failure injection suite, stress testing and progression unlock (P50)

Scope (source Day 12): systematic resilience evidence. Everything below was measured in this repository on 2026-10-23; the numbers are in `results/stress_test_report.md` (+ `.json`), `results/stress_test_failure_log.json` and `results/token_usage_analysis.md`. The stress runs are **offline replay** (recorded HTTP, no key, no memory); live providers were not used (TD-230).

## What was built (ADR-137)
| Part | Where | Tests |
|---|---|---|
| Failure matrix: all 12 manifest tools x the 7 fault kinds, three questions per cell | `tests/stress/test_failure_matrix.py` | 254 |
| Admission and queueing policy for a request that arrives while others run | `agent/run_queue.py`, `config/scheduler.yaml`, `QueueFullError`, `QueueTimeoutError` | 15 |
| Provider allowance shared by concurrent callers | `tools/executor.py` (bills when the attempt starts) | 2 |
| Five tasks writing one memory | `memory/semantic.py` (one writer at a time) | 3 |
| Five concurrent whole-graph runs, all-APIs-down, quota exhausted mid-run, queue overload | `scripts/stress_runs.py`, `scripts/offline_replay.py` (`replay_farm`), `ara/logging.py` (`routed_to`) | 7 |
| Maximum context utilisation | `tests/stress/context_support.py` | 4 |
| Progression unlock from the manifest alone, and `--progression --completed N` | `graph/wiring_tools.py`, `graph/runtime.py`, `scripts/cli.py` | 18 |
| Token and time profile per node and challenge | `scripts/token_usage.py` | - |
| The measured stress report | `scripts/run_stress.py` | - |

303 tests are marked `stress` (`pytest -m stress`); the seven whole-graph ones are also `slow`.

## The failure matrix
Each cell sends one call through the real executor (retry 1 s x 2 with jitter, circuit breaker), the real fallback walker and the injector as the gate inside every attempt (ADR-136). Expected values are written out per fault kind from the specification (PRD 46, Blueprint 9, source A4.3), not read from the policy files:

| Fault | Class | Retried | Re-fetched | Counts toward the breaker |
|---|---|---|---|---|
| timeout | transient | yes | no | yes |
| rate limited (429) | transient | yes | no | no |
| server error (503) | transient | yes | no | yes |
| malformed JSON | permanent | no | once | no |
| auth error | permanent | no | no | no |
| empty result | quality | no | no | no |
| stale data | quality | no | no | no |

Per cell: (1) a **persistent** fault must fail honestly (right class and outcome on the first attempt, no data, the injected marker in the error, exactly the retries the policy allows for a tool with no chain, a backoff of 1 s then doubling, breaker still closed after one failed call); (2) a **one-off** fault must recover where the policy allows (retry, or the single re-fetch with its disclosure) and otherwise be served by a disclosed fallback with a confidence penalty, or fail with the reason, never pass as a clean success; (3) the **breaker** opens after the configured failures for the kinds that count, the next call is refused with no attempt, and the kinds that do not count never open it. All 254 pass.

The stand-in tools take the real argument models of the four tools whose chains vary arguments and echo arguments for the other eight (TD-232).

## Queueing policy (source B4.1: a new request arriving while another runs)
The source gives no numbers; these are my defaults (`config/scheduler.yaml`, ADR-137). Run now if fewer than five are running (NFR-005); otherwise wait in a line of ten, most urgent first (critical, urgent, standard) then by arrival, with nothing running preempted; a full line is refused at once with a retryable `QueueFullError`; a wait over 600 s ends in `QueueTimeoutError`. A failed or cancelled run always returns its slot; a cancelled waiter leaves the line; a slot handed to a waiter that is cancelled in the same turn is passed on (all tested).

Measured with real runs (7 requests at once, 3 slots, a line of 2): peak running 3, peak queued 2, 5 completed, 2 refused.

## Measured results (`results/stress_test_report.md`)
- **Five concurrent runs stay apart.** Two trials after a warm-up: 0 isolation findings (unique session and trace ids; every trace file and `run.log` holds only its own run; every state holds its own query); the three identical requests produced byte-identical reports once ids are removed, and a concurrent run equals the same request run alone (tested).
- **Concurrency buys little throughput.** Wall time concurrent 154 s and 160 s against 170 s and 170 s for the same five in sequence: 1.09x. A run alone takes 34 s; among five it takes 143 s. The cause was not profiled (TD-230). All five stay inside the 5-minute single-company target, offline.
- **Under injected faults** (`challenge_8` profile, seeds 11-15): seeds 11-14 made one attempt on a target tool and were not struck; seed 15 made 9 target attempts and 6 were struck. In that run `financial_data_api` lost both calls (the chain's variant was struck as well: empty result, 429, stale data) and `sec_filing_search` lost its call (three of its six attempts were injected 503s); nothing recovered, and the report names the gaps. No run produced a breaker trip: three failures in a row on one tool did not occur. The breaker is exercised by the matrix instead.
- **All external APIs failing.** Five concurrent runs: 5 of 5 ended in a report, no crash, 0 successful tool calls, 20 gap sections named. They take about 200 s each because the retry backoff really waits.
- **Allowance exhausted mid-run.** FMP limited to one request: the run finished (2,451 words, 32 s), the refused call and the SEC XBRL fallback that served the figures are in the report's failure table and confidence statement.
- **Maximum context.** Forty 60,000-character filings through a 12,000-token window: peak prompt utilisation 0.877 of the input budget, summarised, no overflow, 1,449 evidence records stored and retrievable, the pinned finding present in every prompt.

## Defects the tests found, fixed and regression-tested
1. **Provider allowance overshoot** (executor): with two requests left, five simultaneous callers sent five. Now two.
2. **Duplicate-write status** (memory): five writers of one passage all but one told `created`. Now exactly one is told `created`.
3. **Concurrent runs cross-wrote logs and consumed each other's recordings** (logging and replay harness): reports of one request ranged from 15.5k to 17.5k characters, with SEC calls failing as `ConnectError`. Now identical.
4. **`--progression` could not be turned on.** Now `--progression --completed N`.
5. **Duplicate confidence sentence** in the report's fallback bullets (a P49 slip).

## Token profile (`results/token_usage_analysis.md`, from the nine saved run states)
The executor node spends **92.0%** of all recorded tokens (planner 5.9%, query analyzer 1.1%, gap checker 0.9%). The mean run used 61,741 tokens (51% of the 120,000 allowance); the largest, Challenge 5, used 113,429 (95%); five of nine runs used more than half. The records keep billed totals only (no input/output split), and only four nodes recorded tokens, so model use elsewhere (the judge) is not in these figures. Verifier node time is the largest in Challenge 3 (1,186 s) and in seeded Challenge 7 (1,540 s). These are the inputs to P51.

## Not done, and why
- Live concurrent stress: the model quotas were exhausted on 2026-10-22 and five live tasks would need more than the free tier allows in a day (TD-230).
- A speed-up from concurrency was not obtained (1.09x), and its cause was not found.
- Progression gates the tools an agent can choose; the synthesis stage still uses the calculation engine directly (TD-233).
- The `executor.py` file is 597 lines of a 600 hard stop (TD-231).

Open: TD-230, TD-231, TD-232, TD-233. Also closes the P49 request to force breaker trips and target-tool calls (TD-229 items 1 and 2): the matrix forces both; a whole-run breaker trip is still not observed.
