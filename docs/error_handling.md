# Error handling (P32)

Every failure in ARA-1 is classified by one table, `config/error_policy.yaml`, and acted on by one
dispatcher (PRD §46; Blueprint §9). Before P32 the knowledge was spread over exception classes, a
type table inside the tool executor and per-call guesses. Now:

```
exception / HTTP status / validation failure / agent signal
        │  ara/error_policy.py  (ErrorPolicy.classify*)
        ▼
Classification {kind, error_class, outcome, retries, refetches, action, breaker, penalty, disclose}
        │  agent/error_handler.py  (ErrorHandler.decide / record / reconcile)
        ▼
RecoveryDecision (what to do next)  +  ErrorRecord (what AB-2 counts)
```

## Kind and class

`ErrorClass` is the coarse PRD §46 taxonomy (transient, quota, permanent, quality, reasoning) and
decides whether the retry policy may act. `ErrorKind` is finer, one value per row of the Blueprint §9
matrix plus the extensions the code needs, and decides the recovery. Every kind belongs to exactly
one class, so the two cannot disagree (a test checks the policy's class against the class every
exception in `ara.errors` declares).

| Kind | Class | Blueprint §9 row | Retries | Re-fetch | Action | Breaker | Penalty | Disclosed |
|---|---|---|---|---|---|---|---|---|
| `timeout` | transient | Timeout | 5 | 0 | retry | yes | 0.05 | if a fallback served |
| `rate_limited` | transient | Rate limit 429 | 5 | 0 | wait, retry (`Retry-After`) | no | 0.05 | if a fallback served |
| `quota_exhausted` | quota | (rate limit: skip) | 0 | 0 | skip the tool | no | 0.05 | if a fallback served |
| `outage` | transient | API outage 5xx | 5 | 0 | retry | yes | 0.10 | always |
| `circuit_open` | transient | – | 0 | 0 | skip the tool | no | 0.05 | if a fallback served |
| `auth` | permanent | Auth 401/403 | 0 | 0 | mark tool unavailable | no | 0.10 | always |
| `malformed` | permanent | Malformed response | 0 | 1 | re-fetch once, then fall through | no | 0.15 | always |
| `stale` | quality | Stale data | 0 | 0 | use, flagged | no | 0.10 to 0.30 | always |
| `missing` | quality | Missing data | 0 | 0 | fallback, else a gap | no | 0 | Data Limitations |
| `contradictory` | quality | Contradictory data | 0 | 0 | resolution protocol | no | per resolution | Cross-Source |
| `hallucination` | reasoning | Hallucination | 0 | 0 | remove the claim | no | claim dropped | Verification notes |
| `circular` | reasoning | Circular reasoning | 0 | 0 | return cached, replan | no | 0 | trace only |
| `premature_termination` | reasoning | Premature termination | 0 | 0 | continue or disclose | no | 0 | if a gap remains |
| `total_failure` | permanent | Tool failure total | 0 | 0 | degrade the step | no | 0.30 | always |
| extensions | | | | | | | | |
| `budget_exhausted` | quota | – | 0 | 0 | stop the run | no | 0 | always |
| `bad_request`, `configuration` | permanent | – | 0 | 0 | fallback / mark unavailable | no | 0.05 / 0.10 | always |
| `storage_failure` | transient | – | 1 | 0 | ignore (proceed live) | no | 0 | trace only |
| `planning_failure`, `verification_failed` | reasoning / quality | – | 0 | 0 | replan / disclose | no | 0 | trace / notes |
| `unknown` | permanent | – | 0 | 0 | fall through the chain | yes | 0.10 | always |

The retry counts are *eligibility and bounds* (PRD §48: at most 5). The delay schedule, jitter and
`Retry-After` handling are P33's (`docs/retry.md`); the per-step fallback penalties and the chain walk
are P34's (`config/fallbacks.yaml`, `docs/fallback_chains.md`). Every number is a policy default (TD-178).

## Detection

Classification is by **type and status, never by message text**, so a provider rewording a 429 body
cannot turn a rate limit into a server error.

1. An exception is matched against `exceptions` in order, first `isinstance` match wins; a subclass
   must precede its base (the loader refuses a rule that can never match).
2. A rule marked `refine` lets a status code carried by the exception override it: a bare
   `ToolExecutionError(status_code=429)` is `rate_limited`, a `ToolTimeoutError` with a 500 stays a
   timeout. `httpx.HTTPStatusError` is refined by its response status.
