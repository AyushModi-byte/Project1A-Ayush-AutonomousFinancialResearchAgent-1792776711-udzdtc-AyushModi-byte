# Retry, backoff and jitter (P33)

`ara/retry.py::ExponentialBackoffRetry` is the real implementation of the `RetryPolicy` seam that
had been inert since P05 (TD-001 closed). It is a thin layer over `tenacity` (PRD §47): tenacity owns
the attempt loop and the awaiting, and the module supplies the three decisions tenacity asks for.
It is configured by `config/retry.yaml` and consults the error policy (`docs/error_handling.md`)
for the one question that is not about timing: *is this failure retryable at all?*

## The schedule

```
backoff_n = min(initial_delay_s * multiplier ** (n - 1), max_delay_s)
delay_n   = max(backoff_n, Retry-After) + uniform(0, jitter_max_ms) / 1000
```

With the shipped defaults (source A4.3, PRD §48-§49) the waits before retries 1 to 5 are
**1, 2, 4, 8 and 16 seconds, each plus 0-500 ms of jitter**: five retries, six attempts in all. The
test asserts the schedule exactly with an injected sleeper and random generator; nothing sleeps.

* **`Retry-After`** is honoured when larger (PRD §48), not when smaller. A hint longer than
  `max_retry_after_s` (60 s) means the allowance will not clear inside this run, so the call is *not*
  retried and the fallback chain takes over (the reason is left on the exception's context as
  `retry_stopped`).
* **The cap** `max_delay_s` (30 s) bounds the backoff component and is configurable.
* **Jitter** is additive and uniform, drawn from an injected `random.Random`.

## Whether to retry

A failure is retried only if the error policy classifies it as a transient kind, and no more often
than the smaller of that kind's `retries` and the operation's `max_retries`. Auth, malformed,
missing, quota, circuit-open and unknown failures are raised at once; a cancellation is never
retried. A retry is also declined when:

* the run's attempt allowance is spent (`TaskBudget.can_attempt`: the per-call ceiling or the
  run-wide budget; ADR-007);
* the task deadline cannot accommodate the wait plus one more attempt (PRD §50; a configurable
  margin, default 1 s);
* the provider's `Retry-After` exceeds the ceiling.

Each declined retry raises the **original** exception (not a wrapper), so every `except` clause and
every classification keeps working; a bound reached by ordinary exhaustion leaves no `retry_stopped`.

## Overrides

`config/retry.yaml` `overrides` are keyed by the operation label (`tool.<name>`, `<provider>.<method>`);
an exact key beats a glob, a glob beats the defaults. Shipped: `tool.web_search` retries at most 2
times (every attempt spends a credit of a 1,000-credit monthly allowance, ADR-006), and `gemini.*` /
`groq.*` at most 2 (the router can move to another model; waiting out a long ladder on one free-tier
model while others are idle is the worse trade).

## What a retry costs, and what it records

Inside the tool pipeline (`tools/executor.py::_invoke`) **every physical attempt** is charged to the
provider's allowance (a 429 still moved the provider's own counter), and **every retry** first
re-checks that allowance (a spent quota stops the retries and is not charged), waits for a limiter
permit, and is counted against the run's attempt budget separately from the logical call (ADR-007).
The first attempt is accounted for by the pipeline as before; the policy accounts for the rest.

One `AttemptRecord` is made per attempt (number, the delay that preceded it, the jitter inside that
delay, latency, outcome, class and kind), appears on `ToolResult.attempts`, and is an `attempt` span
nested inside the `tool_call` span. A failure carries its trail on the exception
(`ara.attempts.trail_of`).

## Per-tool connect and read timeouts (PRD §50)

`tools/manifest.yaml` may set `timeout_s` (the per-call ceiling, enforced by the executor around
each attempt), `connect_timeout_s` (default 5 s) and `read_timeout_s` (default: the ceiling) per tool.
Tools share one HTTP client, so the executor wraps each attempt in `ara.http.request_timeouts(...)` and
the client's request hook stamps the active timeouts on the request: a dead host fails after its
connect timeout (and the chain starts) while a slow response gets the tool's own allowance. Outside a
tool call the client keeps the timeouts it was built with (LLM and SEC clients are unaffected).

## The LLM adapters

`graph.wiring.build_router` gives every adapter an `ExponentialBackoffRetry` (the P02 placeholder
is replaced in production); a test injects a different policy with `retry=`. The adapters' own
default stays `NoRetryPolicy` on purpose: constructing an adapter without a policy must not sleep.
A Groq 429 with `retry-after: 4` waits 4 to 4.5 s and succeeds; a 503 waits 1 to 1.5 s; an auth failure
is not retried; a daily-quota `retry-after` of two hours goes straight to the router's next candidate.

## Limits, stated

* The numbers are policy defaults, not measurements (TD-182).
* The circuit breaker is told once per *logical call* that failed after its retries, not once per
  attempt; P35 decides whether that is right (TD-183).
* The fault injector sits above the executor, so an injected fault is not retried: rehearsals still
  exercise the fallback path, not the retry path (TD-029, TD-183).
* A malformed response is not retried (it is permanent); the one re-fetch the Blueprint allows is a
  dispatcher decision nothing executes yet (TD-184).
