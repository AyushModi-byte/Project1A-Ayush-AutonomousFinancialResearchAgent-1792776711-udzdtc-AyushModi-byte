# Tool registry, execution pipeline, cache and budget governor

Delivered by P05. Sources: PRD §18–§21, §51, §83; `ARCHITECTURE_BLUEPRINT.md` §6 ("Common
contract") and §13 (layering). Requirements: TOOL-013, FR-008, ERR-002/003, SEC-001.

This document is the operator- and reviewer-facing description of how a tool call happens. It is
not a restatement of the docstrings: it records the decisions, the places where the source document
was found wrong, and the parts that are deliberately inert until a later prompt.

---

## 1. What exists after P05

| Module | Responsibility |
|---|---|
| `tools/base.py` | `BaseTool` contract, `ToolSpec` (resolved metadata), `RunMode` |
| `tools/manifest.py` + `tools/manifest.yaml` | the data that makes the registry dynamic |
| `tools/adapters.py` | four provider envelopes generated from one Pydantic model |
| `tools/tool_registry.py` | registration, spec resolution, availability, validation, publication |
| `tools/executor.py` | the PRD §21 pipeline |
| `ara/schema.py` | one JSON Schema generator shared by the LLM layer and the registry |
| `ara/cache.py` | SQLite TTL cache, stale-if-error gate |
| `ara/quota.py` | persisted per-provider usage counters and provider blocks |
| `ara/budget.py` | quota governor, per-task call/attempt/token/deadline budget |
| `ara/ratelimit.py` | token bucket per provider |
| `ara/http.py` | the httpx client factory (user agents, timeouts, pool limits) |
| `ara/resilience.py` | retry and circuit-breaker **protocols**, with inert defaults |

**No real tool exists yet.** The twelve tools land across P07–P17. The manifest ships complete, and
`ToolRegistry.declared_but_absent()` reports the gap rather than hiding it — failing on an unknown
tool id would have made the manifest unwritable until the last tool existed.

---

## 2. The pipeline, and why the order is what it is

```
execute(name, args)
  │
  ├─ 1. validate args        ── SchemaValidationError → error result, tool never called
  ├─ 2. cache lookup         ── hit → result (cache_hit=True, no attempts, no quota)
  ├─ 3. circuit check        ── open → stale entry if allowed, else error result
  ├─ 4. budget check         ── quota spent → stale entry if allowed, else error result
  ├─ 5. rate-limit acquire   ── waits; refuses if the wait exceeds the deadline
  ├─ 6. execute under timeout
  ├─ 7. validate output + require provenance
  ├─ 8. store in cache
  └─ 9. ToolResult + attempt record, inside a `tool_call` trace span
```

The order is the design, not an accident of implementation. Each step is placed where it is because
the step before it is cheaper or more final:

* **Validation is first** so a malformed call cannot spend a cache lookup, let alone quota.
* **The cache precedes the breaker and the budget.** A hit spends neither, and a tool whose breaker
  is open can still answer from cache. Refusing a free, already-fetched answer because the live
  source is down would be the opposite of resilience.
* **The breaker precedes the budget, which precedes the limiter**, because each refusal costs more
  than the last: the breaker refuses instantly, the quota check is a local read, and the limiter
  *waits*. Waiting out a limiter only to be refused by a quota burns the deadline for nothing.
* **The timeout wraps the call alone**, so a pacing delay cannot eat the tool's own allowance.

Two finer orderings inside step 4 are worth stating because they are easy to get backwards:

* The **provider quota is checked before the logical call is counted**. A call refused for an
  exhausted allowance never reached a provider, so charging the run's research budget for it too
  would make a spent free tier look like an over-ambitious plan.
* **Provider consumption is recorded in both the success and the failure path.** A 429 still moved
  the provider's own counter, so ours has to move too.

### What is raised instead of returned

A tool's own failure comes back as an error *result*, so one dead source cannot abort a plan that
could degrade instead (ERR-004). Three things are raised, because each is a property of the run
rather than of the data:

| Raised | Why |
|---|---|
| `ToolNotFoundError` | asking for an unregistered, disabled or locked tool is a planning bug |
| `BudgetExhaustedError` | the run's budget or deadline is spent; every later call fails identically |
| anything that is not an `AraError` | a defect in the tool — implementations are contracted to translate provider reality into `ara.errors` (Blueprint §6) |

---

## 3. Dynamic capability: the FR-008 mechanism

Source B4.4 requires capabilities to unlock "without code changes". That is true here in a
checkable sense, and `tests/unit/test_tool_registry.py` checks it: the tests write a YAML file, call
`reload_manifest()`, and assert that availability changed, without touching a Python attribute.

A tool's class declares **defaults**; `tools/manifest.yaml` **overrides** them; the registry
resolves the pair into a frozen `ToolSpec`. Nothing in the pipeline reads a tool class attribute
directly — that indirection is what makes the claim hold rather than being aspirational.

`None` in the manifest means "keep the code default", never "clear it". A plain `model_dump` would
have erased a provider the class declares, so `_overrides` copies only the fields that are set.

Overridable without a release: `enabled`, `unlock_after`, `fallbacks`, `provider`, `cache_class`,
`timeout_s`, `cost_requests`, `cost_credits`, `description` (tool descriptions are prompt
engineering — Blueprint §6 — so retuning one is a config change, not a code change).

`reload_manifest()` returns the names whose spec actually changed, so a caller logs the delta rather
than asserting that something moved. A manifest that fails to load leaves the previous one in force:
a bad edit must not silently un-configure a working run.

### Availability is three separate questions

Registered (a wiring question), enabled (a manifest question), unlocked (a run-mode question). All
three raise `ToolNotFoundError`, but the message names which one applied, because each has a
different fix. `ToolRegistry.tool()` deliberately skips the availability check — the executor needs
a disabled tool's *instance* to validate a payload it served from cache.

### Run modes (ADR-012)

`RunMode.ALL_ENABLED` (default) ignores `unlock_after`, so every challenge is satisfiable exactly as
the source specifies. `RunMode.PROGRESSION` enforces it, which is what demonstrates FR-008. Both
exist because the source contradicts itself — see §6.

---

## 4. Caching and TTL

Key = `(tool, canonical args)` via `ara.ids.args_fingerprint` — **the same function the
circular-reasoning guard uses** (PRD §56). If the two drifted apart, the guard would flag a repeat
the cache had already served from a different key, or miss one entirely.

The key is computed from the **validated model**, dumped as JSON, not from the raw mapping. Two
calls differing only in which defaults they spelled out are one logical call, so they get one entry.

TTL is a property of the data, not of the cache: lifetimes live in `config/ttl.yaml`, one per cache
class. A class mapped to `null` is **never cached** — that is how local deterministic operations (a
calculation, a vector search) opt out, rather than every call site remembering not to cache. A tool
declaring no cache class at all is likewise never cached: no declared lifetime means no guess.

Expiry is exclusive at the boundary (`now < expires_at`).

### stale-if-error

When a live call fails or is refused and the only remaining answer is an expired entry, serving it
beats failing the step — **but only because the report says so**. `SqliteCache.get` will not return
an expired entry unless the caller passes `allow_stale=True`, and when it does the entry comes back
with `stale=True`; the executor turns that into a `confidence_penalty` on the result (Blueprint §9
puts stale data at −0.1 to −0.3; the low end is the default because the entry is disclosed either
way). The whole behaviour is switchable in the manifest for a run that must not report stale
figures.

Expired entries are not evicted on the read path, because an expired entry is exactly what
stale-if-error needs. `purge_expired()` is a maintenance action.

A **cache failure is treated as a miss**: it costs quota, never correctness, and the alternative
would let an unreachable cache file abort a run that could still answer. A *corrupt row*, by
contrast, raises — a cache that had stopped working must not look like a cache that was merely
empty.

---

## 5. Budgets: three allowances, deliberately distinct

| Allowance | Where it lives | Resets | Exceeded ⇒ |
|---|---|---|---|
| Provider quota (requests/tokens/credits) | `ara/quota.py`, SQLite, UTC windows | on the provider's calendar | `QuotaExhaustedError` (class `QUOTA`, never retried) |
| Task call/attempt/token budget (ADR-007) | `ara/budget.py` + `Budgets` state model | per run | `BudgetExhaustedError` → graceful degradation |
| Deadline (urgency SLA) | `config/budgets.yaml` → wall-clock deadline | per run | `BudgetExhaustedError` before the call starts |

Rate limiting is a **fourth, separate** concern (`ara/ratelimit.py`): a quota says how many calls
are allowed, a rate limit says how fast they may be spent. Conflating them would make a paced call
look like an exhausted one.

Logical calls and physical attempts are counted separately so a flaky API cannot consume the
research budget through retries, and a per-call attempt ceiling stops one tool in a retry loop
starving the rest of the plan.

### A null limit means unmeasurable, never unlimited

Google publishes no free-tier RPD for Gemini and returns no quota headers (TD-012), so the governor
*cannot* pre-check it. Rather than pretend: `remaining()` reports `None` for that metric, the report
discloses that the remaining quota could not be determined, and `mark_exhausted()` records a 429
that named a spent allowance so the rest of the run stops asking. That recorded block expires with
its own window, because a spent allowance does come back.

Windows are UTC, not local: a counter keyed on the developer's midnight would drift out of agreement
with the provider's own.

Counters persist across process restarts. The allowance outlives the process, and a development loop
that forgot yesterday's spend would exhaust a monthly credit pool in an afternoon.

### Rate limiting

A continuously-refilling token bucket per provider — the only simple shape that both paces a steady
stream and tolerates a short burst. A fixed window would permit `capacity` calls at 11:59:59 and
`capacity` more at 12:00:00, which is the pattern that earns a 429 from SEC.

The binding rate is **chosen per provider, not assumed**: SEC publishes a per-second ceiling, Groq
and Tavily per-minute ones, and where both are present the stricter wins. A provider that publishes
neither is simply unpaced — a disclosed gap (TD-012), not an assumption of generosity.

Pacing is measured on the **monotonic** counter, never wall time, so an NTP correction cannot
produce a negative interval and a free burst. Waits are bounded by the remaining deadline, so a
limiter cannot silently burn an urgent run's SLA.

---

## 6. Where the source document was wrong

Two findings bear directly on this prompt. Per CLAUDE.md §0.4, neither was taken from the source: both
were re-verified first-hand on 2026-10-02.

### R4 — the provider envelopes are not one envelope (ERROR_LOG R4)

Source A2.4 describes the OpenAI function-calling specification as "also used by Anthropic's Claude
tool use". Verified against the providers' own documentation, there are **three** envelopes:

| API | Shape |
|---|---|
| OpenAI **Chat Completions** (and Groq, which is OpenAI-compatible) | `{"type": "function", "function": {"name", "description", "parameters", "strict"}}` — nested |
| OpenAI **Responses** | `{"type": "function", "name", "description", "parameters", "strict"}` — flat |
| Anthropic **Messages** | `{"name", "description", "input_schema"}` — `input_schema`, and no `type` for a custom tool |

The inner JSON Schema really is shared, so the source's underlying advice (write JSON Schema for
your tools) holds; the envelope claim does not. `tools/adapters.py` therefore emits all three plus a
LangChain `StructuredTool`, and both OpenAI-family shapes are published because the nesting is the
commonest cause of a `400` when porting a definition between the two APIs.

