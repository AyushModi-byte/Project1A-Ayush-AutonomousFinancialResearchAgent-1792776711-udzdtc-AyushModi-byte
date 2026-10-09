# Planner (P23)

PRD §16 planning architecture · §20 tool selection · FR-001 autonomous planning · AB-3 planning quality.
Code: `agent/planner.py` (orchestration, replan), `agent/plan_validator.py` (validation, lint, pruning),
`agent/plan_default.py` (template-based fallback plan), `agent/plan_adjust.py`, `agent/plan_memory.py`,
`agent/plan_quality.py`, `agent/plan_context.py`, `agent/plan_models.py`, `agent/plan_config.py`.
Policy: `config/planning.yaml`.

The planner turns a classified, disambiguated request into a `ResearchPlan`: ordered steps with an
objective, tool candidates (a primary then fallbacks), expected output, dependencies, success criteria,
priority and estimated calls, plus the report sections each step serves. It plans; it does not run
anything and makes no tool call. The executor (P24) runs the plan.

## 1. Inputs (PRD §16) - the `PlanContext`

| Input | Where it comes from |
|---|---|
| query profile, request | P21 analysis (`QueryProfile`, `Request`) |
| assumptions, edge-case policy effects, the assumed reading | P22 `DecisionRecord` (the six banks of an assumed "banks" reading become the companies to plan for) |
| memory hits | semantic recall at planning time (`LongTermMemory.plan_recall`) |
| episodic strategy hints, budget multiplier | `EpisodicStore.strategy_hints` |
| tool availability and circuit states | `ToolRegistry.available` / `fallbacks_for` plus breaker states (`catalog_from_registry`) |
| call and step budget | `Budgets.calls_remaining`, `Budgets.max_steps` |
| template required sections | the report template chosen by query type and format (`config/planning.yaml`) |

`build_context(...)` assembles it, so the planner itself is a function of one object and is tested with
literals. The model sees the same context as compact JSON between `<context>` tags and is told it is data.

## 2. Flow

```
 PlanContext ─► model (task class "reason") ─► PlanDraft ─► build_plan (faults become issues)
                  ▲                                              │
                  │ ≤ 2 repair passes, errors fed back           ▼
                  └──────────────── errors ◄── adjust ─► prune to budget ─► validate
                                                                              │ ok
   still invalid / model down / no model ─► DEFAULT PLAN (same adjustments) ─► │
                                                                              ▼
                                                      PlanResult{plan, report, method, flags, pruned, quality}
```

* **Deterministic adjustments** run on *every* plan, model-written or default, so the two cannot
  disagree about policy: (1) edge-case exclusions (a private company loses `sec_filing_search` and
  `company_profile`; a step left with no tool is dropped and its section **declared a gap**), (2) episodic
  ordering (`prefer_early` / `avoid_first` via `order_candidates`), (3) tools that are disabled or whose
  circuit is open move behind those that work, (4) **memory marking** (§4), (5) a **recheck** step before
  the report when the subject is fast-moving (FR-010).
* **Budget fit** is pruning, not rejection (§5).
* **Repair**: a malformed reply or a validation error goes back with the problems listed (`[unknown_tool]
  step s2: ...`); at most two repair passes; then the default plan, flagged `default_plan`, and the
  plan's rationale says it is generic. A model outage skips repairs. A spent token allowance skips the
  model. Model tokens are charged to the `TaskBudget`.

## 3. Validation (`validate_plan`)

Errors make a plan unusable and are repaired; warnings are reported and fed to the AB-3 judge.

