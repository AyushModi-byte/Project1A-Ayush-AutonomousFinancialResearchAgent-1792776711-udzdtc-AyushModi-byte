# The research graph and the `ara` command line (P25, routing and gap checker P26)

PRD §12–13 · Blueprint §2–3, §12 · ARCH-001 StateGraph · ARCH-002 checkpointing · ARCH-003 node contract ·
FR-004/FR-005 (loop and replanning), FR-010 (as-of re-check), PRD §57 (premature termination).
Code: `graph/` (`build.py`, `nodes*.py`, `routing.py`, `gap*.py`, `nodes_gap.py`, `progress.py`, `instrument.py`, `state.py`,
`runtime.py`, `checkpoint.py`, `driver.py`, `summary.py`, `episode.py`, `placeholders.py`, `wiring*.py`),
`scripts/{cli,research_run,offline_replay}.py`, `agent/rule_reasoner.py`. Policy: `config/graph.yaml`,
`config/gap.yaml` (P26), `config/rule_reasoner.yaml`, `config/offline_replay.yaml`.

P25 wires every Blueprint §2 node into one LangGraph `StateGraph`, so a request travels from the command line
to a finished run with a checkpoint, a trace and a summary. **No node is a placeholder any more** (the
evaluator was the last, built in P57; the evidence normalizer was built in P27, see [normalization.md](normalization.md), the
synthesizer in P28-P30, see [synthesis.md](synthesis.md), the verifier and corrector in P31, see
[verification.md](verification.md), and the drafter and reporter in P37, see
[report_pipeline.md](report_pipeline.md)): the mechanism (an explicit `not_yet_implemented` degradation note that produces nothing else) is kept in
`graph/placeholders.py` for a stage added before it is built. The run's deliverable is `report.md`, the verified, cited report; `run_summary.md` is the
record of the run behind it.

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
    gap_checker -- "replan (signal, reflection, retry; max 3)" --> planner
    gap_checker -- "time-sensitive query, last step done" --> temporal_recheck --> synthesizer
    gap_checker -- "done, or budget / bound reached (degrade)" --> synthesizer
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
| `gap_checker` | change signals, coverage checklist, low-confidence sections, one self-reflection pass, then `decide_gap_route` (section 3a) | `node` |
| `temporal_recheck` | repeats the volatile calls once with the cache bypassed and stamps what is true as of when (section 3b) | `node` |
| `memory_writer` | episode to episodic memory, context write-back, `finalize_session` (upgrades the evidence behind verified or corrected claims to `verified`, P31) | `memory_write` |
| `evidence_normalizer` | publishes the evidence the step's calls produced (made as each call completed, because the executor's evidence sink is the normalizer) and discloses a step whose calls produced none (P27) | `evidence` |
| `synthesizer` | detects, resolves and triangulates conflicts, derives calculations, aligns sentiment with facts, writes insights and threads (`SynthesisBundle`) | `conflict`, `resolution`, `evidence` (`thread`, `insight`) |
| `verifier` | the eleven-stage fact verification of the draft's claims; `failed` (repairs pending), `passed`, or `not_run` when nothing was drafted (P31) | `verification` (one per claim) |
| `corrector` | folds the pending repairs into `claim_fixes` and counts the round (P31) | `verification` |
| `drafter` | the draft `ReportDoc` and its registered claims, from the evidence, calculations and `SynthesisBundle`; nothing for a gap section (P37) | `report` (`draft`) |
| `reporter` | renders the verified document through `report_generator`, writes `report.md`, publishes `final_report` and `cited_evidence`; a refused or unverified draft becomes the disclosed-gap report (P37) | `report` (`report_render`) |
| `evaluator` | the automated metrics of the run, from the report file, the state and the spans so far, in `state['metrics']` (P57) | `metric` |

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
| gap_checker → planner | `max_replans` (3) | `degrade_reason = "replan bound reached (n): …"` |
| verifier ↔ corrector | `max_corrections` (2) | report, with verification status shown |
| any node → synthesizer | `degrade_reason` / `budgets.degraded` | the budget guard (`budget_guard`) |
| the whole run | `recursion_limit` (400) | LangGraph raises, turning a routing bug into an error |

A revision that leaves **nothing runnable** (no step added, none re-opened, none pending) is a futile replan: asking again would only spend the bound, so the planner node degrades with `the revised plan left nothing runnable: <reason>` and the uncovered sections are disclosed. On the offline replay of Challenge 1 this ends the run after 2 revisions instead of exhausting 3.

A revised plan that fails validation **mid-run** is never planned again from scratch (that would reset finished
steps): it degrades, and the note says so. A degrade always produces a `DegradationNote` (`stopped_early`),
whether or not a section is left uncovered, so the report cannot omit it.

## 3a. The gap checker (P26)

One node, five small modules, one decision. On every visit `gap_checker`:

1. **Reads change signals** (`gap_signals.py`) from the successful results of the scanned tools: a structured
   `restated: true` on a T04 data point or a configured phrase for a *restatement*; a phrase such as "realigned our
   reportable segments" for a *segment change*; "agreed to acquire / merger with / spin-off of <Name>" for a *new
   entity*, kept only if the SEC ticker table resolves `<Name>` exactly (or by alias) to a company the run is not
   already covering. A cue means "something may have changed", never "this is a fact".
2. **Responds with a step** (`gap_steps.py`, `config/gap.yaml` `responses`): confirm the figure against the latest
   filing; re-establish the reportable segments; profile the discovered company (at most `max_new_entities` per run).
   Rules decide whether the step may exist (a producer of the section, registered, circuit closed, not already in the
   plan). A cue that cannot be investigated is disclosed as a `data_limitations` note. A signal is acted on once.
3. **Runs the coverage core** (`gap.py::check_gaps`): the checklist (satisfied / gap_disclosed / pending), the
   executor's replan request, a retryable failed step, the extra reason from steps 2 and 5, the step and budget limits,
   and the `max_replans` bound (3) applied to every reason alike. A bound or budget that stops the work becomes the
   *degrade* reason and every uncovered section becomes `DISCLOSED_GAP` with a `DegradationNote`.
4. **Finds low-confidence sections** (`gap_confidence.py`): a step's `target_sections` link its calls to a section; a
   section is low-confidence when every call behind it carried a `confidence_penalty >= 0.2` or was answered by a
   different tool than asked. At the end of the run those sections are marked `PARTIAL` and disclosed.
5. **Reflects once** (`gap_reflect.py`, source A7.2), only when no step is left and nothing else asked for a replan:
   the model proposes gaps and extra steps, **rules dispose** (section researchable, tool a registered producer with a
   closed circuit and not already used for that section, not a duplicate, within `max_extra_steps`, the remaining
   steps and calls). Every rejection is recorded. Without a model, or if it fails, the same rules run on the recorded
   weaknesses (`method="rules"`). Skipped, with the reason, when fewer than 3 calls or 2 steps remain.

`routing.decide_gap_route` then picks the route; the first rule that applies wins, and the reason is stored in
`state['route']` / `state['route_reason']` for the edge and the trace:

| Order | Condition | Route | Edge target |
|---|---|---|---|
| 1 | a degrade reason (budget, circuit, replan bound, earlier node) | `degrade` | `synthesizer` |
| 2 | a replan reason (executor request, change signal, retryable failure, reflection steps) and the bound allows it | `replan` | `planner` (adds `replan_steps`) |
| 3 | research steps remain | `continue` | `step_selector` |
| 4 | time-sensitive query, nothing left, not yet re-checked | `refresh` | `temporal_recheck` |
| 5 | otherwise | `synthesize` | `synthesizer` |

Why it cannot loop: every replan increments `replans` and the 4th is refused (route `degrade`); a signal is handled
once and its step id exists afterwards; reflection runs once; the re-check runs once; `budget_guard` outranks every
route; and `recursion_limit` still turns any routing bug into an error. Tests drive a looping executor, evidence that
carries every cue on every call, and a reflection model that always asks for the maximum, together, and assert the
run reaches `memory_writer` within the bound.

## 3b. The temporal-sensitivity re-check (P26, FR-010)

For a query the analyzer flagged time-sensitive, when the last research step has run, `temporal_recheck` repeats the
successful calls of `temporal.volatile_tools` (news, web search, live profile) that are at least `min_age_seconds`
old or were served by the cache, at most `max_refreshes`, through `StepExecutor.refresh` (the run budget, the tool
pipeline, `bypass_cache=True`; the duplicate-call guard exists to stop accidental repeats and does not apply to this
deliberate one). Every volatile observation gets a `TemporalStamp`: the as-of date, when it was retrieved, the id of
the re-check call (if any), and `changed` when the payload hash differs. A budget that ends the re-check is
disclosed in `data_limitations`; a degraded run that skips it says so. The calls are ordinary `ToolCallRecord`s with
`step_id="temporal_recheck"`, so they are counted by AB-1 like any other call.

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
stdout. The output directory holds `report.md`, `trace.jsonl`, `state.json`, `run_summary.md`, `traces/`,
`run.log`, `checkpoints.sqlite` and `assets/` (charts); see `docs/report_pipeline.md`.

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

Placeholders and their debt: none (the evaluator was the last, closed in P57, TD-137; the synthesizer was a placeholder until P28-P30, TD-133 closed; the verifier and corrector until P31, TD-135 closed; the drafter and reporter until P37, TD-134 and TD-136 closed). The gap checker only
was extended in P26 (TD-131 closed; its policy is unmeasured, TD-142-TD-145). `fact_checker` is not wired in the composition
root (TD-138). A resumed run loses the in-memory duplicate-call cache, and `tool_attempts` / `circuit_state` stay
empty until retry and breaker exist (TD-139). The live path is untested without keys (TD-141).
