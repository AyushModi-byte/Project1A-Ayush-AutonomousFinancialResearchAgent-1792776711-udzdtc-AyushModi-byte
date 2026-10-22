# Testing strategy, cassettes and fault injection

Delivered by P06. Sources: PRD §67–§73; `ARCHITECTURE_BLUEPRINT.md` §11. Requirements: ERR-006,
TEST-001..003, SEC-001.

This is the operator- and reviewer-facing document for *how* ARA-1 is tested: which layer catches
what, how a recorded fixture is produced and kept clean, and how a deliberate failure is injected and
told apart from a real one.

---

## 1. The pyramid, and what each layer is for

| Layer | Directory | What it proves | Network |
|---|---|---|---|
| Unit | `tests/unit/` | models refuse bad data; formulas, TTLs, buckets and classifications are right | blocked |
| Component | `tests/component/` | one tool or adapter against recorded response shapes | blocked (respx) |
| Integration | `tests/integration/` | registry + cache + limiter + budget together; graph sub-paths | blocked, except `live` |
| E2E | `tests/e2e/` | the eight challenge queries, offline from cassettes and live | blocked, except `live` |
| Stress | `tests/stress/` | every tool x every fault kind through retry, breaker and fallbacks; 5 concurrent tasks stay apart; queueing; quota and memory races; max context; all-APIs-down; progression unlock | blocked (`-m stress`; the whole-graph ones are also `slow`) |
| Faults | `tests/faults/` | the injector itself, and recovery under injected failure | blocked |

**Network is forbidden by default.** `pytest-socket` blocks every outbound connection except loopback
(ADR-013, TD-009 — loopback is permitted because asyncio's Windows event loop uses a localhost
socketpair). A test that reaches the internet fails on the socket, not on an assertion, so an
accidental live call cannot pass quietly.

**Live tests are opt-in and marked.** `@pytest.mark.live` tests are skipped unless `ARA_LIVE=1`
(`make live`). They spend free-tier quota, so they are never part of `make check`.

**Determinism is a requirement, not a preference** (CLAUDE.md §2). Three shared fixtures in
`tests/conftest.py` provide it, so no test hand-rolls its own and drifts:

| Fixture | Gives you |
|---|---|
| `fake_clock` | a clock the test advances by hand (TTLs, deadlines, latency) |
| `fake_sleeper` | a sleeper that advances `fake_clock` instead of waiting — **no test sleeps for real** |
| `seeded_rng` | a generator seeded with `DEFAULT_TEST_SEED`, so a CI failure reproduces locally |
| `injected_registry` | a `FaultInjector` plus the `CountingRunner` it wraps |

---

## 2. Cassettes: recorded fixtures

A cassette is a **real captured HTTP interaction**, stored as JSON and replayed offline. Mocks are
permitted only under `tests/` (CLAUDE.md §0.2), and a cassette is the honest alternative to a
hand-written mock: the shape in the file is a shape a provider actually produced.

### Layout

```
tests/fixtures/<tool>/<name>.json     # the cassettes
tests/cassettes/                      # the engine (never imported by production code)
```

### respx, not vcrpy (ADR-024)

Every client in this project is an `httpx.AsyncClient` (ADR-014), respx intercepts at the httpx
transport layer, and it was already a dev dependency used by the P02 adapter tests. vcrpy's httpx
support is a shim over a library built for `requests`/`urllib3`; adopting it would have added a
dependency to get a worse fit.

### Two modes, and the default is the safe one

```bash
pytest tests/component/            # replay (default): offline, deterministic
ARA_RECORD=1 pytest tests/component/ -m live   # record: real calls, spends quota
```

Replay is what you get if you forget the flag, so a forgotten flag costs nothing. Recording requires
`ARA_RECORD` to be exactly `1` — `ARA_RECORD=true` is treated as a typo, not as consent to spend a
free tier.

### Matching

On **method + scrubbed URL**, in order of first appearance. A request is served by the first
unconsumed interaction with that fingerprint.

* *Why order matters*: pagination and retry are both "same URL, different response", and ordered
  replay reproduces them exactly.
* *Why not the body*: a client that reorders two JSON keys has changed nothing behaviourally, and
  matching on the body would make the cassette brittle against that.
