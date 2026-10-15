"""Models of the ReAct execution layer (P24; PRD §17, §56, §57, Blueprint §3).

Everything an execution leaves behind is a record: a :class:`ThoughtRecord` per iteration (the
decision record of source C5.4), the tool calls (``ToolCallRecord``, reused from P04), the memory
substitutions, the guard events, and finally a :class:`StepRun` per step and an
:class:`ExecutionReport` per run. The executor never narrates; it records.

``ThoughtRecord.memory_checked`` is set by the **executor**, not claimed by the model: it is true
only if the long-term-memory lookup before the call was actually made.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import Field

from agent.guards import CoverageReport
from ara.models.base import AraModel
from ara.models.enums import StepStatus
from ara.models.evidence import ToolCallRecord
from ara.models.primitives import Provenance
from ara.models.runtime import ErrorRecord

__all__ = [
    "EvidenceSink",
    "ExecEvent",
    "ExecEventKind",
    "ExecutionReport",
    "ObservationStore",
    "StepRun",
    "SubstitutionNote",
    "ThoughtRecord",
    "ToolIntent",
]

Action = Literal["call_tool", "finish", "abandon"]


class ToolIntent(AraModel):
    """A validated request to call one tool: the output of the parser."""

    tool: str = Field(min_length=1, max_length=64)
    args: dict[str, Any]
    need: str = Field(max_length=300)
    alternatives_rejected: tuple[str, ...] = ()
    expected_output: str = Field(max_length=300)


class ThoughtRecord(AraModel):
    """One iteration's decision record (source C5.4, PRD §17)."""

    iteration: int = Field(ge=1, le=10)
    need: str = Field(max_length=300)
    action: Action
    chosen_tool: str | None = Field(default=None, max_length=64)
    alternatives_rejected: tuple[str, ...] = Field(default=(), max_length=5)
    expected_output: str = Field(max_length=300)
    memory_checked: bool = False
    """True only if the executor looked in memory before the call (never the model's word)."""
    memory_result: str | None = Field(default=None, max_length=300)
    fingerprint: str | None = Field(default=None, max_length=64)
    """Fingerprint of (tool, canonical args), the key the circular-reasoning guard uses."""


class ExecEventKind(StrEnum):
    """What the executor or a guard did that is worth a trace line."""

    DUPLICATE_CALL = "duplicate_call"
    REPLAN_REQUESTED = "replan_requested"
    PREMATURE_FINISH_REJECTED = "premature_finish_rejected"
    MALFORMED_INTENT = "malformed_intent"
    INTENT_REPAIRED = "intent_repaired"
    MEMORY_SUBSTITUTION = "memory_substitution"
    TOOL_FAILED = "tool_failed"
    BUDGET_EXHAUSTED = "budget_exhausted"
    ITERATION_CAP = "iteration_cap"
    STEP_ABANDONED = "step_abandoned"
    LLM_FAILED = "llm_failed"
    DEPENDENCY_FAILED = "dependency_failed"
    SUMMARY_FALLBACK = "summary_fallback"


class ExecEvent(AraModel):
    """One guard action or notable event, with its iteration."""

    kind: ExecEventKind
    detail: str = Field(min_length=1, max_length=500)
    iteration: int | None = Field(default=None, ge=1)


class SubstitutionNote(AraModel):
    """Memory answered a call (PRD §20 heuristic 1); no tool was called."""

    tool: str
    substitution_id: str
    evidence_ids: tuple[str, ...] = ()
    ttl_seconds: int = Field(ge=0)


class StepRun(AraModel):
    """Everything one step's execution produced."""

    step_id: str
    status: StepStatus
    iterations: int = Field(ge=0)
    thoughts: tuple[ThoughtRecord, ...] = ()
    calls: tuple[ToolCallRecord, ...] = ()
    substitutions: tuple[SubstitutionNote, ...] = ()
    events: tuple[ExecEvent, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    observations: int = Field(default=0, ge=0)
    """Successful observations (a usable tool result or a memory substitution)."""
    summary: str | None = Field(default=None, max_length=2000)
    error: ErrorRecord | None = None
    errors: tuple[ErrorRecord, ...] = ()
    """Every failed tool call in the step, with whether a later call recovered it (P32)."""
    replan_requested: bool = False
    replan_reason: str | None = Field(default=None, max_length=500)
    budget_exhausted: bool = False
    tokens_used: int = Field(default=0, ge=0)

    def has(self, kind: ExecEventKind) -> bool:
        """Return True when the run carries an event of ``kind``."""
        return any(e.kind is kind for e in self.events)


class ExecutionReport(AraModel):
    """The outcome of running a plan's research steps."""

    runs: tuple[StepRun, ...] = ()
    step_status: dict[str, StepStatus] = Field(default_factory=dict)
    coverage: CoverageReport
    replan_requested: bool = False
    replan_reason: str | None = None
    budget_exhausted: bool = False
    stopped_before: str | None = None
    """The step the run stopped at: the report step, or the one that asked for a replan."""
    calls_made: int = Field(default=0, ge=0)
    duplicates_blocked: int = Field(default=0, ge=0)
    substitutions: int = Field(default=0, ge=0)

    @property
    def can_synthesize(self) -> bool:
        """Return True when every required section is satisfied or has its gap disclosed (§57)."""
        return self.coverage.can_synthesize


@runtime_checkable
class EvidenceSink(Protocol):
    """Where a completed call's raw result goes to become evidence (the P27 normalizer).

    Interface only until P27: the executor hands over the call and receives the ids of the evidence
    records produced, if any.
    """

    async def ingest(self, step_id: str, call: ToolCallRecord) -> Sequence[str]:
        """Normalise ``call`` into evidence and return the new evidence ids."""
        ...


@runtime_checkable
class ObservationStore(Protocol):
    """Where an observation is stored and summarised (the context manager, P18)."""

    def ingest_tool_output(
        self, tool: str, payload: Any, provenance: Provenance, *, group: str | None = None
    ) -> Any:
        """Store ``payload`` as evidence chunks; return the digest and the new evidence ids."""
        ...

    def add_evidence(self, evidence: Any) -> None:
        """Hold a normalised evidence record."""
        ...

    def mark_step(self, step_id: str, status: StepStatus) -> None:
        """Record a step's status."""
        ...

    async def record_step(
        self,
        step_id: str,
        text: str,
        *,
        evidence_ids: Sequence[str] = (),
        calc_ids: Sequence[str] = (),
    ) -> Any:
        """Record what a completed step established."""
        ...
