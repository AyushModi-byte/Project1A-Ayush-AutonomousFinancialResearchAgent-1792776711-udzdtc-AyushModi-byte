"""Memory, recording and observation for a tool call (P24; PRD §20, §22, Blueprint §3).

The three things around a tool call that are not the loop: asking long-term memory first (and
replacing the call if it can answer), recording the call as a
:class:`~ara.models.evidence.ToolCallRecord`
(the AB-1 / AB-4 trail), and turning the result into an observation - summarised into the context
manager, handed to the evidence sink - for the model to read.
"""

from __future__ import annotations

from collections.abc import Sequence

from agent.exec_config import ExecutorConfig
from agent.exec_models import (
    EvidenceSink,
    ExecEventKind,
    ObservationStore,
    SubstitutionNote,
    ToolIntent,
)
from agent.exec_prompt import summarize_result
from agent.exec_state import MemoryNote, StepState, Trace, add_event
from agent.guards import CallGuard
from ara.clock import Clock
from ara.ids import IdFactory
from ara.logging import redact
from ara.models.enums import SpanKind
from ara.models.evidence import ToolCallRecord, ToolResult
from ara.models.memory import MemoryHit
from memory.service import LongTermMemory

__all__ = ["CallIO"]


class CallIO:
    """Memory lookup, call recording and observation for the executor."""

    def __init__(
        self,
        *,
        memory: LongTermMemory | None,
        context: ObservationStore | None,
        sink: EvidenceSink | None,
        config: ExecutorConfig,
        trace: Trace,
        ids: IdFactory,
        clock: Clock,
    ) -> None:
        self._memory = memory
        self._context = context
        self._sink = sink
        self._cfg = config
        self._trace = trace
        self._ids = ids
        self._clock = clock

    async def ask_memory(
        self, st: StepState, intent: ToolIntent, guard: CallGuard, iteration: int
    ) -> tuple[MemoryNote, bool]:
        """Consult long-term memory before the call (PRD §20 heuristic 1).

        Returns what memory said and whether it answered; when it did, the call must not be made.
        """
        if self._memory is None:
            return MemoryNote(), False
        step_id = st.step.step_id
        with self._trace.span(SpanKind.MEMORY_READ, intent.tool, {"step": step_id}) as span:
            found = await self._memory.lookup_before_call(
                intent.tool,
                intent.args,
                step_id=step_id,
                next_evidence_id=self._ids.next_evidence_id,
            )
            sub = found.substitution
            span.attrs.update({"hit": sub is not None, "reason": found.reason})
        if sub is None:
            return MemoryNote(True, f"miss: {found.reason}"), False
        ids = tuple(e.evidence_id for e in sub.evidence)
        st.subs.append(
            SubstitutionNote(
                tool=intent.tool,
                substitution_id=sub.substitution_id,
                evidence_ids=ids,
                ttl_seconds=sub.ttl_seconds,
            )
        )
        st.evidence += list(ids)
        if self._sink is not None and hasattr(self._sink, "ingest_memory"):
            self._sink.ingest_memory(step_id, sub.evidence, sub.hits)
        if self._context is not None:
            for e in sub.evidence:
                self._context.add_evidence(e)
        lines = "\n".join(f"[{e.evidence_id}] {(e.text or '')[:300]}" for e in sub.evidence[:8])
        head = f"[memory:{intent.tool}] answered from memory ({len(ids)} records; no call made)"
        text = f"{head}\n{lines}"
        st.observations.append(text)
        st.successes += 1
        guard.record(intent.tool, intent.args, f"memory:{sub.substitution_id}", text)
        add_event(
            st, ExecEventKind.MEMORY_SUBSTITUTION, f"{intent.tool}: {len(ids)} records", iteration
        )
        return MemoryNote(True, f"hit: {len(ids)} records"), True

    def publish_memory_hits(self, step_id: str, hits: Sequence[MemoryHit]) -> None:
        """Hand the passages a memory-only step read to the sink, so AB-4 counts them."""
        if self._sink is not None and hasattr(self._sink, "ingest_memory"):
            self._sink.ingest_memory(step_id, (), hits)

    def note_external_call(self, result: ToolResult) -> None:
        """Count a call that reached a provider (the AB-4 denominator); a cache hit did not."""
        if self._memory is not None and not result.cache_hit:
            self._memory.note_external_call(result.tool)

    def record(
        self, st: StepState, intent: ToolIntent, fingerprint: str, result: ToolResult
    ) -> ToolCallRecord:
        """Record the call with the thought that motivated it."""
        record = ToolCallRecord(
            call_id=self._ids.call_id(),
            step_id=st.step.step_id,
            tool=intent.tool,
            args_fingerprint=fingerprint,
            args_redacted=dict(redact(dict(intent.args))),
            reason=intent.need or "no reason given",
            alternatives_rejected=intent.alternatives_rejected,
            expected_output=intent.expected_output,
            result=result,
            started_at=self._clock.now(),
        )
        st.calls.append(record)
        return record

    async def observe(self, st: StepState, record: ToolCallRecord, result: ToolResult) -> str:
        """Summarise a result for the model, store it in the context, hand it to the sink.

        The evidence ids a step is credited with come from the sink when there is one: those are
        the normalised, tiered records (P27) that a report can cite. The context's own chunk ids
        (raw slices of the payload, kept so the model can read it) are credited only when no sink is
        wired, which is the state of the world before the normaliser existed.
        """
        text = summarize_result(result, self._cfg.loop.observation_max_chars)
        digest = None
        if self._context is not None and result.succeeded and result.provenance:
            digest = self._context.ingest_tool_output(
                result.tool, result.data, result.provenance[0], group=record.call_id
            )
        ids: list[str] = []
        if self._sink is not None and result.succeeded:
            with self._trace.span(SpanKind.EVIDENCE, record.tool, {"call_id": record.call_id}):
                ids = list(await self._sink.ingest(st.step.step_id, record))
        elif digest is not None:
            ids = list(digest.evidence_ids)
        st.evidence += ids
        if digest is not None:
            text = (
                f"[{result.tool}] status={result.status.value}\n{digest.digest}\n"
                f"evidence: {', '.join(ids)}"
            )
        return text