* *Why the **scrubbed** URL*: the recording stored `apikey=***`, so the replaying client's key —
  real, dummy or absent — is scrubbed the same way before lookup. Replay therefore works on a machine
  with no credentials at all.

A miss raises `CassetteMissError` naming the request and what the cassette holds. It is never a
passthrough: a test that has drifted from its fixture fails loudly, and `pytest-socket` would have
blocked it anyway — two independent guarantees rather than one.

### Scrubbing: the part that matters

Cassettes are committed, so the scrubber is the last thing between a recording session and a key in
git history. Three passes, applied before the file is written:

1. **Headers** — deny-listed names (`authorization`, `x-api-key`, `cookie`, `set-cookie`, …) plus
   anything `ara.logging.is_sensitive_key` flags. A *deny* list, not an allow list, because a
   cassette's value is in the incidental headers — `x-ratelimit-remaining`, `content-encoding`, a
   redirect `location` — and an allow list would silently drop the thing the fixture was recorded to
   exercise.
2. **Query parameters** — `key` (Gemini), `apikey` (FMP), `api_key`, `token`, plus anything the shared
   key-token matcher flags. Ordinary parameters survive, because they are what the cassette is matched
   on.
3. **Bodies** — through `ara.logging.redact`, which masks by sensitive *key* and by registered secret
   *value*. That is what catches a provider echoing `{"api_key": "…"}` back inside an error.

Reusing `ara.logging`'s redaction rather than writing a second matcher is deliberate: two
implementations would drift, and the one guarding the cassettes would be the less exercised of the
two. It also inherits ADR-019's key-*token* matching, so a search tool's `keywords` parameter is not
destroyed by a naive substring rule.

Every test that writes a cassette plants a canary secret and asserts it is absent from the bytes on
disk. A cassette is also only saved on a **clean** exit from the record block — a cassette captured
from a crashed run would hold half an interaction sequence.

### Coverage honesty

The capture, scrub, format, matching and save-on-success logic is fully unit-tested offline. The one
leg that cannot be — respx passing a request through to a real provider — is covered by
`tests/integration/test_cassette_recording.py`, which is `live`-marked. See TD-026.

---

## 3. Fault injection

`agent/fault_injection.py` is **production-visible**, unlike the cassette engine, because Challenge 8
is a real run of the real system under a 50% failure rate on `financial_data_api` and
`sec_filing_search`. A harness that existed only in the test suite could not produce that artefact.

### It cannot fire by accident

* The default `FaultConfig` holds no rules and reports `active=False`; the injector then delegates
  every call untouched.
* An **active** profile with no seed is rejected at construction. The acceptance criterion is a
  *reproducible* fault sequence, and an unseeded run cannot provide one.
* Constructing an active injector emits a `fault_injection_active` warning naming the profile, the
  seed and every rule, so a run injecting failures says so in its own logs rather than looking like a
  broken system.
* An unknown profile name is a `ConfigError`, never a fall back to `off`: a Challenge 8 run that
  quietly injected nothing would report resilience it never demonstrated.

### The seven fault kinds, and their classification

Each kind maps to one typed exception, so an injected failure is shaped *exactly* like a real one —
same `ErrorClass`, same `AttemptOutcome`. A rehearsal that produced a differently-shaped failure would
rehearse nothing.

| Kind | Exception | `ErrorClass` | `AttemptOutcome` |
|---|---|---|---|
| `timeout` | `ToolTimeoutError` | transient | `timeout` |
| `rate_limited` | `ToolRateLimitError` | transient | `rate_limited` |
| `server_error` | `ToolUnavailableError` | transient | `server_error` |
| `malformed_json` | `SchemaValidationError` | permanent | `malformed` |
| `auth_error` | `ToolAuthError` | permanent | `auth_error` |
| `empty_result` | `DataQualityError` | quality | `data_quality` |
| `stale_data` | `StaleDataError` | quality | `data_quality` |

### Every fault is a failure — never a fabricated success

