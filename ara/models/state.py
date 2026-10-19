"""The shared graph state and its reducers (PRD §13, Blueprint §3).

:data:`ResearchState` is a :class:`~typing.TypedDict` whose values are Pydantic models. That split
is deliberate and is what PRD §13 means by "Pydantic + TypedDict reducers":

* LangGraph merges node outputs into a ``TypedDict`` and reads the reducer out of each field's
  :data:`~typing.Annotated` metadata, so the state container has to be a ``TypedDict``.
* Everything *inside* it is a validated Pydantic model, so a node cannot write a half-formed
  evidence record or an untagged claim.

**Why the reducers dedupe rather than concatenate.** A LangGraph node can run more than once — the
executor loops, the verifier retries, and a resumed checkpoint replays the last superstep. With a
plain ``operator.add`` reducer, a replay appends the same evidence twice, and every count downstream
is then wrong: AB-1 sees inflated tool calls, triangulation sees two "independent" copies of one
figure, and the report cites the same source twice. :func:`append_unique_by_id` keeps the first
occurrence of each id and drops later duplicates, which makes replay idempotent.

``ara`` depends on nothing (Blueprint §13), so the reducers here are plain functions and the
annotations are plain :mod:`typing`. LangGraph reads them in P25 without ``ara`` ever importing it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from functools import lru_cache
from typing import Annotated, Any, TypedDict, TypeVar, get_type_hints

from ara.models.enums import BreakerState, CoverageState, MetricID, StepStatus
from ara.models.evidence import AttemptRecord, Evidence, RawDocRef, ToolCallRecord
from ara.models.memory import Hint, MemoryHit
from ara.models.planning import (
    AmbiguityReport,
    Assumption,
    Budgets,
    Clarification,
    PlanRevision,
    QueryProfile,
    Request,
    ResearchPlan,
)
from ara.models.primitives import EntityRef
from ara.models.report import Claim, DegradationNote, ReportDoc, VerifResult
from ara.models.runtime import ErrorRecord, MetricResult
from ara.models.synthesis import CalcRecord, Conflict, Insight, Resolution, Thread, Triangulation
from ara.usage import TokenUsage

__all__ = [
    "ID_FIELDS",
    "ResearchState",
    "append_memory_hits",
    "append_unique",
    "append_unique_by_id",
    "merge_latency",
    "merge_mapping",
    "merge_token_usage",
    "new_state",
    "reducer_for",
    "state_field_names",
    "union_set",
]

_T = TypeVar("_T")

#: Attribute each appendable model is deduplicated on. Resolved by trying each name in order, so one
#: reducer serves models that spell their identity differently.
ID_FIELDS: tuple[str, ...] = (
    "evidence_id",
    "call_id",
    "conflict_id",
    "triangulation_id",
    "insight_id",
    "thread_id",
    "calc_id",
    "claim_id",
    "error_id",
    "assumption_id",
    "hint_id",
    "record_id",
)


def _identity_of(item: object) -> Any:
    """Return the value a model is deduplicated on.

    Falls back to the model itself when no known id field is present, which works because every
    appendable model is frozen and therefore hashable (see :mod:`ara.models.base`).
    """
    for name in ID_FIELDS:
        value = getattr(item, name, None)
        if value is not None:
            return value
    return item


def append_unique_by_id(
    existing: Sequence[_T] | None, incoming: Sequence[_T] | None
) -> tuple[_T, ...]:
    """Append ``incoming`` to ``existing``, dropping anything whose id is already present.

    The first occurrence wins. A node that re-emits a record it already wrote — on a retry, a
    correction loop or a checkpoint replay — therefore leaves the state unchanged rather than
    doubling it.
    """
    result: list[_T] = list(existing or ())
    seen = {_identity_of(item) for item in result}
    for item in incoming or ():
        key = _identity_of(item)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return tuple(result)


def append_memory_hits(
    existing: Sequence[MemoryHit] | None, incoming: Sequence[MemoryHit] | None
) -> tuple[MemoryHit, ...]:
    """Append hits by record id; a hit that replaced a call (``satisfied_step``) supersedes others.

    Planning recalls a record first, and a step later answers from the same record. Keeping only
    the first occurrence would erase the fact that memory replaced a call, which AB-4 counts.
    """
    result: list[MemoryHit] = list(existing or ())
    index = {h.record_id: i for i, h in enumerate(result)}
    for hit in incoming or ():
        i = index.get(hit.record_id)
        if i is None:
            index[hit.record_id] = len(result)
            result.append(hit)
        elif hit.satisfied_step and not result[i].satisfied_step:
            result[i] = hit
    return tuple(result)


def append_unique(existing: Sequence[_T] | None, incoming: Sequence[_T] | None) -> tuple[_T, ...]:
    """Append ``incoming``, dropping values already present.

    For sequences of plain values (attempt records, degradation notes, revisions) where identity
    is the whole value rather than an id field.
    """
    result: list[_T] = list(existing or ())
    seen = set(result)
    for item in incoming or ():
        if item in seen:
            continue
        seen.add(item)
        result.append(item)
    return tuple(result)


def union_set(existing: frozenset[str] | None, incoming: frozenset[str] | None) -> frozenset[str]:
    """Union two sets, for the call-fingerprint guard (Blueprint §3 ``call_fingerprints``)."""
    return frozenset(existing or frozenset()) | frozenset(incoming or frozenset())


def merge_mapping(existing: dict[str, _T] | None, incoming: dict[str, _T] | None) -> dict[str, _T]:
    """Merge two mappings, with ``incoming`` winning on conflict.

    Last write wins is correct for *status* fields: a step's status, a breaker's state and a
    section's coverage all describe the present, so the newer value supersedes the older.
    """
    merged: dict[str, _T] = dict(existing or {})
    merged.update(incoming or {})
    return merged


def merge_token_usage(
    existing: dict[str, TokenUsage] | None, incoming: dict[str, TokenUsage] | None
) -> dict[str, TokenUsage]:
    """Merge per-node token usage by summing, since usage accumulates rather than replaces."""
    merged: dict[str, TokenUsage] = dict(existing or {})
    for node, usage in (incoming or {}).items():
        merged[node] = merged.get(node, TokenUsage()) + usage
    return merged


def merge_latency(
    existing: dict[str, int] | None, incoming: dict[str, int] | None
) -> dict[str, int]:
    """Merge per-node latency by summing, so a node visited twice reports its total time."""
    merged: dict[str, int] = dict(existing or {})
    for node, latency_ms in (incoming or {}).items():
        merged[node] = merged.get(node, 0) + latency_ms
    return merged


class ResearchState(TypedDict, total=False):
    """The state every graph node reads and writes (Blueprint §3, all 38 fields).

    ``total=False`` because a node returns only the keys it changed; LangGraph merges that partial
    dict through the reducers. :func:`new_state` builds the fully-populated starting value.

    Annotated fields carry their merge rule. Unannotated fields are last-write-wins, which is right
    for a pointer or a versioned document: ``current_step`` moves, ``plan`` is replaced by its next
    version, ``draft_report`` is replaced by its corrected form.
    """

    # --- identity ---
    session_id: str
    trace_id: str

    # --- request and analysis ---
    query_raw: str
    request: Request
    query_profile: QueryProfile
    entities: Annotated[tuple[EntityRef, ...], append_unique]
    ambiguity: AmbiguityReport
    assumptions: Annotated[tuple[Assumption, ...], append_unique_by_id]
    clarification: Clarification | None

    # --- memory ---
    memory_hits: Annotated[tuple[MemoryHit, ...], append_memory_hits]
    strategy_hints: Annotated[tuple[Hint, ...], append_unique_by_id]

    # --- planning and progress ---
    plan: ResearchPlan
    plan_history: Annotated[tuple[PlanRevision, ...], append_unique]
    current_step: str
    step_status: Annotated[dict[str, StepStatus], merge_mapping]
    coverage: Annotated[dict[str, CoverageState], merge_mapping]

    # --- tool execution ---
    tool_calls: Annotated[tuple[ToolCallRecord, ...], append_unique_by_id]
    tool_attempts: Annotated[tuple[AttemptRecord, ...], append_unique]
    call_fingerprints: Annotated[frozenset[str], union_set]
    circuit_state: Annotated[dict[str, BreakerState], merge_mapping]
    budgets: Budgets
    gathered_raw: Annotated[dict[str, RawDocRef], merge_mapping]

    # --- synthesis ---
    evidence: Annotated[tuple[Evidence, ...], append_unique_by_id]
    conflicts: Annotated[tuple[Conflict, ...], append_unique_by_id]
    resolutions: Annotated[tuple[Resolution, ...], append_unique]
    triangulations: Annotated[tuple[Triangulation, ...], append_unique_by_id]
    insights: Annotated[tuple[Insight, ...], append_unique_by_id]
    narrative_threads: Annotated[tuple[Thread, ...], append_unique_by_id]
    calculations: Annotated[tuple[CalcRecord, ...], append_unique_by_id]

    # --- reporting and verification ---
    draft_report: ReportDoc | None
    claims: Annotated[tuple[Claim, ...], append_unique_by_id]
    verification_results: Annotated[tuple[VerifResult, ...], append_unique]
    degradation_notes: Annotated[tuple[DegradationNote, ...], append_unique]
    final_report: ReportDoc | None

    # --- observability and evaluation ---
    errors: Annotated[tuple[ErrorRecord, ...], append_unique_by_id]
    metrics: Annotated[dict[MetricID, MetricResult], merge_mapping]
    token_usage: Annotated[dict[str, TokenUsage], merge_token_usage]
    latency: Annotated[dict[str, int], merge_latency]
    trace_ref: str | None


@lru_cache(maxsize=1)
def _resolved_hints() -> dict[str, Any]:
    """Return :data:`ResearchState`'s annotations with their metadata intact.

    This module uses ``from __future__ import annotations``, so the raw ``__annotations__`` are
    strings and carry no ``__metadata__``. :func:`typing.get_type_hints` with ``include_extras``
    evaluates them, which is what makes the reducers readable — both here and by LangGraph in P25.
    """
    return get_type_hints(ResearchState, include_extras=True)


def state_field_names() -> frozenset[str]:
    """Return every field name :data:`ResearchState` declares.

    Used by the Blueprint §3 completeness test, so a field dropped from the state is caught rather
    than discovered when a node reaches for it.
    """
    return frozenset(_resolved_hints())


def new_state(
    *,
    session_id: str,
    trace_id: str,
    query_raw: str,
    request: Request,
    budgets: Budgets,
) -> ResearchState:
    """Build the starting state for a run.

    Every collection starts empty and every optional starts ``None``, so a node never has to
    distinguish "absent" from "empty" — which is the distinction that produces ``KeyError`` three
    nodes later.

    Args:
        session_id: Run identity, also the checkpointer thread id.
        trace_id: Trace identity, which names the trace file.
        query_raw: The request exactly as received, kept verbatim for the report.
        request: Parsed request with urgency and format.
        budgets: Call, attempt, token and deadline allowances for this run.
    """
    return ResearchState(
        session_id=session_id,
        trace_id=trace_id,
        query_raw=query_raw,
        request=request,
        entities=(),
        assumptions=(),
        clarification=None,
        memory_hits=(),
        strategy_hints=(),
        plan_history=(),
        current_step="",
        step_status={},
        coverage={},
        tool_calls=(),
        tool_attempts=(),
        call_fingerprints=frozenset(),
        circuit_state={},
        budgets=budgets,
        gathered_raw={},
        evidence=(),
        conflicts=(),
        resolutions=(),
        triangulations=(),
        insights=(),
        narrative_threads=(),
        calculations=(),
        draft_report=None,
        claims=(),
        verification_results=(),
        degradation_notes=(),
        final_report=None,
        errors=(),
        metrics={},
        token_usage={},
        latency={},
        trace_ref=None,
    )


def reducer_for(field: str) -> Callable[[Any, Any], Any] | None:
    """Return the reducer annotated on ``field``, or ``None`` when it is last-write-wins.

    Lets the graph assembly (P25) and the state tests read the merge rules off one definition rather
    than restating them.
    """
    annotation = _resolved_hints().get(field)
    metadata = getattr(annotation, "__metadata__", ())
    for item in metadata:
        if callable(item):
            reducer: Callable[[Any, Any], Any] = item
            return reducer
    return None
