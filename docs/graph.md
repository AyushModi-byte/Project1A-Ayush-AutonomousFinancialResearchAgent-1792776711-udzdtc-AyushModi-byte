# The research graph and the `ara` command line (P25)

PRD §12–13 · Blueprint §2–3, §12 · ARCH-001 StateGraph · ARCH-002 checkpointing · ARCH-003 node contract ·
FR-004/FR-005 (loop and replanning, skeleton).
Code: `graph/` (`build.py`, `nodes*.py`, `routing.py`, `gap.py`, `progress.py`, `instrument.py`, `state.py`,
`runtime.py`, `checkpoint.py`, `driver.py`, `summary.py`, `episode.py`, `placeholders.py`, `wiring*.py`),
`scripts/{cli,research_run,offline_replay}.py`, `agent/rule_reasoner.py`. Policy: `config/graph.yaml`,
`config/rule_reasoner.yaml`, `config/offline_replay.yaml`.

P25 wires every Blueprint §2 node into one LangGraph `StateGraph`, so a request travels from the command line
to a finished run with a checkpoint, a trace and a summary. **Seven nodes are placeholders** (evidence
normalizer, synthesizer, drafter, verifier, corrector, reporter, evaluator): each returns an explicit
`not_yet_implemented` degradation note and produces nothing else. The run's deliverable at this stage is a
**run summary, not a research report**, and it says so.

## 1. The graph

```mermaid
flowchart TD
    START([START]) --> intake --> query_analyzer --> disambiguator
    disambiguator -- "needs an answer" --> clarify
    disambiguator -- "assume / unambiguous" --> memory_recall
    clarify -. "INTERRUPT: the only pause" .-> memory_recall
    memory_recall --> planner --> plan_validator
    plan_validator -- valid --> step_selector
    plan_validator -- "invalid, repairs left" --> planner
    plan_validator -- "invalid, out of repairs or mid-run" --> synthesizer
    step_selector -- "a step is runnable" --> executor
    step_selector -- "none left" --> gap_checker
    executor --> evidence_normalizer --> gap_checker
    gap_checker -- "more steps" --> step_selector
    gap_checker -- "replan (bounded)" --> planner
    gap_checker -- "done, or budget / bound reached" --> synthesizer
    synthesizer --> drafter --> verifier
    verifier -- "failed, attempts left" --> corrector --> verifier
    verifier -- "passed / not run" --> reporter --> evaluator --> memory_writer --> END([END])
```

| Node | Does (one call into the package that owns it) | Span kind |
|---|---|---|
| `intake` | `build_request`; the empty Blueprint §3 state | `query` |
| `query_analyzer` | `QueryAnalyzer.analyze`; then re-sizes the budget to the query type (`plan_budget`) | `analysis` |
| `disambiguator` | `Disambiguator.decide` | `disambiguation` |
| `clarify` | `interrupt(question)`, then `Disambiguator.apply_answer` | `disambiguation` |
| `memory_recall` | `LongTermMemory.plan_recall`, `EpisodicStore.strategy_hints` (or a disclosed note if memory is off) | `memory_read` |
| `planner` | `Planner.plan` first; `Planner.replan` when the gap checker asked | `plan` |
| `plan_validator` | `Planner.validate` | `plan` |
| `step_selector` | first runnable research step; steps whose dependency failed are recorded as skipped | `node` |
| `executor` | `StepExecutor.run_step`: the bounded Thought→Action→Observation loop (P24) | `node` |
| `gap_checker` | `check_gaps`: coverage checklist, replan or degrade decision (`graph/gap.py`) | `node` |
| `memory_writer` | episode to episodic memory, context write-back, `finalize_session` (nothing was verified, so nothing is upgraded) | `memory_write` |
| the seven placeholders | a `not_yet_implemented` note | `evidence`, `conflict`, `report`, `verification`, `report`, `metric` |

`tool_runner` and `memory_write_incremental`, drawn inside the loop in Blueprint §2, are the executor's own
micro-loop (every call goes through `ToolExecutor`; memory is consulted before it), so there is no separate node
(ADR-083).

## 2. State

`GraphState` (`graph/state.py`) is `ResearchState` (the 38 Blueprint §3 fields, unchanged) plus the control
fields the edges read: `analysis`, `decision`, `plan_context`, `ranked_hints`, `plan_method`, `plan_valid`,
`plan_repairs`, `replans`, `replan_reason`, `degrade_reason`, `corrections`, `step_runs`, `coverage_report`,
`verification_status`, `mode` (ADR-082). A node is `(state) -> delta`; list fields merge through the P04
reducers, which de-duplicate by id, so a replayed superstep is idempotent. Everything in the state is a Pydantic
model or a plain value, so it checkpoints.

## 3. Routing and the bounds on every cycle