There is deliberately **no** "wrong value" or "plausible but incorrect number" fault kind. Injecting
fabricated financial data is exactly what CLAUDE.md §0.2 forbids, and a report built on it would be
indistinguishable from a real one. `empty_result` and `stale_data` therefore model *quality*
failures — the call completed and returned nothing usable — rather than invented payloads. A test
asserts, for all seven kinds, that the result carries no `data` and no `provenance`.

### Telling rehearsal from reality

| Where | How |
|---|---|
| Trace | a distinct `injected_fault` span kind, carrying `fault_kind`, `profile`, `seed` and `injected: true`. A reader filters by kind rather than matching a message string. |
| Logs | an `injected_fault` warning per fault, plus the `fault_injection_active` line at construction |
| Result | the error message begins with `[INJECTED FAULT]`, for a `ToolResult` that has travelled away from its span |

`SpanKind.INJECTED_FAULT` is not in the Blueprint §12 kind list, which enumerates what a *production*
run emits. Adding it is the deviation that makes the Challenge 8 requirement checkable; it is recorded
in ADR-025.

### Determinism

The RNG is drawn **once per call on a governed tool**, before anything else happens. Two consequences
the tests pin down:

* the fault sequence depends only on the seed and the order of governed calls, so interleaving calls
  to *ungoverned* tools cannot shift it;
* an injected fault **replaces** the call — the wrapped executor is never reached — so no quota is
  spent discovering a failure we chose, and the sequence cannot depend on what a provider happened to
  do.

### Profiles (`config/faults.yaml`)

| Profile | Rate | Provenance |
|---|---|---|
| `off` | — | the default; no rules, no seed needed |
| `baseline` | 10% on every tool | ledger row **B-17** (source B4.1), audited `OK` |
| `challenge_8` | 50% on `financial_data_api` and `sec_filing_search` only | ledger row **B-09** (source B2.1), audited `OK` |
| `always_timeout` / `always_rate_limited` / `always_auth_error` | 100%, one kind | for isolating a single recovery route |

Both rates are cited to **audited ledger rows**, not copied from the source text (CLAUDE.md §0.4).
Neither is a factual claim about the world, so neither can be "wrong"; what the audit established is
that the 10% baseline and the 50% challenge rate coexist deliberately rather than contradicting each
other.

The `off` key is quoted in the YAML. That is load-bearing: YAML 1.1 resolves a bare `off` to the
boolean `false`, so an unquoted key becomes `False` and no lookup by the string `"off"` can match it.

### Usage

```python
from agent.fault_injection import FaultInjector, load_fault_config

runner = FaultInjector(
    executor,                                    # any ToolRunner
    config=load_fault_config("challenge_8"),
    tracer=tracer,
)
result = await runner.execute("financial_data_api", {"ticker": "NVDA"})
```

`FaultInjector` satisfies `tools.executor.ToolRunner`, which `ToolExecutor` also satisfies, so
inserting it is a constructor argument where the graph is assembled and no call site changes.

---

## 4. Two defects P06 surfaced in earlier prompts

Both were found by building this harness, and both are fixed with regression tests.

**A timeout was classified permanent.** `asyncio.wait_for` raises the builtin `TimeoutError`, which
carries no `ErrorClass`, and `failure_result` treats an unknown exception as permanent — correctly, since
an exception that never declared itself retryable must not be retried on a guess. The consequence was
that ERR-001 would never retry a timeout, which is the single most retryable thing a provider does.
The executor now wraps it in `ToolTimeoutError`. P05 also had no typed errors for 429/503/auth, so all
three classified as a generic `server_error`; `ToolRateLimitError`, `ToolUnavailableError` and
`ToolAuthError` now mirror the existing LLM hierarchy, and P07+ tools will translate HTTP reality into
them.

**A module-scope logger froze its configuration, bypassing redaction.**
`structlog.get_logger().bind(...)` materialises the configuration *at bind time*. `ara.logging.get_logger`
did exactly that, so a logger created during import — the natural place for one — would keep whatever
configuration existed before `configure_logging` ran, write unstructured output to stderr, and **bypass
the redaction processor entirely**. `agent/fault_injection.py` was the first production module to hold
one, which is how this came to light. `get_logger` now returns a lazy proxy, so binding is deferred to
the first log call. This is a secrets-hygiene fix (SEC-001), not a formatting one, and
`test_a_module_scope_logger_honours_configuration_set_after_import` plants a canary to prove it.

