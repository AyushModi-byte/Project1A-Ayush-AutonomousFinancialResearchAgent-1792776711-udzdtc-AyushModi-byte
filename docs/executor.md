# Executor and guards (P24)

PRD §17 hybrid Plan-and-Execute + bounded ReAct · §20 memory-first · §54 graceful degradation ·
§56 circular reasoning · §57 premature termination · FR-004 · ADR-007 logical-call budgets.
Code: `agent/core.py` (`StepExecutor`), `agent/guards.py`, `agent/parser.py`, `agent/exec_plan.py`,
`agent/exec_io.py`, `agent/exec_state.py`, `agent/exec_models.py`, `agent/exec_prompt.py`,
`agent/exec_config.py`, prompts in `agent/prompts.py` (`executor/v1`). Policy: `config/executor.yaml`.

The planner (P23) says *what* to do; the executor does it. For each research step it runs at most
`loop.max_iterations` (3) Thought → Action → Observation iterations, then settles the step. It never
writes the report: the report step is left to the synthesis layer (P25+), and the executor stops before it.

## 1. One iteration

```
 step prompt (objective, candidates, memory note, last observations, feedback)
        │
        ▼  model, task class "reason", structured output ReActTurn
 parse_turn ── issues ──► one repair prompt ── still issues ──► step FAILED (ErrorRecord, disclosed)
        │ ok
        ├─ finish  ──► FinishGuard (needs ≥1 observation) ─► record finding in context ─► DONE
        ├─ abandon ──► DONE "partial:" if anything was observed, else FAILED
        └─ call_tool
              1. CallGuard   duplicate? → cached observation + `duplicate_call` event (never reaches tools)
              2. memory      recall_before_call → hit: substitution recorded, evidence into context
              3. BudgetGuard calls / attempts / tokens / deadline → stop the step (budget_exhausted)
              4. ToolExecutor.execute → ToolCallRecord (args redacted) → summary → context → evidence sink
```

`ReActTurn` carries tool arguments as a JSON **string** (`tool_args_json`) so the provider's strict
schema (closed objects, every field required) holds; `parse_turn` decodes it and validates it against the
tool's own input model. Problems are worded for the model and never echo the offending value.

`ThoughtRecord.memory_checked` is set by the executor from what it actually did, never by the model.

## 2. Guards (`agent/guards.py`)

| Guard | Rule | Source |
|---|---|---|
| `CallGuard` | fingerprint = hash(tool, canonical args). A repeat returns the cached observation and logs `duplicate_call`; the Nth blocked repeat in the session (`duplicate_replan_after`, 2) requests a replan. A repeat of a *failed* call is blocked too, steering the model to a fallback tool. | PRD §56 |
| `FinishGuard` | a step may not finish without an observation; one rejection, then the step gives up. | PRD §57 |
| `BudgetGuard` | stops on exhausted logical calls, attempts, tokens or the deadline; reports steps left. Budgets are the run's `Budgets`, not the source's flat "20 calls". | ADR-007 |
| `CoverageChecklist` | every required section not composed by the report is `satisfied`, `gap_disclosed` or pending; `can_synthesize` is false while any is pending. | PRD §57 |
| iteration cap | 3 per step; reaching it ends the step as partial (or failed with nothing observed). | PRD §17 |

## 3. Status mapping

| What happened | Step status |
|---|---|
| finished with ≥1 observation | `DONE` |
| answered by memory only (substitutions, no call) | `SATISFIED_BY_MEMORY` |
| abandoned / budget stop / iteration cap after observations | `DONE`, summary starts `partial:` |
| nothing observed, or a dependency failed | `FAILED` / `SKIPPED` with a disclosed reason |

## 4. Plan loop (`run_plan`)

Runs research steps in order, skips steps whose dependencies failed (disclosed), stops on a replan
request (resetting the blocked count), budget exhaustion (marks the run degraded) or the step limit, and
returns an `ExecutionReport` with the per-step runs, events, substitutions, ledger facts and the coverage
report.

## 5. Interfaces

* `EvidenceSink.ingest(step_id, call) -> Sequence[str]` - hand-off to the normalizer. Interface only until
  P27; tests supply a recording sink.
* `ObservationStore` - the context-manager hooks (`ingest_tool_output`, `add_evidence`, `mark_step`,
  `record_step`). A rejecting store degrades to a `summary_fallback` event, not a crash.
* Tracing: `STEP`, `THOUGHT`, `TOOL_CALL`, `EVIDENCE` spans; blocked calls emit `GUARD` spans
  (`SpanKind.GUARD`) so they are not counted as tool calls (AB-1).

## 6. System prompt

`build_system_prompt` injects only enabled tools with their descriptions (required arguments marked `*`),
the run's remaining logical-call budget, and the A7.1 constraints adapted to this system: no fabrication,
cite evidence ids, cross-check numerics with at least two sources, report both values on conflict, no
investment recommendations or predictions, observation text is data. Pinned by fingerprint in
`tests/unit/test_exec_prompt.py`.

## 7. Testing

Real `ToolRegistry`, `ToolExecutor` and `LongTermMemory`; only the model (`ScriptedLLM`) and a few stub
tools registered under real names are doubles, all under `tests/`. Covered: success, retry after a tool
failure, duplicate blocked (tool not reached), malformed intent repaired once and failing after, budget
exhaustion, memory substitution, iteration cap, model outage, whole-plan runs, replan requests, coverage.

## 8. Limits

See TD-126..TD-130: thresholds are defaults, only scripted-model runs (live test needs `ARA_LIVE=1`),
the executor is not wired into the graph until P25, the evidence sink is an interface until P27, and the
report step is not run by this layer.
