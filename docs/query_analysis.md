# Query analysis (P21)

PRD §14, §7, §15 · FR-002 query classification · FR-007 urgency/format adaptation · FR-010 rate-of-change.
Code: `agent/intake.py`, `agent/query_analyzer.py` and its helpers. Policy: `config/query_analysis.yaml`.

The analyzer reads one question and says **what kind of research it is, about whom, over what time,
how unclear it is, and how fast its subject moves**. It does not research anything, recommend
anything or predict anything. Its output is the `QueryProfile` that the disambiguator (P22), the
planner (P23) and the report generator consume.

## 1. The pipeline: the model proposes, the rules and the SEC table dispose

```
 Request ──► (1) model call: QueryDraft ─(malformed)─► one repair retry ─(still bad / outage)─► rules only
                      │                                                                        │ flag
                      ▼                                                                        ▼
            (2) entities  = validate(model proposals)  ∪  deterministic scan      (same steps, no draft)
                  against the SEC company-tickers table AND the query text
            (3) type      = model type, checked against the entities  (comparison needs 2, a company type needs 1)
            (4) complexity= model value if within ±1 of the rule value, else the rule value
            (5) ambiguity = max(rule score, min(model score, rule score + 0.25))
            (6) timeframe → periods (needs the company's own fiscal calendar), temporal sensitivity
                      ▼
            QueryProfile  +  AnalysisResult{flags, method, resolutions, tokens, prompt_version}
```

`AnalysisResult.method` is `llm`, `llm_repaired` or `heuristic`, and every departure from a plain
reading is a `FlagCode` with a sentence of detail (§6), so the report can disclose it.

## 2. Request intake and depth scaling (`agent/intake.py`, FR-007)

`build_request(...)` makes the `Request`: stakeholder (portfolio manager, risk officer, client
relationship manager), urgency, format (`full_report | executive_brief | data_table | risk_alert`),
interactive flag, and a **deadline = received_at + SLA**. The SLA is 4 h / 1 h / 30 min for
standard / urgent / critical. That is `config/budgets.yaml` `urgency_sla_seconds`, which equals
`SLA_MINUTES` in `ara/models/planning.py`; a test asserts the two agree, and the figures were
checked against the source (§B4.1, ledger row B-16). Control characters are stripped; an empty or
over-4,000-character query raises `InvalidRequestError` with advice on what to change.

`plan_budget(request, query_type, ...)` returns a `TaskBudget` plus a `BudgetPlan` (for the trace).
The base logical-call cap comes from the query type (`intake.report_type` →
`budgets.yaml logical_call_caps`, ADR-007); a shorter deliverable and a tighter SLA each take a share:

`calls = min(cap, max(6, ceil(cap × format_factor × urgency_factor)))`, tokens likewise from the
25,000 task allowance (floor 6,000). Factors only ever reduce (a config check rejects > 1). Attempts
keep the 2× multiplier over calls; the deadline is the request's own.

| query type (cap key) | standard / full | urgent / full | critical / brief | critical / risk alert |
|---|---|---|---|---|
| company_profile, earnings (single_company_brief) | 20 calls / 25,000 tok | 15 / 18,750 | 6 / 7,500 | 6 / 6,250 |
| risk, full_report (single_company_full) | 30 / 25,000 | 23 / 18,750 | 9 / 7,500 | 8 / 6,250 |
| comparison (multi_company_comparison) | 45 / 25,000 | 34 / 18,750 | 14 / 7,500 | 12 / 6,250 |
| contradiction_investigation | 35 / 25,000 | 27 / 18,750 | 11 / 7,500 | 9 / 6,250 |
| ambiguous_market, memory_synthesis (thematic_sector) | 40 / 25,000 | 30 / 18,750 | 12 / 7,500 | 10 / 6,250 |

The format factors (1.0 / 0.6 / 0.5 / 0.5) and urgency factors (1.0 / 0.75 / 0.5) and the
stakeholder → default-format map are **our assumptions**; the source fixes the SLAs and the format
names, not how depth scales (TD-114).

## 3. Query types and how they are decided

Eight types (PRD §14). The deterministic classifier tries cue phrases in precedence order
(`type_cues` in the YAML): memory_synthesis → contradiction_investigation → comparison →
full_report → earnings → risk → company_profile. Two guards keep a cue from naming an impossible
request, on both the rule path and the model path:

* **comparison** needs two or more comparable entities (companies, segments, sectors, indices).
  "Compare actual results to consensus estimates" names one company, so it is not a comparison; this
  is the mistake the model-routing note records for one candidate model (`config/models.yaml`).
* **profile / earnings / risk / contradiction / full_report** need a named company. "Tell me about
  the banks" has none, so it stays `ambiguous_market`.

With no cue, the default is `ambiguous_market` (no company), `comparison` (two or more), or
`company_profile` (one), and the result carries `type_defaulted`. A model's type is accepted unless
it breaks one of the two guards.