Every envelope's schema is validated against the JSON-Schema meta-schema in the test suite, so a
malformed publication is a test failure rather than a provider `400` on the first live run.

### E7 — the unlock ladder contradicts the challenge tool lists

Source §B2.1 expects tools in the very challenges that §B4.4 says unlock them. The numbers are kept
in the manifest as **data** so progression mode can demonstrate the ladder, and the default run mode
ignores them so every challenge is satisfiable as specified (ADR-012). Only the three conflicts the
audit actually evidenced carry an `unlock_after`; inventing the rest would be the fabrication
CLAUDE.md §0.2 forbids.

### R8 — Tavily bills credits, not searches

`web_search` and `news_sentiment` declare `cost_credits: 1`. Counting requests alone would let a run
exhaust the monthly credit pool while reporting budget to spare.

---

## 7. Deliberately inert until later prompts

`ara/resilience.py` defines the `RetryPolicy` and `CircuitBreaker` **protocols** and ships two
placeholder implementations:

* `NoRetryPolicy` — one attempt, no retry, no sleep (TD-001, real policy in P33).
* `AlwaysClosedBreaker` — never opens, but *does* count successes and failures (TD-002, real breaker
  in P35).

Both are inert on purpose: nothing in the system may claim recovery behaviour it does not have
(CLAUDE.md §0.2). The counts cost nothing and make the P35 swap observable — a run under the
placeholder and a run under the real breaker see the same call sequence. Swapping either in is a
constructor argument, not a change to the pipeline.