| Check | Code | Severity |
|---|---|---|
| no steps, duplicate id, unknown / self / non-earlier dependency (a cycle shows as a dependency that is not earlier), invalid step | `no_steps` `duplicate_id` `unknown_dependency` `self_dependency` `dependency_order` `schema` | error |
| a tool that is not in the registry | `unknown_tool` | error |
| every candidate is disabled / locked | `no_usable_tool` | error |
| one candidate is disabled, or every circuit is open | `unavailable_tool` | warning |
| expected calls over the remaining logical-call budget (ADR-007), or over the step limit | `budget_calls` `budget_steps` | error |
| no report step, or the report step is not last | `no_report_step` `report_not_last` | error |
| a required template section with neither a producing step nor a declared gap | `section_uncovered` | error |
| a step targets a section none of its tools can produce | `section_unproducible` | warning |
| a memory claim for a tool memory cannot replace, or with no qualifying recalled record, or citing none | `memory_not_substitutable` `memory_unsupported` | error |
| exact duplicate step (same primary tool, subject and objective) / near duplicate (>= 80 % similar) | `duplicate_step` / `near_duplicate` | error / warning |

**PRD §20 anti-patterns as lint warnings** (also stated, in order, in the planner prompt): web search
first for numbers a structured tool supplies and no `tool_rationale` (`web_for_structured`); numeric
claims with no independent verification step (`no_verification`); more than half of the research steps
web-first (`web_overreliance`); a single metric where full statements are needed (`wrong_granularity`);
a qualifying memory record the step ignores (`ignored_memory`); fewer than two usable tools on a step
(`few_candidates`). Heuristic 5 (cost-aware order) is encoded in the recipe ordering and the
open-circuit demotion, not as a lint rule (TD-125).

**Coverage.** Sections written by the report step itself (executive summary, scope & assumptions,
methodology, outlook, limitations, sources, confidence) count as covered when a report step exists.
Every other required section needs a step that lists it in `target_sections` *with a tool that can
produce it* (`section_producers` in the YAML), or a declared gap.

## 4. Memory-aware steps

A step is marked `satisfiable_from_memory`, with a rationale citing the record ids, only when recalled
records qualify by the **same rule the runtime uses** (`config/recall.yaml`): the primary tool is one
memory may replace (`sec_filing_search` for a 10-K section, `earnings_transcript`, `company_profile`),
at least `min_hits` records per company (a transcript needs three passages: one is not "the call"),
verified, not stale, and held confidence above the floor. A model's claim with no such record is
**dropped and flagged**, and the validator rejects one that reaches it. The planner marks the *promise
to try memory first*; the executor still re-checks freshness at call time.

*Held confidence.* Substitution is judged on the age of the **reading** (when the record was written),
planning recall decays by the age of the **document** (PRD §24). Using the document-aged figure would
have refused a year-old 10-K fetched yesterday, so planning recall now also sets
`MemoryHit.held_confidence` with the runtime's formula (ADR-078).

## 5. Budget fit and pruning