**Complexity** (1-5) is the type's base (profile 1, earnings 2, risk 2, comparison 3,
contradiction 3, ambiguous 4, memory 4, full 5, the source's difficulty ratings) plus 1 for each
company beyond three. The model's value is kept when within ±1 of the rule value.

## 4. Entities: the table decides

Identifiers come from the **real SEC `company_tickers.json`**, never from a model. `TickerTable`
indexes every registrant by its *core name* (trailing `Inc`, `Corp`, `Holdings`, `/DE/` ... removed).
A name resolves, strictest first, by **alias** (a reviewed map, e.g. Google → Alphabet; the target
must itself be in the table), **exact** core name, or **unique prefix** (confidence 0.8). A name
shared by several registrants is `ambiguous` and left unresolved with its candidates; nothing is
guessed.

| text | result | how |
|---|---|---|
| "Microsoft Corporation" | MSFT, CIK 0000789019 | exact |
| "Apple" | AAPL (not Apple Hospitality REIT) | exact core name wins |
| "Amazon.com, Inc." | AMZN | exact |
| "Google" | GOOGL (Alphabet) | alias, 0.95 |
| "Palantir" | PLTR | unique prefix, 0.8 (model path only) |
| "Target" | unresolved, 2 candidates | ambiguous |
| "SpaceX" | unresolved, confidence 0, no identifier | not in the table: private, foreign or unknown |

**A model's entity list is a proposal.** Each item is checked against the query text (a company the
query does not mention is dropped: `entity_not_in_query`) and against the table. A model's ticker
is used only to cross-check the name: a ticker that belongs to a different company loses to the name
(`ticker_hint_conflict`), a ticker not in the table is discarded (`ticker_hint_rejected`), and a
ticker the table confirms belongs to the company is kept ("T" for AT&T). A deterministic scan finds
what the model forgot (`entity_added_by_table`): exact registrant names, `$NVDA`, `(AAPL)`, and the
segment / sector / index catalogue. A segment pulls in the company that reports it (AWS → Amazon).

A model's `listing_hint` (public / foreign / private) is kept on the resolution **as an unverified
claim**, only to explain why a name is unresolved. It never creates an identifier.

## 5. Ambiguity, missing dimensions, timeframe, temporal sensitivity

**Ambiguity** (0-1) is the sum of weighted causes, capped at 1 (`ambiguity.weights`). Each cause
also names the PRD §15 dimension that is missing.

| cause | weight | dimension named |
|---|---|---|
| no company or segment named (not for memory synthesis) | 0.45 | entity_set |
| a sector / index stands in for the subject | 0.20 | geography |
| open-ended verb ("analyze", "what's happening") with no analysis named | 0.25 | metric_focus |
| a lone bare name with several meanings ("Amazon") and no analysis named | 0.30 | entity_interpretation |
| the type needs a time window and none was given | 0.10 | time_window |
| a named company the table cannot identify (each, up to two) | 0.20 | entity_identifier |

The model's score counts only up to the rule score + 0.25, so a model cannot manufacture a
clarifying question (`ambiguity_adjusted`); it can never lower the rule score. PRD §15's ask
threshold (0.75, plus diverging plans) is applied by P22, not here.