The executor also does **not** walk the fallback chain; that is P34. `ToolRegistry.fallbacks_for()`
already filters a chain to tools that are actually callable, so the P34 walker will never spend an
attempt discovering that its next link is unregistered or locked.

Why these protocols live in `ara` rather than `agent`: Blueprint §13 layers `tools` below `agent`,
so the executor cannot import `agent.circuit_breaker`. One definition in the bottom layer,
re-exported upward, is the resolution ADR-020 used for `TokenUsage`.

---

## 8. Security and observability notes

* **Schema failures never echo the offending value.** `jsonschema`'s own message interpolates it
  (`'sk-live-…' is not of type 'integer'`), and a tool argument can carry a key, so the message is
  rebuilt from the *schema* side of the failure. The two keywords whose messages name only property
  names (`required`, `additionalProperties`) keep their wording, because "'ticker' is a required
  property" is far more useful than the generic form. (SEC-001; mirrors Pydantic's
  `hide_input_in_errors`.)
* **Every call emits one `tool_call` span** carrying the tool, provider, cache class, breaker state,
  status, cache-hit flag, attempt count and latency. Span attributes are redacted on the way in and
  again on close.
* **A successful result must carry provenance.** A tool that returns an unsourced payload fails
  loudly rather than producing an uncitable claim (Blueprint §5).
