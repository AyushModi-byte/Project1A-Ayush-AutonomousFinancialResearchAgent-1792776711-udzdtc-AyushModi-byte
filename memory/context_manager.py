"""Short-term memory: the context manager (PRD §23; Blueprint §7; MEM-001).

Working memory for one research session. It holds the query, the assumptions, the plan and its
progress, the findings the agent has *pinned*, a summary of completed steps, and the evidence
digest - and builds from them the context for the next model call, inside a token budget.

The guarantees, each tested:

* **Pinned findings are never dropped or summarised.** If they cannot fit,
  :class:`ContextBudgetError` is raised; nothing is silently truncated.
* **Summarising never loses a sourced figure.** When the history passes ``summarize_at`` of the
  budget (60% by default) older steps are folded into a rolling summary that is *verified* to keep
  every figure with its evidence ids (:mod:`memory.context_summary`); if even the minimal summary
  cannot fit, the oldest facts leave the prompt and are **recorded** as omitted - still in the
  snapshot and the evidence store, and disclosed in the prompt.
* **Large tool outputs go to the evidence store**; the prompt carries a digest and the ids.
* **The prompt never exceeds the input budget** (budget less the generation reserve), and building
  it is deterministic.

Sessions are created, snapshotted, restored and discarded; write-back hooks (semantic memory in
P19, episodic in P20) receive the snapshot before the session is discarded.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ara.clock import Clock, SystemClock
from ara.errors import ContextBudgetError, ContextError
from ara.ids import IdFactory, content_hash
from ara.models.enums import StepStatus
from ara.models.evidence import Evidence
from ara.models.planning import Assumption, ResearchPlan
from ara.models.primitives import Provenance
from memory.context_compact import evict_oldest, merge_steps
from memory.context_digest import DigestItem, evidence_line, group_line
from memory.context_lifecycle import WriteBackHook, chunk_output, output_text, run_write_back
from memory.context_models import (
    ContextPrompt,
    ContextSnapshot,
    OutputDigest,
    PinnedFact,
    RollingSummary,
    StepSummary,
    WriteBackReport,
)
from memory.context_policy import ContextPolicy, load_context_policy
from memory.context_render import (
    HEADERS,
    digest_items,
    fixed_sections,
    progress_section,
    referenced_ids,
    select_digest,
    tokens_of,
)
from memory.context_summary import (
    ExtractiveSummarizer,
    Summarizer,
    facts_from,
    with_inline_ids,
)
from memory.context_tokens import HeuristicCounter, TokenCounter

__all__ = ["ContextManager", "WriteBackHook"]


class ContextManager:
    """Working memory and prompt builder for one session.

    Args:
        query: The user's request, kept verbatim.
        assumptions: Disclosed assumptions (rendered compactly).
        plan: The research plan, if one exists yet.
        policy: Thresholds and split; defaults to ``config/context.yaml``.
        budget: The token budget of one model call; defaults to the policy's.
        counter: Token estimator; defaults to the disclosed characters-per-token heuristic.
        summarizer: A model-backed summariser (optional). Without one, or when its output loses
            a figure, the extractive summariser is used.
        clock: Injected time source.
        ids: Injected id factory (evidence ids for ingested tool output).
        session_id: Identity; generated if omitted.
    """

    def __init__(
        self,
        query: str,
        *,
        assumptions: Sequence[Assumption] = (),
        plan: ResearchPlan | None = None,
        policy: ContextPolicy | None = None,
        budget: int | None = None,
        counter: TokenCounter | None = None,
        summarizer: Summarizer | None = None,
        clock: Clock | None = None,
        ids: IdFactory | None = None,
        session_id: str | None = None,
    ) -> None:
        self.policy = policy or load_context_policy()
        self.budget = budget or self.policy.context_tokens
        self._input_budget = self.policy.input_tokens(self.budget)
        self._counter = counter or HeuristicCounter(self.policy.tokens.chars_per_token)
        self._summarizer = summarizer
        self._fallback = ExtractiveSummarizer(self._counter)
        self._clock = clock or SystemClock()
        self._ids = ids or IdFactory()
        self.session_id = session_id or self._ids.session_id()
        self._query = query
        self._assumptions = tuple(assumptions)
        self._plan = plan
        self._status: dict[str, StepStatus] = {}
        self._pins: list[PinnedFact] = []
        self._steps: list[StepSummary] = []
        self._rolling: RollingSummary | None = None
        self._evidence: dict[str, Evidence] = {}
        self._arrival: dict[str, int] = {}
        self._lines: dict[str, str] = {}
        self._groups: dict[str, tuple[str, ...]] = {}
        self._group_lines: dict[str, str] = {}
        self._omitted: list[str] = []
        self._summaries_made = 0
        self._hooks: list[tuple[str, WriteBackHook]] = []
        self._closed = False
        self._check_fixed_fits()

    # ------------------------------------------------------------------ lifecycle
    @property
    def closed(self) -> bool:
        """Return True once the session has been discarded."""
        return self._closed

    def _open(self) -> None:
        if self._closed:
            raise ContextError(f"session {self.session_id} was discarded; start a new one")

    def snapshot(self) -> ContextSnapshot:
        """Return the whole state as an immutable snapshot (usable after a discard is not)."""
        self._open()
        return ContextSnapshot(
            session_id=self.session_id,
            taken_at=self._clock.now(),
            query=self._query,
            assumptions=self._assumptions,
            plan=self._plan,
            step_status=dict(self._status),
            pinned=tuple(self._pins),
            step_summaries=tuple(self._steps),
            rolling=self._rolling,
            evidence=tuple(self._evidence.values()),
            groups=dict(self._groups),
            group_lines=dict(self._group_lines),
            omitted_fact_keys=tuple(self._omitted),
            summaries_made=self._summaries_made,
        )

    @classmethod
    def restore(cls, snapshot: ContextSnapshot, **kwargs: Any) -> ContextManager:
        """Rebuild a manager from a snapshot; ``kwargs`` are the constructor's injected parts."""
        mgr = cls(
            snapshot.query,
            assumptions=snapshot.assumptions,
            plan=snapshot.plan,
            session_id=snapshot.session_id,
            **kwargs,
        )
        mgr._status = dict(snapshot.step_status)
        mgr._pins = list(snapshot.pinned)
        mgr._steps = list(snapshot.step_summaries)
        mgr._rolling = snapshot.rolling
        for ev in snapshot.evidence:
            mgr._store(ev)
        mgr._groups = dict(snapshot.groups)
        mgr._group_lines = dict(snapshot.group_lines)
        mgr._omitted = list(snapshot.omitted_fact_keys)
        mgr._summaries_made = snapshot.summaries_made
        mgr._check_fixed_fits()
        return mgr

    def add_write_back(self, name: str, hook: WriteBackHook) -> None:
        """Register a hook that receives the snapshot before the session is discarded."""
        self._open()
        self._hooks.append((name, hook))

    async def close(self, *, write_back: bool = True) -> WriteBackReport:
        """End the session: run the write-back hooks, then discard (PRD §23).

        If a hook fails the session is **kept** (so the write can be retried) and the report says
        which hook failed; call :meth:`discard` to drop it anyway.
        """
        self._open()
        results = (
            await run_write_back(self.snapshot(), self._hooks) if write_back and self._hooks else []
        )
        failed = any(not r.ok for r in results)
        if not failed:
            self.discard()
        return WriteBackReport(hooks=tuple(results), discarded=not failed)

    def discard(self) -> None:
        """Drop everything held. The manager cannot be used afterwards."""
        self._pins.clear()
        self._steps.clear()
        self._evidence.clear()
        self._lines.clear()
        self._groups.clear()
        self._rolling = None
        self._closed = True

    # ------------------------------------------------------------------ content
    def set_plan(self, plan: ResearchPlan) -> None:
        """Replace the plan (a revision); step statuses of surviving steps are kept."""
        self._open()
        self._plan = plan
        known = {s.step_id for s in plan.steps}
        self._status = {k: v for k, v in self._status.items() if k in known}
        self._check_fixed_fits()

    def mark_step(self, step_id: str, status: StepStatus) -> None:
        """Record a plan step's status."""
        self._open()
        self._status[step_id] = status

    def pin(
        self, text: str, *, evidence_ids: Sequence[str] = (), calc_ids: Sequence[str] = ()
    ) -> PinnedFact:
        """Pin a finding: it stays in every prompt, verbatim, until unpinned.

        Raises:
            ara.errors.ContextError: A figure in ``text`` has no evidence or calculation id.
            ara.errors.ContextBudgetError: The pinned findings would no longer fit the budget.
        """
        self._open()
        pin_id = f"P{len(self._pins) + 1}"
        ids = (*evidence_ids, *calc_ids)
        text = with_inline_ids(text, ids)
        pin = PinnedFact(
            pin_id=pin_id,
            text=text,
            evidence_ids=tuple(evidence_ids),
            calc_ids=tuple(calc_ids),
            facts=facts_from(text, pin_id, ids),
        )
        self._pins.append(pin)
        try:
            self._check_fixed_fits()
        except ContextBudgetError:
            self._pins.pop()
            raise
        return pin

    def unpin(self, pin_id: str) -> None:
        """Release a pinned finding so it may be summarised like any other."""
        self._open()
        self._pins = [p for p in self._pins if p.pin_id != pin_id]

    def add_evidence(self, evidence: Evidence) -> None:
        """Hold a normalised evidence record (idempotent for an identical record)."""
        self._open()
        self._store(evidence)

    def _store(self, evidence: Evidence) -> None:
        existing = self._evidence.get(evidence.evidence_id)
        if existing is not None:
            if existing != evidence:
                raise ContextError(
                    f"evidence id {evidence.evidence_id} already holds other content"
                )
            return
        self._evidence[evidence.evidence_id] = evidence
        self._arrival[evidence.evidence_id] = len(self._arrival) + 1
        self._lines[evidence.evidence_id] = evidence_line(evidence, self.policy.digest)

    def ingest_tool_output(
        self, tool: str, payload: Any, provenance: Provenance, *, group: str | None = None
    ) -> OutputDigest:
        """Store a tool's output in the evidence store as chunks and return its digest.

        The output is serialised deterministically and split with the configured chunk size; each
        chunk becomes a textual evidence record (new ids) and the prompt later carries one digest
        line for the whole document. Ingesting identical output twice returns the first digest.
        """
        self._open()
        text = output_text(payload)
        name = group or f"{tool}#{content_hash(text)[:10]}"
        if name not in self._groups:
            records = chunk_output(text, provenance, self.policy.ingest, self._ids.next_evidence_id)
            for record in records:
                self._store(record)
            ids = tuple(r.evidence_id for r in records)
            self._groups[name] = ids
            self._group_lines[name] = group_line(
                ids, records[0].text or "", provenance.tier, tool, self.policy.digest
            )
        return self._digest_of(name, self._groups[name], text)

    def _digest_of(self, name: str, ids: tuple[str, ...], text: str) -> OutputDigest:
        line = self._group_lines[name]
        return OutputDigest(
            group=name,
            evidence_ids=ids,
            digest=line,
            chunks=len(ids),
            tokens_original=self._counter.count(text),
            tokens_digest=self._counter.count(line),
        )

    def evidence(self, evidence_id: str) -> Evidence:
        """Return a stored record in full (the digest only names it).

        Raises:
            ara.errors.ContextError: No such record in this session.
        """
        self._open()
        try:
            return self._evidence[evidence_id]
        except KeyError:
            raise ContextError(
                f"no evidence {evidence_id!r} in session {self.session_id}"
            ) from None

    async def record_step(
        self,
        step_id: str,
        text: str,
        *,
        evidence_ids: Sequence[str] = (),
        calc_ids: Sequence[str] = (),
    ) -> StepSummary:
        """Record what a completed step established, then keep the history inside the budget.

        Raises:
            ara.errors.ContextError: A figure in ``text`` has no evidence or calculation id.
        """
        self._open()
        ids = (*evidence_ids, *calc_ids)
        text = with_inline_ids(text, ids)
        summary = StepSummary(
            step_id=step_id,
            text=text,
            evidence_ids=tuple(evidence_ids),
            calc_ids=tuple(calc_ids),
            facts=facts_from(text, step_id, ids),
            seq=len(self._steps) + self._summaries_made + 1,
        )
        self._steps.append(summary)
        self._status[step_id] = StepStatus.DONE
        await self.maintain()
        return summary

    # ------------------------------------------------------------------ rendering
    def _fixed_sections(self) -> list[tuple[str, str]]:
        return fixed_sections(self._query, self._assumptions, self._plan, self._status, self._pins)

    def _progress_section(self) -> tuple[str, str] | None:
        return progress_section(self._rolling, self._steps)

    def _fixed_tokens(self) -> int:
        fixed = tokens_of(self._fixed_sections(), self._counter)
        return fixed + self.policy.tool_schema_tokens

    def history_tokens(self) -> int:
        """Return the tokens of everything but the digest: what summarisation can reduce."""
        progress = self._progress_section()
        return self._fixed_tokens() + (tokens_of([progress], self._counter) if progress else 0)

    def _check_fixed_fits(self) -> None:
        needed = self._fixed_tokens()
        if needed > self._input_budget:
            raise ContextBudgetError(
                f"the query, assumptions, plan and pinned findings need about {needed} tokens but "
                f"the input budget is {self._input_budget}; unpin something or raise the budget",
                context={"needed": needed, "input_budget": self._input_budget},
            )

    def _select_digest(self, budget: int) -> tuple[list[DigestItem], list[DigestItem]]:
        referenced = referenced_ids(self._pins, self._steps, self.policy.keep_recent_steps)
        items = digest_items(
            self._evidence, self._arrival, self._lines, self._groups, self._group_lines, referenced
        )
        return select_digest(items, budget, self.policy, self._counter)

    def build_prompt(self) -> ContextPrompt:
        """Build the context for the next model call, inside the input budget.

        Raises:
            ara.errors.ContextBudgetError: The history does not fit (call :meth:`maintain`, or the
                pinned findings are too large).
        """
        self._open()
        self._check_fixed_fits()
        history = self.history_tokens()
        if history > self._input_budget:
            raise ContextBudgetError(
                f"the history needs {history} tokens, over the input budget {self._input_budget}; "
                "call maintain() to summarise",
                context={"history": history, "input_budget": self._input_budget},
            )
        room = self._input_budget - history - tokens_of([("digest", "")], self._counter)
        chosen, omitted = self._select_digest(max(0, room))
        sections = self._fixed_sections()
        progress = self._progress_section()
        if progress:
            sections.append(progress)
        while True:
            lines = [item.line for item in chosen]
            body = [*sections, ("digest", "\n".join(lines))] if lines else list(sections)
            text = "\n\n".join(f"{HEADERS[n]}\n{b}" for n, b in body)
            tokens = self._counter.count(text) + self.policy.tool_schema_tokens
            if tokens <= self._input_budget or not chosen:
                break
            omitted.append(chosen.pop())  # the worst-ranked line leaves; rounding made it not fit
        return ContextPrompt(
            text=text,
            tokens=tokens,
            budget=self.budget,
            input_budget=self._input_budget,
            sections={n: self._counter.count(f"{HEADERS[n]}\n{b}") for n, b in body}
            | {"tool_schemas": self.policy.tool_schema_tokens},
            counter=self._counter.name,
            summarized=self._rolling is not None,
            digest_ids=tuple(i for item in chosen for i in item.ids),
            omitted_evidence_ids=tuple(sorted({i for item in omitted for i in item.ids})),
            omitted_facts=tuple(self._omitted),
            warnings=self._warnings(),
        )

    def _warnings(self) -> tuple[str, ...]:
        out: list[str] = []
        if self._omitted:
            out.append(
                f"{len(self._omitted)} earlier figure(s) no longer fit the prompt and were left "
                "out; they remain in the evidence store and the session snapshot"
            )
        if self._fixed_tokens() > self.policy.split.prompt_and_tools * self.budget:
            out.append("the fixed block exceeds its nominal 20% share; the digest is smaller")
        return tuple(out)

    # ------------------------------------------------------------------ progressive summarisation
    async def maintain(self) -> bool:
        """Summarise older steps if the history passed ``summarize_at`` of the budget.

        Returns True if it summarised or evicted anything. See the module docstring for the
        guarantees; the retention check is :func:`memory.context_summary.missing_facts`.
        """
        self._open()
        trigger = int(self.policy.summarize_at * self.budget)
        target = int(self.policy.compact_to * self.budget)
        if self.history_tokens() <= trigger:
            return False
        keep = self.policy.keep_recent_steps
        older = self._steps[:-keep] if keep else list(self._steps)
        if older:
            await self._merge(older)
        if self.history_tokens() > target and self._steps:
            await self._merge(list(self._steps))
        await self._evict(trigger)
        return True

    async def _merge(self, steps: Sequence[StepSummary]) -> None:
        self._rolling = await merge_steps(
            self._rolling,
            steps,
            summarizer=self._summarizer,
            fallback=self._fallback,
            policy=self.policy,
        )
        merged = {s.step_id for s in steps}
        self._steps = [s for s in self._steps if s.step_id not in merged]
        self._summaries_made += 1

    async def _evict(self, limit: int) -> None:
        """Last resort: oldest facts leave the prompt (recorded) until the history fits."""
        while self._rolling is not None and self.history_tokens() > limit:
            self._rolling, gone = evict_oldest(self._rolling)
            if gone is not None:
                self._omitted.append(gone.key)