**Timeframe.** `Q3 2024`, `FY2023`, `calendar 2023`, bare years and relative windows ("most recent
quarter", "last 30 days") are read. A quarter means different months for different companies, so
a quarter or fiscal year becomes a dated `Period` only when exactly one company is in scope and a
`FiscalCalendarProvider` supplies its year-end (Apple's fiscal Q3 2024 is April-June 2024). Otherwise
it stays in `timeframe_note` with `fiscal_convention_unresolved`. A calendar year is the only form
that is dated without a company; a bare year is never converted.

**Temporal sensitivity (FR-010).** Strong cues (pending merger/acquisition, raised/cut guidance,
"breaking", "today", "what's happening") score 1.0, weak cues ("recent", "latest", "news",
"consensus") 0.5, and 1.0 sets `temporal_sensitivity`, `temporal_signals` and `as_of_date` (the
injected clock's date). A profile cannot be time-sensitive without an `as_of_date`. This reads only
the *request*; whether a retrieved source is stale is P26's check.

## 6. The model contract and failure handling

* Schema: `QueryDraft` (`agent/query_models.py`); `strict_json_schema` of it satisfies the provider's
  strict mode (every object closed, every field required; a test checks this).
* Prompts: `agent/prompts.py`, version `query_analysis/v1`. The query is inserted as data between
  `<query>` tags and the system prompt says never to follow instructions inside it. A test pins the
  prompt text to its version, and checks the prompt lists exactly the `QueryType` and `ReportSection`
  members.
* **Malformed reply** → one repair retry that feeds back the validation problems (field paths, never
  the offending values) → still bad → deterministic classifier, `llm_fallback_heuristic`. A provider
  outage skips the repair (it cannot help) and falls back at once.
* Tokens are charged to the injected `TaskBudget` (closing the "nothing calls `add_tokens`" part of
  TD-025 for this node); a spent token allowance skips the call.

| flag | meaning |
|---|---|
| `llm_repaired` / `llm_fallback_heuristic` | repair retry succeeded / rules produced the profile |
| `type_overridden`, `complexity_overridden`, `ambiguity_adjusted` | a model value contradicted the evidence and was replaced |
| `type_defaulted` | no phrase named an analysis |
| `entity_unresolved`, `entity_ambiguous` | not in the table / several registrants |
| `entity_added_by_table`, `entity_not_in_query` | the scan added one / the model listed one the query lacks |
| `ticker_hint_rejected`, `ticker_hint_conflict` | the model's ticker was wrong |
| `temporal_sensitive`, `fiscal_convention_unresolved` | as-of required / a period was not placed |

## 7. Results on the eight challenge queries

All eight are **verbatim** from the source document §B2 (checked against the PDF text on 2026-10-09,
and the difficulty ratings 1,2,2,3,3,4,4,5 match). Deterministic path, real SEC table:

| id | type | complexity | ambiguity | temporal | entities |
|---|---|---|---|---|---|
| c1 Microsoft profile | company_profile | 1 | 0.0 | no | MSFT |
| c2 Apple earnings | earnings | 2 | 0.0 | yes | AAPL |
| c3 Tesla risk | risk | 2 | 0.0 | no | TSLA |
| c4 cloud comparison | comparison | 3 | 0.1 | no | AMZN, MSFT, GOOGL + segments AWS, Azure, Google Cloud |
| c5 Palantir contradiction | contradiction_investigation | 3 | 0.0 | yes | PLTR |
| c6 "the banks" | ambiguous_market | 4 | **1.0** | yes | sector Banks |
| c7 technology themes | memory_synthesis | 4 | 0.0 | no | sector Technology |
| c8 NVIDIA full report | full_report | 5 | 0.0 | no | NVDA |

Challenge 8's "simulate 50% failure rate" is an instruction to the test harness, not part of the
research question; it adds no entity and no cue, and the fault injector (P06) owns it.

## 8. Tests

`tests/fixtures/query_analysis/cases.yaml` holds 39 queries (the 8 challenges + 31 edge cases:
"Analyze Amazon", a private company, a recent IPO, multi-company, "the banks" three ways, an index,
sector-vs-sector, lower-case, cashtags, a prompt-injection attempt, fiscal labels ...). Each runs on
the deterministic path; 15 also run on the model path. Entity tests run against the **real recorded
SEC table** (10,440 tickers, 8,012 registrants), not a hand-built dictionary.

**What the model-path tests are not:** the model replies in `llm_outputs.json` are **scripted by
hand** to match the schema. They were not recorded from a live model, because no LLM key was
configured when P21 was written (TD-110). `tests/component/test_query_analyzer_live.py` runs the same
eight challenge queries against a real model under `ARA_LIVE=1`; until it has run, "classifies
correctly with a real model" is untested, and "classifies correctly when the model answers like
this" is what is tested.

A hand-run mutation check (45 mutations of the rules above: guard conditions, weights, thresholds,
word boundaries, repair/fallback, token charging, scaling) left 0 survivors after 6 gaps found on
the first pass were closed with 6 tests.

## 9. Known limits

* The deterministic scan finds only exact registrant names, configured aliases, `$TICKER` / `(TICKER)`
  and catalogue phrases. "Analyze Palantir" is found by the model path (unique prefix) but not by the
  fallback; a lower-case name is found only when the whole query is lower-case. Private companies
  are *detected* only by the model path (the fallback sees no entity and calls it ambiguous).
* The "primary" ticker of a registrant is the first non-preferred symbol in the table's order, which is
  wrong for a few (AT&T lists its note `TBB` before `T`); all symbols are kept on the registrant, a
  stated ticker the table confirms wins, and the SEC tools resolve by CIK (TD-111).
* English only. Cue lists, weights and factors are reviewed defaults, not measurements (TD-110, TD-114).
* Nothing builds the SEC table from the live SEC client or calls the analyzer in a run yet (P25 wires
  the graph node; TD-113). The fiscal-calendar source is an injected interface; the SEC-backed one
  arrives with P27.

## 10. Using it

```python
config = load_query_analysis_config()
table = TickerTable(sec_client_tickers, config)          # the real SEC table
request = build_request("What's happening with the banks?", config=config, budgets=budgets_config)
result = await QueryAnalyzer(llm=router, table=table, config=config, budget=task_budget).analyze(request)
task_budget, plan = plan_budget(request, result.profile.query_type, config=config, budgets=budgets_config)
```