3. `statuses` maps HTTP codes and ranges to kinds (408/504 timeout, 429 rate limit, 401/403 auth,
   404/410 missing, other 4xx bad request, 5xx outage). A status outside the table is `unknown`.
4. An `AraError` nobody has listed is classified by the class it declares (`class_defaults`), so a
   new exception type is handled safely before anyone remembers to add it.
5. Validation failures (`pydantic.ValidationError`, `SchemaValidationError`, bad JSON) are
   `malformed`. Signals the agent raises itself (stale data, a gap, a repeated call) use
   `classify_kind`.

**Unknown is safe.** Anything else (`RuntimeError`, `KeyError`, ...) is `unknown`: permanent, never
retried, counted against the breaker, always disclosed, sent down the fallback chain. An exception
that never declared itself retryable is not retried on a guess.

## Dispatch

`ErrorHandler.decide(classification, RecoveryContext)` returns the next step; it executes nothing.

* `retry` / `wait_retry`: while retries remain, time is left and the circuit is closed; otherwise
  the source is *exhausted*.
* `refetch`: once, then exhausted.
* `skip_tool` / `mark_unavailable` / `fallback`: exhausted at once (`mark_unavailable` is also set).
* **Exhausted** means: the fallback chain if it has another source, else memory, else
  `degrade_step`. The chain is a `FallbackHook`: in production it is `ChainFallbackHook` (P34), true when
  the tool has a variant step to try; a handler built without one uses `NoFallback`, which never
  claims a fallback exists.
* The penalty is charged only when the run continues with lower-quality data (fallback, flagged
  stale data, memory only, degraded); a retry in progress costs nothing.

## Error records and AB-2

`ErrorHandler.record` builds the `ErrorRecord` (now with `error_kind`); `AttemptRecord` carries
`error_kind` too, and a failed tool-call span carries `error_kind` and `recovery`.

The step executor records **every failed tool call** (before P32 only a failed *step* was an
error) and settles them when the step ends: `ErrorHandler.reconcile` marks an error recovered only
when a **later** call in the same step returned usable data (same tool: `retry:<tool>`; another:
`alternative:<tool>`) or memory answered the step (`memory`). Anything else stays unrecovered. An
error is never marked recovered on optimism, and a record refuses `recovered=True` without a method.
A call that *succeeds after failed attempts* is accounted separately (P34):
`ErrorHandler.recovered_in_call` records its failures as recovered by `retry:<tool>` or, when the
chain walker served it, `fallback:<served_by>`.

**Disclosure.** The policy's disclosure column governs a *recovered* error: a retry that worked is
trace-only, a fallback that served is disclosed. An error that was not recovered is always
disclosed, because the record model refuses an undisclosed unrecovered error (PRD §54).

## Where it plugs in

| Seam | Before | Now |
|---|---|---|
| `tools/executor.py::failure_result` | a type table mapped exception to attempt outcome; unknown was `server_error` | asks the policy: outcome, class and kind come from the table |
| executor breaker hook | every failure counted | only kinds with `breaker: true` (outage, timeout, unknown) |
| `RetryPolicy` hook (`NoRetryPolicy`, TD-001) | inert | still inert; P33 reads `Classification.retries` and `retry_after_s` |
| `CircuitBreaker` hook (TD-002) | inert | `CircuitBreakerRegistry` (P35) counts the kinds with `breaker: true` |
| fallback | none | `FallbackHook` port; `ChainFallbackHook` (P34) and `ChainWalker` execute the chain |
| `agent/core.py` | one `ErrorRecord` per failed step | one per failed call plus the step's own, classified |
| `graph/nodes_run.py` | `errors = (run.error,)` | `errors = run.errors + run.error` |
| run summary | none | "Errors: n recorded, r recovered" |

LLM adapters still use their own `exc.transient` check; P33 replaces their retry with the same
policy (the classification already works on every `LLMError`).

## Limits, stated

* The policy numbers are defaults, not measurements (TD-178).
* A provider that returns 200 with an error body is classified by whatever exception the tool
  raises for it; the policy cannot see inside a payload.
* Recovery accounting is per step and per call order: a success that happens to follow an unrelated
  failure counts as its recovery across calls (TD-180); inside one call, retries and fallbacks are
  accounted exactly (P34).