Routers are pure functions in `graph/routing.py` (`after_disambiguation`, `after_plan_validation`,
`after_step_selection`, `after_gap_check`, `after_verification`, `budget_guard`). Each cycle has a bound in
`config/graph.yaml`; reaching it routes **forward** to synthesis with the cause disclosed, never into a loop and
never into an exception:

| Cycle | Bound | At the bound |
|---|---|---|
| planner ↔ plan_validator | `max_plan_repairs` (1) | degrade; note says the plan failed validation |
| gap_checker → planner | `max_replans` (2) | `degrade_reason = "replan bound reached (n): …"` |
| verifier ↔ corrector | `max_corrections` (2) | report, with verification status shown |
| any node → synthesizer | `degrade_reason` / `budgets.degraded` | the budget guard (`budget_guard`) |
| the whole run | `recursion_limit` (400) | LangGraph raises, turning a routing bug into an error |

A revised plan that fails validation **mid-run** is never planned again from scratch (that would reset finished
steps): it degrades, and the note says so. A degrade always produces a `DegradationNote` (`stopped_early`),
whether or not a section is left uncovered, so the report cannot omit it.

## 4. Checkpointing and resume

`graph/checkpoint.py` opens an `AsyncSqliteSaver` with `thread_id = session_id`. State is saved after every
superstep. Resume = invoke the same graph with the same thread and no input (`ara resume`). Completed nodes do
not repeat; the node that was running restarts from its beginning, and its tool calls are served from the result
cache, so the cost is model tokens, not quota. The budget carried in the checkpoint is merged into the fresh
process's budget (spend only grows), so a resumed run does not get a new allowance. Deserialisation is
allow-listed to the project's own models and enums (`msgpack_allowlist`), so a tampered file cannot instantiate
arbitrary classes (ADR-084).

## 5. The clarification interrupt

`clarify` calls `interrupt({question, options, session_id})`. It is the **only** pause (no `interrupt_before` /
`interrupt_after`; a test scans the package). `run_to_completion` (`graph/driver.py`) streams node updates,
notices the pause, asks, and resumes with `Command(resume=answer)`. In `--non-interactive` mode the disambiguator
assumes instead of asking, so `clarify` is never reached; if a pause happens with no way to answer it, the driver
raises `InvalidRequestError` rather than hanging.

## 6. Observability

`graph/instrument.py` wraps every node once: a span (`component="graph"`, the node's kind), a `state_delta` log
line (changed keys and sizes, never values), `latency[node]`, per-node `token_usage`, and a budget snapshot. An
interrupt closes its span `ok` with `interrupted=true`; an exception marks it `error` and propagates. The
executor's own `step`/`thought`/`tool_call`/`guard` spans nest inside the `executor` node span. Logs go to
`<output>/run.log` as JSON (secrets redacted by the central filter); the trace to `<output>/traces/<trace_id>.jsonl`.

## 7. The command line

```
ara research "<query>" (--live | --offline-replay) [--urgency standard|urgent|critical]
    [--format full_report|executive_brief|data_table|risk_alert] [--stakeholder …]
    [--non-interactive] [--inject-faults off|baseline|challenge_8|…] [--output-dir DIR]
    [--no-memory] [--quiet]
ara resume <session_id> --output-dir DIR (--live | --offline-replay)
```

**Exactly one of `--live` / `--offline-replay` is required.** Nothing defaults to the network, because a default
would decide for you whether to spend a free-tier quota. Progress goes to stderr (rich), the summary path to
stdout. The output directory holds `run_summary.md`, `final_state.json`, `traces/`, `run.log`,
`checkpoints.sqlite`.

## 8. Offline replay

`--offline-replay` pools every success-path cassette under `tests/fixtures` behind one HTTP interception
(`scripts/offline_replay.py`) and drives the executor with `agent/rule_reasoner.py`, a **rules-only** step driver:
it calls the first candidate tool that has an argument template in `config/rule_reasoner.yaml`, using only values
the plan already holds, and abandons a step it cannot form arguments for, saying why. The summary is bannered as a
replay with no language model. A request with no recording behaves like an unreachable network and is listed in
the summary. Failure-path cassettes (`*badkey*`, …) are excluded by name (`config/offline_replay.yaml`).
Offline replay needs a source checkout (the recordings are in `tests/`); `scripts/` is the only layer that
imports them, as the recorders do (ADR-024, ADR-085).

## 9. What is not here yet

Placeholders and their debt: normalizer P27 (TD-132), synthesizer P28–P30 (TD-133), drafter P37 (TD-134),
verifier and corrector P31 (TD-135), reporter P37 (TD-136), evaluator P38–P41 (TD-137). The gap checker only
honours the executor's replan request and the budget (P26, TD-131). `fact_checker` is not wired in the composition
root (TD-138). A resumed run loses the in-memory duplicate-call cache, and `tool_attempts` / `circuit_state` stay
empty until retry and breaker exist (TD-139). The live path is untested without keys (TD-141).
