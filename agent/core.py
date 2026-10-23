"""The ReAct step executor (P24; PRD §17, §56, §57, Blueprint §2).

For one plan step the executor runs up to ``max_iterations`` (3) **Thought -> Action ->
Observation**
iterations. Each iteration the model proposes a turn; the parser validates it; the executor acts:

* **call_tool** - the circular-reasoning guard first (an identical earlier call is *blocked*: the
  tool is never reached, the earlier observation is returned and logged, two blocked repeats
  request a replan); then **long-term memory is consulted** and, if it can answer, replaces the
  call; otherwise the run budget is checked and the tool runs through the
  :class:`~tools.executor.ToolRunner`; the result is summarised into the context manager and handed
  to the evidence sink;
* **finish** - accepted only if something was observed (the premature-termination guard);
* **abandon** - the step ends, its gap disclosed.

Every iteration leaves a :class:`~agent.exec_models.ThoughtRecord` (the decision record of source
C5.4) and a ``thought`` span; blocked duplicates, memory reads and guard actions get their own
spans. ``memory_checked`` on a thought is set by the executor from what it did, never by the
model's claim. Nothing here invents an observation: a failed tool is reported as failed, an
exhausted budget stops the run and says so, and a step that could not be completed ends ``FAILED``
with an error record, which is what lets the report disclose the gap (PRD §54).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from agent.error_handler import ErrorHandler
from agent.exec_config import ExecutorConfig
from agent.exec_io import CallIO
from agent.exec_models import (
    EvidenceSink,
    ExecEventKind,
    ExecutionReport,
    ObservationStore,
    StepRun,
    ThoughtRecord,
    ToolIntent,
)
from agent.exec_plan import run_plan
from agent.exec_prompt import build_step_prompt, build_system_prompt
from agent.exec_recall import RecallScript, is_recall_step, recall_intents, recalled_hits
from agent.exec_refresh import refresh_call
from agent.exec_state import MemoryNote, StepState, Trace, add_event, fail_step, settle, to_run
from agent.guards import BudgetGuard, CallGuard, DuplicateVerdict, FinishGuard
from agent.parser import ParsedTurn, ReActTurn, parse_turn
from agent.prompts import render_executor_repair
from agent.query_analyzer import StructuredLLM, response_problems
from ara.budget import TaskBudget
from ara.clock import Clock, SystemClock
from ara.errors import AraError, BudgetExhaustedError, ContextError, LLMError, LLMResponseError
from ara.ids import IdFactory
from ara.models.enums import ErrorClass, SpanKind, StepStatus
from ara.models.evidence import ToolCallRecord
from ara.models.planning import PlanStep, ResearchPlan
from ara.tracing import Tracer
from memory.service import LongTermMemory
from tools.executor import ToolRunner, failure_result
from tools.tool_registry import ToolRegistry

__all__ = ["StepExecutor"]


class StepExecutor:
    """Runs plan steps as bounded ReAct loops.

    Args:
        llm: Structured-output client (the ``reason`` route).
        runner: Runs a logical tool call (:class:`~tools.executor.ToolExecutor`, possibly wrapped by
            the fault injector).
        registry: The tool registry: injected into the prompt and used to validate arguments.
        config: Loop bounds and guard thresholds.
        budget: The task budget; read before every call and charged for model tokens.
        memory: Long-term memory, consulted before every external call. None skips the check.
        context: Observation store / context manager (digests and step summaries).
        sink: Evidence hand-off (the P27 normalizer); None keeps observations only.
        tracer: Emits ``step`` / ``thought`` / ``guard`` / ``memory_read`` / ``evidence`` spans.
        clock: Injected time source.
        ids: Injected id factory (call, error and evidence ids).
        errors: Classifies failures and builds the error records AB-2 counts (P32).
        recall: The searches a memory-only step puts for each company (P48); ``None`` sends such a
            step through the model loop like any other.
    """

    def __init__(
        self,
        *,
        llm: StructuredLLM,
        runner: ToolRunner,
        registry: ToolRegistry,
        config: ExecutorConfig,
        budget: TaskBudget | None = None,
        memory: LongTermMemory | None = None,
        context: ObservationStore | None = None,
        sink: EvidenceSink | None = None,
        tracer: Tracer | None = None,
        clock: Clock | None = None,
        ids: IdFactory | None = None,
        errors: ErrorHandler | None = None,
        recall: RecallScript | None = None,
    ) -> None:
        self._llm = llm
        self._recall = recall
        self._runner = runner
        self._registry = registry
        self._cfg = config
        self._budget = budget
        self._context = context
        self._clock = clock or SystemClock()
        self._ids = ids or IdFactory()
        self._errors = errors or ErrorHandler(self._ids, self._clock)
        self._trace = Trace(tracer)
        self._guard = CallGuard(config.guards.duplicate_replan_after)
        self._budget_guard = BudgetGuard(budget, self._clock)
        self._io = CallIO(
            memory=memory,
            context=context,
            sink=sink,
            config=config,
            trace=self._trace,
            ids=self._ids,
            clock=self._clock,
        )

    # ------------------------------------------------------------------ accessors
    @property
    def config(self) -> ExecutorConfig:
        """The loop and guard configuration."""
        return self._cfg

    @property
    def call_guard(self) -> CallGuard:
        """The session's circular-reasoning guard."""
        return self._guard

    @property
    def budget_guard(self) -> BudgetGuard:
        """The run-budget guard."""
        return self._budget_guard

    def mark_degraded(self) -> None:
        """Flag the run as degraded because its budget ended it (the report must disclose it)."""
        if self._budget is not None:
            self._budget.mark_degraded()

    # ------------------------------------------------------------------ plan
    async def run_plan(
        self,
        plan: ResearchPlan,
        *,
        required_sections: Sequence[str],
        composed: Sequence[str] = (),
        status: Mapping[str, StepStatus] | None = None,
    ) -> ExecutionReport:
        """Run the plan's research steps; see :func:`agent.exec_plan.run_plan`."""
        return await run_plan(
            self, plan, required_sections=required_sections, composed=composed, status=status
        )

    async def refresh(self, original: ToolCallRecord, *, step_id: str) -> ToolCallRecord:
        """Repeat an earlier call against the live source (P26 temporal re-check)."""
        return await refresh_call(
            original,
            runner=self._runner,
            budget_guard=self._budget_guard,
            ids=self._ids,
            clock=self._clock,
            step_id=step_id,
        )

    # ------------------------------------------------------------------ step
    async def run_step(self, step: PlanStep, *, scope: tuple[str, ...] = ()) -> StepRun:
        """Execute one step as a bounded ReAct loop and return everything it produced.

        ``scope`` is the tickers the whole plan concerns. A step that is not per company (a peer
        comparison, a calculation) names none of its own; the model is shown the scope so it does
        not answer that no company was provided (live Challenge 1).
        """
        st = StepState(
            step=step,
            finish_guard=FinishGuard(self._cfg.guards.premature_finish_rejections),
            scope=scope,
        )
        if self._recall is not None and is_recall_step(step):
            return await self._run_recall(st, self._recall)
        iteration = 0
        attrs = {"objective": step.objective[:200], "tools": list(step.tool_candidates)}
        with self._trace.span(SpanKind.STEP, step.step_id, attrs) as span:
            while iteration < self._cfg.loop.max_iterations and st.status is None:
                iteration += 1
                parsed = await self._turn(st, iteration)
                if parsed is None:
                    break
                await self._act(st, parsed, iteration)
            if st.status is None:
                self._cap(st, iteration)
            settle(st)
            settled = (
                *self._errors.reconcile(st.errors, st.calls, memory_answered=bool(st.subs)),
                *st.recovered,
            )
            span.attrs.update(
                {"status": str(st.status), "iterations": iteration, "observations": st.successes}
            )
        if self._context is not None and st.status is not None:
            self._context.mark_step(step.step_id, st.status)
        return to_run(st, iteration, settled)

    async def _run_recall(self, st: StepState, script: RecallScript) -> StepRun:
        """Run a memory-only step without the model: one search per company and topic."""
        step = st.step
        attrs = {"objective": step.objective[:200], "tools": list(step.tool_candidates)}
        with self._trace.span(SpanKind.STEP, step.step_id, attrs) as span:
            iteration = 0
            for intent in recall_intents(step, script):
                iteration += 1
                await self._call(st, intent, iteration)
                if st.budget_exhausted:
                    break
            if st.successes:
                self._io.publish_memory_hits(step.step_id, recalled_hits(st.calls, step.step_id))
                held = len(dict.fromkeys(st.evidence))
                await self._finish(
                    st,
                    f"Recalled {held} stored passage(s) for {', '.join(step.subject_tickers)} "
                    "from memory, each with its original source.",
                    iteration,
                )
            else:
                self._abandon(st, "memory returned nothing for the named companies", iteration)
            settle(st)
            settled = (
                *self._errors.reconcile(st.errors, st.calls, memory_answered=bool(st.subs)),
                *st.recovered,
            )
            span.attrs.update(
                {"status": str(st.status), "iterations": iteration, "observations": st.successes}
            )
        if self._context is not None and st.status is not None:
            self._context.mark_step(step.step_id, st.status)
        return to_run(st, iteration, settled)

    # ------------------------------------------------------------------ model turn
    def _system(self, step: PlanStep) -> str:
        left = self._budget.budgets.calls_remaining if self._budget is not None else None
        return build_system_prompt(
            self._registry,
            calls_left=left,
            max_iterations=self._cfg.loop.max_iterations,
            only=step.tool_candidates,
        )

    def _fail(
        self, st: StepState, exc: str, msg: str, cls: ErrorClass, partial: bool = False
    ) -> None:
        fail_step(st, self._errors, exc, msg, cls, partial=partial)

    async def _turn(self, st: StepState, iteration: int) -> ParsedTurn | None:
        """Ask for a turn; repair a malformed or invalid one once; fail the step if still bad."""
        prompt = build_step_prompt(
            st.step,
            today=self._clock.now().date().isoformat(),
            iteration=iteration,
            config=self._cfg,
            observations=st.observations,
            feedback=st.feedback,
            scope=st.scope,
        )
        st.feedback = []
        problems = ""
        for attempt in range(1 + self._cfg.loop.repair_attempts):
            text = (
                prompt if attempt == 0 else f"{prompt}\n{render_executor_repair(problems=problems)}"
            )
            try:
                result = await self._llm.generate_model(
                    "reason", text, ReActTurn, system=self._system(st.step)
                )
            except LLMResponseError as exc:
                problems = f"- {response_problems(exc)}"
                add_event(
                    st,
                    ExecEventKind.MALFORMED_INTENT,
                    f"reply invalid: {problems[:300]}",
                    iteration,
                )
                continue
            except LLMError as exc:
                add_event(st, ExecEventKind.LLM_FAILED, exc.message[:300], iteration)
                self._fail(
                    st,
                    "LLMError",
                    f"the model layer failed: {exc.message[:300]}",
                    ErrorClass.TRANSIENT,
                )
                return None
            tokens = result.usage.billed_tokens
            st.tokens += tokens
            if self._budget is not None:
                self._budget.add_tokens(tokens)
            parsed = parse_turn(result.value, step=st.step, tools=self._registry)
            if parsed.ok:
                if attempt:
                    add_event(
                        st,
                        ExecEventKind.INTENT_REPAIRED,
                        f"valid after {attempt} repair",
                        iteration,
                    )
                return parsed
            problems = "\n".join(f"- {i}" for i in parsed.issues)
            add_event(st, ExecEventKind.MALFORMED_INTENT, problems[:400], iteration)
        self._fail(
            st,
            "MalformedIntent",
            f"no valid turn after a repair: {problems[:400]}",
            ErrorClass.REASONING,
        )
        return None

    # ------------------------------------------------------------------ action
    async def _act(self, st: StepState, parsed: ParsedTurn, iteration: int) -> None:
        name = f"{st.step.step_id}#{iteration}"
        with self._trace.span(
            SpanKind.THOUGHT, name, {"iteration": iteration, "action": parsed.action}
        ) as span:
            if parsed.intent is None:
                if parsed.action == "finish":
                    await self._finish(st, parsed.finding or "", iteration)
                else:
                    self._abandon(st, parsed.reason or "", iteration)
                st.thoughts.append(
                    ThoughtRecord(
                        iteration=iteration,
                        need=(parsed.finding or parsed.reason or "")[:300],
                        action=parsed.action,
                        expected_output="-",
                    )
                )
                return
            intent = parsed.intent
            fingerprint, memory = await self._call(st, intent, iteration)
            st.thoughts.append(
                ThoughtRecord(
                    iteration=iteration,
                    need=intent.need,
                    action="call_tool",
                    chosen_tool=intent.tool,
                    alternatives_rejected=intent.alternatives_rejected,
                    expected_output=intent.expected_output,
                    memory_checked=memory.checked,
                    memory_result=memory.result,
                    fingerprint=fingerprint,
                )
            )
            span.attrs.update(
                {
                    "chosen_tool": intent.tool,
                    "memory_checked": memory.checked,
                    "fingerprint": fingerprint,
                }
            )

    async def _call(
        self, st: StepState, intent: ToolIntent, iteration: int
    ) -> tuple[str, MemoryNote]:
        """Handle a call_tool turn; return its fingerprint and what memory said."""
        verdict = self._guard.check(intent.tool, intent.args)
        if verdict.duplicate:
            self._duplicate(st, intent, verdict, iteration)
            return verdict.fingerprint, MemoryNote()
        memory, answered = await self._io.ask_memory(st, intent, self._guard, iteration)
        if answered:
            return verdict.fingerprint, memory
        why = self._budget_guard.check()
        if why is not None:
            self._budget_stop(st, why, iteration)
            return verdict.fingerprint, memory
        try:
            result = await self._runner.execute(intent.tool, intent.args)
        except BudgetExhaustedError as exc:
            self._budget_stop(st, exc.message[:300], iteration)
            return verdict.fingerprint, memory
        except AraError as exc:
            result = failure_result(intent.tool, exc, latency_ms=0, policy=self._errors.policy)
        self._io.note_external_call(result)
        record = self._io.record(st, intent, verdict.fingerprint, result)
        st.recovered.extend(self._errors.recovered_in_call(intent.tool, result))
        if not result.succeeded:
            st.errors.append((len(st.calls), self._errors.tool_failure(intent.tool, result)))
        text = await self._io.observe(st, record, result)
        self._guard.record(intent.tool, intent.args, record.call_id, text)
        if result.succeeded:
            st.successes += 1
        else:
            detail = f"{intent.tool}: {result.error or result.status.value}"
            add_event(st, ExecEventKind.TOOL_FAILED, detail[:300], iteration)
        st.observations.append(text)
        return verdict.fingerprint, memory

    def _budget_stop(self, st: StepState, why: str, iteration: int) -> None:
        add_event(st, ExecEventKind.BUDGET_EXHAUSTED, why, iteration)
        st.budget_exhausted = True
        self._fail(st, "BudgetExhaustedError", f"stopped: {why}", ErrorClass.QUOTA, partial=True)

    # ------------------------------------------------------------------ guards
    def _duplicate(
        self, st: StepState, intent: ToolIntent, verdict: DuplicateVerdict, iteration: int
    ) -> None:
        first = verdict.first_call_id
        add_event(
            st,
            ExecEventKind.DUPLICATE_CALL,
            f"{intent.tool} repeats {first}; not called",
            iteration,
        )
        self._trace.guard(
            "duplicate_call",
            {
                "tool": intent.tool,
                "fingerprint": verdict.fingerprint,
                "first_call": first,
                "blocked_total": verdict.blocked_total,
            },
        )
        st.observations.append(
            f"DUPLICATE CALL BLOCKED: an identical call to {intent.tool} was already made "
            f"({first}); its result is repeated below. Use different arguments or a different "
            f"tool, or finish.\n{verdict.cached}"
        )
        st.feedback.append("Your last call repeated an earlier one and was not run.")
        if verdict.replan:
            reason = f"{verdict.blocked_total} identical calls were blocked: going in circles"
            add_event(st, ExecEventKind.REPLAN_REQUESTED, reason, iteration)
            self._trace.guard("replan_requested", {"blocked_total": verdict.blocked_total})
            st.replan = reason
            self._fail(st, "CircularReasoningError", reason, ErrorClass.REASONING)

    async def _finish(self, st: StepState, finding: str, iteration: int) -> None:
        allowed, give_up = st.finish_guard.allow(st.successes)
        if not allowed:
            add_event(
                st,
                ExecEventKind.PREMATURE_FINISH_REJECTED,
                "finish before any observation",
                iteration,
            )
            self._trace.guard("premature_finish_rejected", {"step": st.step.step_id})
            st.feedback.append(
                "You finished without any observation. Call a tool, or abandon with a reason."
            )
            if give_up:
                self._fail(
                    st,
                    "PrematureTermination",
                    "the step tried to finish having observed nothing",
                    ErrorClass.REASONING,
                )
            return
        st.summary = finding
        if self._context is not None:
            try:
                ids = tuple(dict.fromkeys(st.evidence))
                await self._context.record_step(st.step.step_id, finding, evidence_ids=ids)
            except ContextError as exc:
                add_event(
                    st,
                    ExecEventKind.SUMMARY_FALLBACK,
                    f"summary not stored: {exc.message[:200]}",
                    iteration,
                )
        st.status = StepStatus.DONE

    def _abandon(self, st: StepState, reason: str, iteration: int) -> None:
        add_event(st, ExecEventKind.STEP_ABANDONED, reason[:400], iteration)
        if st.successes > 0:
            st.summary = f"partial: {reason}"[:2000]
            st.status = StepStatus.DONE
        else:
            self._fail(st, "StepAbandoned", reason, ErrorClass.QUALITY)

    def _cap(self, st: StepState, iteration: int) -> None:
        """The iteration cap was reached without a finish or an abandon."""
        add_event(st, ExecEventKind.ITERATION_CAP, f"{iteration} iterations used", iteration)
        if st.successes > 0:
            st.summary = (
                f"iteration cap reached after {iteration} iterations; {st.successes} observation(s)"
            )
            st.status = StepStatus.DONE
        else:
            self._fail(
                st,
                "IterationCap",
                f"{iteration} iterations passed with nothing observed",
                ErrorClass.QUALITY,
            )