## 4a. A third defect, found by P07's first recording

**The recorder captured nothing.** `play(..., RECORD)` used respx's `pass_through()` and read
`router.calls`, but a pass-through call has *no response*, so `call.has_response` was always false and
every cassette was written with an empty `interactions` list. P06's only test of that path was
`live`-marked and skipped, so it shipped unexercised; P07's first recording session produced two
empty files. Fixed (ADR-031): recording now wraps `httpx.AsyncHTTPTransport.handle_async_request`,
reads the real response, and `capture` stores the body decoded, drops the wire-encoding headers
(`content-encoding: gzip` beside a decoded body made replay try to gunzip text) and refuses a body
that is not valid UTF-8 rather than store it lossily. `tests/unit/test_cassette_recording_offline.py`
now proves all of it against a loopback server - no real network, but the real httpx transport,
gzip and streaming - which is what P06 should have had.

**Composed cassettes.** A tool's traffic may be split across cassettes (SEC's 900 KB ticker file is
recorded once in `registry`; each filing set has its own). `tests/component/sec_support.py::replay`
answers each request from the first cassette holding an unconsumed match, records the requests the
code under test really sent (for User-Agent and rate assertions), and can timestamp them on a fake
clock. `scripts/record_sec_cassettes.py` records by running the real tool, refuses to overwrite an
existing cassette, and replaces the operator's contact address in recorded request headers with
`sec-contact@example.invalid`.

---

## 5. Running the suite

```bash
make check     # the gate: ruff + format + mypy --strict + import contracts + pytest with coverage
make test      # pytest only, with coverage
make live      # ARA_LIVE=1 pytest -m live  (spends free-tier quota)
make ledger    # Error Audit artefacts: unresolved claims must be 0
make schemas   # regenerate docs/schemas/ and docs/data_models.md
```

Coverage gate is 80%; the suite currently sits well above it. Recording cassettes is a separate,
deliberate act:

```bash
ARA_LIVE=1 ARA_RECORD=1 pytest tests/integration/test_cassette_recording.py
```

---

## 6. Tests delivered by P06

| File | Covers |
|---|---|
| `tests/unit/test_cassettes.py` | mode selection, layout, replay determinism and closure, every loader rejection, capture/scrub/save, and the canary-absent guarantee |
| `tests/faults/test_fault_injection.py` | off-by-default, the seven kinds and their classification, measured rate vs configured rate, the two acceptance criteria, profile loading |
| `tests/integration/test_cassette_recording.py` | `live`: the record path's network leg, and that the mandated SEC `User-Agent` survives scrubbing |
| `tests/unit/test_tool_executor.py` (extended) | the timeout-classification fix and one case per typed tool error |
| `tests/unit/test_logging.py` (extended) | the late-configuration regression, with a canary |

Helpers: `tests/faults/helpers.py` (`CountingRunner`, `binomial_tolerance`) and
`tests/fixtures/tools.py` (`FakeClock`, `FakeSleeper`, the tool doubles).

The rate test's acceptance band is four binomial standard deviations, stated as a formula rather than
a tuned constant so it scales with the trial count: a tolerance generous enough for 200 trials would
be meaningless at 20,000, and one tuned for 20,000 would make the suite flaky at 200.

## P08 addendum: cassettes across tools, and a recorder that records failures on purpose

`tests/component/fin_support.py::replay` composes cassettes from any tool directory (`"tool/name"`
reaches another tool's), so T04's XBRL tests reuse T01's SEC ticker file and Palantir `companyfacts`
instead of re-recording them. `scripts/record_fin_cassettes.py` records one cassette per provider,
ticker and statement, and records four real *failures* - FMP's 402 for an unknown symbol and 401 for a
bad key, Yahoo's empty 200, Alpha Vantage's 200-with-a-message - by catching the typed error *inside*
the recording block (a block that raises writes nothing, ADR-031). Alpha Vantage is recorded through its
public `demo` key, so no personal key is stored. `test_record_fin_cassettes.py` checks every committed
cassette for a leaked key or address.