* **SEC identification is a compliance requirement, not a courtesy.** `ara/http.py` builds the
  mandated `User-Agent` from configuration, so it cannot be forgotten at a call site; EDGAR serves
  403 without it.

---

## 9. Usage

```python
from ara.budget import BudgetGovernor, TaskBudget
from ara.cache import SqliteCache
from ara.config import load_budgets_config, load_ttl_config
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from ara.tracing import Tracer
from tools.executor import ToolExecutor
from tools.tool_registry import ToolRegistry

budgets = load_budgets_config()
registry = ToolRegistry()               # reads tools/manifest.yaml
registry.register(MyTool(client=...))   # tools arrive with their clients injected

store = QuotaStore("data/budget.sqlite3")
executor = ToolExecutor(
    registry,
    cache=SqliteCache("data/cache.sqlite3", ttl_config=load_ttl_config()),
    governor=BudgetGovernor(budgets=budgets, store=store),
    limiter=ProviderRateLimiter(budgets),
    tracer=Tracer(trace_id=trace_id),
    task_budget=TaskBudget.for_report("company_profile", "urgent", config=budgets),
)

result = await executor.execute("my_tool", {"ticker": "MSFT"})
```

Publishing the tool list to a model:

```python
registry.definitions("openai_chat")       # Groq / OpenAI Chat Completions
registry.definitions("openai_responses")  # OpenAI Responses
registry.definitions("anthropic")         # Anthropic Messages
```

Only *available* tools are published: a model shown a locked tool would call it and get an error it
cannot act on.

---

## 10. Tests

| File | Covers |
|---|---|
| `tests/unit/test_tool_base.py` | contract checks at class definition, spec validation, schema generation and payload validation (incl. the no-value-echo guarantee) |
| `tests/unit/test_tool_manifest.py` | loader rejections, plus consistency of the *shipped* manifest against `budgets.yaml`, `ttl.yaml` and the Blueprint twelve |
| `tests/unit/test_tool_adapters.py` | all three envelopes against the meta-schema, the R4 distinctions, the LangChain bridge |
| `tests/unit/test_tool_registry.py` | registration, spec resolution, availability, run modes, and the FR-008 manifest-edit criterion |
| `tests/unit/test_tool_executor.py` | the full pipeline incl. the P05 acceptance test, step ordering, stale-if-error, failure results, concurrency |
| `tests/unit/test_cache.py` | TTL boundaries with a fake clock, stale gate, persistence, corrupt rows, concurrent writers |
| `tests/unit/test_quota.py` | UTC windows, per-metric counters, blocks, persistence across a reopened database |
| `tests/unit/test_budget.py` | quota refusals, task call/attempt budgets, deadlines, unmeasurable limits |
| `tests/unit/test_ratelimit.py` | exact token-bucket timing on a fake clock, deadline-bounded waits, per-provider rates |
| `tests/unit/test_http_and_resilience.py` | client defaults, SEC user agent, and that both resilience placeholders are genuinely inert |

Test doubles live in `tests/fixtures/tools.py` (CLAUDE.md §0.2 permits fixtures only under
`tests/`). `EchoTool` performs no I/O and cites `DocType.CALCULATION`, so nothing it produces can be
mistaken for retrieved data.

## 11. Added in P08: per-call cache classes and per-adapter metering

**`BaseTool.cache_class_for(args)`** (ADR-036). The executor resolves a call's cache class after
validation as: an explicit `cache_class` argument, else the tool's own choice for *these* arguments,
else the spec's default. `financial_data_api` uses it to keep an annual statement for 30 days and a
quarterly one for 7 (closes TD-021).

**A tool may declare no executor-level provider** (`provider: null`, `cost_requests: 0`) when one call
can touch several providers (ADR-033). The executor then neither checks nor charges a quota for it, so
the tool must meter each provider itself with the same `BudgetGovernor` and `ProviderRateLimiter`
(`tools/fin_providers.py::ProviderGuard`). Only do this deliberately: it moves the enforcement into the
tool, and the tool's tests must prove it.