`fit_budget` runs on every plan. A step memory can answer counts as zero calls; a step already done (a
replan) is spent. While the plan is over the call or step limit it removes the **least important** step
(priority 5 before 1, later before earlier); a step that is the **only producer of a required section** is
removed last; a removed step takes its dependents with it (the report step just loses the edge); the
report step is never removed. Every required section left without a producer is added to `gaps` ("its
steps were removed to fit the call budget"), and a `budget_pruned` flag lists what went. A smaller plan is
disclosed, never silently incomplete. The "raise budget" episodic hint lifts the plan's allowance only if
the caller also raised the governor's cap (TD-124).

## 6. Replan (`Planner.replan(state, ctx, reason=, trigger=)`)

Revises the plan in a `ResearchState` mid-run and returns a `ReplanResult` with a `PlanRevision`
(version, reason, trigger, steps added / removed / changed) and a `PlanDelta`.

* Steps that are **done, satisfied by memory, skipped or in progress are preserved exactly and in order**;
  a post-condition raises `PlanningError` if a revision ever altered one (a planner bug, not a bad plan).
* A pending or failed step loses the tools that already **failed** for it (read from `tool_calls`); if none
  is left it is removed and its section declared a gap. `drop=` removes steps on request; `add_steps=` are
  inserted before the report step, which then depends on them.
* Policy, hints, open circuits, memory and the **remaining** call budget are re-applied to the steps that
  have not started.

Replan is deterministic. Deciding *which* steps to add for a coverage gap is the gap checker's job (P26);
the planner takes its steps (TD-123).

## 7. The default plan

`config/planning.yaml` holds a recipe per query type (company profile, earnings, risk, comparison,
contradiction, ambiguous market, memory synthesis, full report): ordered steps with tools, priorities and
calls, expanded once per company in scope (up to 8) and trimmed to the sections the template renders. When
a short template (data table, risk alert, brief) requires a section no recipe step produces, a generic
**filler** step is added for it, or a gap is declared if there is none. The plan ends in the report step.
It is a real, runnable plan - but generic, and always flagged.

## 8. AB-3 data (`assess_plan`)

PRD §62 defines AB-3 as "whether the initial plan covers all necessary research steps and whether
revisions are reasonable", assessed qualitatively. The planner scores nothing; it gathers what a judge
needs: required / covered / declared-gap sections and coverage, steps with a fallback, memory-satisfiable
steps, verification steps, estimated calls against the budget, lint warnings by rule, validation errors,
how the plan was produced (`llm`, `llm_repaired`, `default`), repair passes, and the number and reasons of
revisions. P40's judge consumes it.

## 9. Results on the eight challenge queries (rule path, default plans)

Source B2 lists the expected tools; every plan references them (as a primary or a fallback).

| Challenge | Template | Steps | Est. calls / cap | Coverage | Notes |
|---|---|---|---|---|---|
| C1 Microsoft profile | company_profile | 5 | 8 / 20 | 100 % | company_profile, financial_data_api, web_search |
| C2 Apple earnings | earnings_analysis | 8 | 11 / 20 | 100 % | surprise computed after results and consensus; web consensus carries a `tool_rationale` |
| C3 Tesla risk | risk_assessment | 8 | 12 / 30 | 100 % | filings, statements, news, transcript |
| C4 AWS / Azure / GCP | comparison | 17 | 25 / 45 | 100 % | per-company steps; matrix after the financials; market share flagged third-party only |
| C5 Palantir contradiction | investigation | 10 | 17 / 35 | 100 % | all ten research tools; `fact_checker` leads cross-source findings |
| C6 "the banks" | disambiguated_analysis | 23 | 32 / 40 | 100 % | the six assumed banks; recheck step before the report |
| C7 technology themes | sector_thematic | 6 | 10 / 40 | 100 % | memory recall first, web only to supplement |
| C8 NVIDIA full report | full_report | 10 | 18 / 30 | 100 % | every research tool |

## 10. Tests

Seeded-defect fixtures for every validator code (each defect is put into an otherwise valid plan and
the exact code is asserted); the eight challenge plans against the source's expected tools and
sections; every query type x every format; model path, repair, fallback, outage and token handling;
policy exclusion, hint ordering, circuit demotion, recheck; memory marking over the **real**
long-term-memory recall path (including a transcript that has too few passages); budget pruning at nine
budgets; replan preservation and revision records. **The model replies are scripted by hand**; they were
not recorded from a live model (no key; TD-120). `tests/component/test_planner_live.py` runs the eight
challenge queries against a real model under `ARA_LIVE=1`.

A hand-run mutation check (36 mutations of the validator, pruning, memory marking, adjustments, repair
loop, replan, default plan, quality and context) found 12 problems on the first pass: 10 survivors
(missing boundary and rule tests) and 2 patterns the formatter had moved. All were closed by 9 new tests and
retargeted patterns; one mutation (`>=` vs `>` on dependency order) is equivalent, since equality can only
occur for a self-dependency, which is caught first.

## 11. Known limits

* Model plans are only as good as the prompt; quality is unmeasured until the live test and the AB-3
  judge (P40) have run (TD-120).
* Recipes, priorities, estimated calls and the lint thresholds are reviewed defaults (TD-122); estimated
  calls are estimates, and a memory-answerable step is counted as free, so a failed substitution can
  under-estimate (TD-124).
* Nothing calls the planner in a run yet: the executor (P24) and graph (P25) do (TD-121).
* Replan does not discover new steps itself (TD-123).
