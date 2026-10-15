# Circuit breaker (P35)

A tool that keeps failing is taken out of the line, and tried again later with one call (PRD §53;
Blueprint §9). `agent/circuit_breaker.py` holds one breaker per tool; thresholds are in
`config/breaker.yaml`.

## States

| state | calls | leaves when |
|---|---|---|
| CLOSED | pass | 3 consecutive failures, or more than 50 % of a full window of 10 failed |
| OPEN | refused at once | the 30 s cooldown has elapsed; the next call is the probe |
| HALF_OPEN | exactly one probe; the rest refused | the probe succeeds (CLOSED, history cleared) or fails (OPEN, a new cooldown) |

A probe that never reports (its call was refused further down the pipeline) is abandoned after
`probe_timeout_s` and another may go, so a lost probe cannot wedge a tool. A result that arrives
while the circuit is OPEN (a call that started before it opened) changes nothing.

Exactly half of a full window does not open the circuit. With fewer than ten calls only the
consecutive rule applies.

## What counts

Only failures of the kinds `config/error_policy.yaml` marks `breaker: true` (outage, timeout,
unknown). A 429, an auth error, a missing ticker or a malformed response does not. The executor
reports once per **logical** call, after its retries: a call that retried its way to success is a
success (TD-183), so the retry policy and the breaker do not both punish one outage.

## What an open circuit costs

Nothing. The executor consults the breaker before the budget, the limiter and the retry loop
(`docs/tool_registry.md`), so a refused call spends no quota, no logical call and no attempt, and is
never retried. It comes back as a `circuit_open` error. The chain walker does not try the tool's
variants (they share its circuit); the planner reads the circuit states and plans around the tool,
and the step executor's other options (memory, another tool) remain.

## The planner and the state

After every step the executor node publishes `{tool: state}` to `ResearchState.circuit_state`. The
planner's tool catalog reads it: an OPEN tool is not offered; a HALF_OPEN one is, because its probe
may succeed. The state is also written to `data/breaker_<session>.json` after every transition and
every probe grant, and restored by the same session id with the remaining cooldown recomputed from
wall time; an unreadable or unwritable file is ignored with a warning, never fatal.

## Cascade

When at least three **different** tools are not CLOSED at once, the environment (a network outage)
is the likely cause, not three providers. The executor node then sets the run's `degrade_reason`
once, marks the run degraded and adds a `DegradationNote`; the gap checker routes to synthesis with
what exists. A half-open tool still counts until its probe has succeeded.

## Records

Every transition is a `BreakerTransition` (tool, from, to, reason, time), a log line
(`breaker_transition`) and a `breaker` span. `CircuitBreakerRegistry.transitions` is the run's list.

## Safety under concurrency

State changes happen under a lock and contain no `await`; the tests race 16 threads and 10 tasks for
the probe and exactly one wins.

## Limits, stated

* The numbers are the PRD defaults or ours, not measurements (TD-189).
* The breaker is per tool, not per provider: `financial_data_api` open because FMP failed also
  refuses a call that would have used SEC XBRL (TD-190, TD-187).
* A new session starts with every circuit closed (TD-190).
* The fault injector sits above the retry and the breaker, so injected faults do not open circuits
  (TD-183, P50).
