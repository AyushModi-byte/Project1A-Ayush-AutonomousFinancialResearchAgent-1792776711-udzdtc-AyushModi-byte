"""Shared domain models for ARA-1 (Blueprint §3, §5).

Every model the rest of the system exchanges lives here, grouped by concern:

====================  =========================================================================
Module                Contents
====================  =========================================================================
``enums``             Every closed vocabulary: units, tiers, verdicts, span kinds, metric ids
``primitives``        ``Period``, ``Quantity``, ``EntityRef``, ``Provenance``
``evidence``          ``Evidence``, ``ToolResult``, ``ToolCallRecord``, ``AttemptRecord``
``memory``            ``MemoryRecord``, ``MemoryHit``, ``Episode``, ``Hint``
``recall``            ``StoreMetadata``, ``MemoryFilter``, ``RecallResult``, ``RecallHit``,
                      ``StoreOutcome``
``synthesis``         ``Conflict``, ``Resolution``, ``Triangulation``, ``Insight``, ``Thread``,
                      ``CalcRecord``
``report``            ``Claim``, ``VerifResult``, ``ReportDoc``, ``Citation``,
                      ``DegradationNote``
``planning``          ``Request``, ``QueryProfile``, ``AmbiguityReport``, ``ResearchPlan``,
                      ``Budgets``
``runtime``           ``ErrorRecord``, ``MetricResult``, ``NodeLatency``
``state``             ``ResearchState`` and its reducers
====================  =========================================================================

Import from this package rather than from the submodules: the grouping is an implementation detail
that keeps each file inside the size limit (CLAUDE.md §2), and a model may move between them.
"""

from ara.models.base import AraModel, MutableAraModel
from ara.models.enums import (
    CURRENCY_UNITS,
    RECONCILABLE_CAUSES,
    SCALE_FACTORS,
    AttemptOutcome,
    BreakerState,
    CalcType,
    ClaimKind,
    ConflictCause,
    CoverageState,
    DocType,
    EntityKind,
    ErrorClass,
    EvidenceKind,
    FiscalConvention,
    InsightKind,
    MetricID,
    QueryType,
    ReportFormat,
    ReportSection,
    ResolutionMethod,
    Scale,
    SpanKind,
    SpanStatus,
    Stakeholder,
    StepStatus,
    ToolStatus,
    Unit,
    Urgency,
    Verdict,
)
from ara.models.evidence import (
    AttemptRecord,
    Evidence,
    RawDocRef,
    ToolCallRecord,
    ToolResult,
)
from ara.models.memory import (
    Episode,
    EpisodeOutcome,
    Hint,
    MemoryHit,
    MemoryRecord,
    QuerySignature,
)
from ara.models.planning import (
    SLA_MINUTES,
    AmbiguityReport,
    Assumption,
    Budgets,
    Clarification,
    Interpretation,
    PlanRevision,
    PlanStep,
    QueryProfile,
    Request,
    ResearchPlan,
)
from ara.models.primitives import EntityRef, Period, Provenance, Quantity
from ara.models.recall import (
    MemoryFilter,
    RecallHit,
    RecallResult,
    ScoreParts,
    StoreMetadata,
    StoreOutcome,
)
from ara.models.report import (
    Citation,
    Claim,
    DegradationNote,
    ReportDoc,
    ReportSectionNode,
    VerifChecks,
    VerifResult,
)
from ara.models.runtime import ErrorRecord, MetricResult, NodeLatency
from ara.models.state import (
    ResearchState,
    append_unique,
    append_unique_by_id,
    merge_latency,
    merge_mapping,
    merge_token_usage,
    new_state,
    reducer_for,
    state_field_names,
    union_set,
)
from ara.models.synthesis import (
    CalcRecord,
    CalcStep,
    Conflict,
    Insight,
    Resolution,
    Thread,
    ThreadNode,
    Triangulation,
)

__all__ = [
    "CURRENCY_UNITS",
    "RECONCILABLE_CAUSES",
    "SCALE_FACTORS",
    "SLA_MINUTES",
    "AmbiguityReport",
    "AraModel",
    "Assumption",
    "AttemptOutcome",
    "AttemptRecord",
    "BreakerState",
    "Budgets",
    "CalcRecord",
    "CalcStep",
    "CalcType",
    "Citation",
    "Claim",
    "ClaimKind",
    "Clarification",
    "Conflict",
    "ConflictCause",
    "CoverageState",
    "DegradationNote",
    "DocType",
    "EntityKind",
    "EntityRef",
    "Episode",
    "EpisodeOutcome",
    "ErrorClass",
    "ErrorRecord",
    "Evidence",
    "EvidenceKind",
    "FiscalConvention",
    "Hint",
    "Insight",
    "InsightKind",
    "Interpretation",
    "MemoryFilter",
    "MemoryHit",
    "MemoryRecord",
    "MetricID",
    "MetricResult",
    "MutableAraModel",
    "NodeLatency",
    "Period",
    "PlanRevision",
    "PlanStep",
    "Provenance",
    "Quantity",
    "QueryProfile",
    "QuerySignature",
    "QueryType",
    "RawDocRef",
    "RecallHit",
    "RecallResult",
    "ReportDoc",
    "ReportFormat",
    "ReportSection",
    "ReportSectionNode",
    "Request",
    "ResearchPlan",
    "ResearchState",
    "Resolution",
    "ResolutionMethod",
    "Scale",
    "ScoreParts",
    "SpanKind",
    "SpanStatus",
    "Stakeholder",
    "StepStatus",
    "StoreMetadata",
    "StoreOutcome",
    "Thread",
    "ThreadNode",
    "ToolCallRecord",
    "ToolResult",
    "ToolStatus",
    "Triangulation",
    "Unit",
    "Urgency",
    "Verdict",
    "VerifChecks",
    "VerifResult",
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
