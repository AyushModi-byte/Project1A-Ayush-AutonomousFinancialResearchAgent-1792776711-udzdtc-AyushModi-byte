"""Models of the planning step (P23; PRD §16, §20, AB-3).

Three groups. The **context** (:class:`PlanContext`) is everything the planner reads: it is built by
the caller from state, so the planner makes no tool call and can be tested with literals. The
**model-facing schema** (:class:`PlanDraft`) is what the language model is asked to fill; it is a
proposal, checked by the validator and never trusted as a plan. The **results** carry the plan
together with how it was reached and what was changed, so the report and the AB-3 judge can see it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import Field, field_validator

from agent.edge_models import PolicyEffects
from ara.models.base import AraModel
from ara.models.enums import BreakerState
from ara.models.memory import MemoryHit
from ara.models.planning import (
    Assumption,
    PlanGap,
    PlanRevision,
    QueryProfile,
    Request,
    ResearchPlan,
)
from ara.models.primitives import EntityRef
from memory.episodic_models import RankedHint
from tools.report_config import ReportTemplate

MAX_FLAG_DETAIL = 500

__all__ = [
    "BudgetView",
    "IssueCode",
    "PlanContext",
    "PlanDelta",
    "PlanDraft",
    "PlanFlag",
    "PlanFlagCode",
    "PlanQuality",
    "PlanResult",
    "PrunedStep",
    "ReplanResult",
    "StepDraft",
    "ToolCatalog",
    "ToolInfo",
    "ValidationIssue",
    "ValidationReport",
]


# ---------------------------------------------------------------------------- tools and budget
class ToolInfo(AraModel):
    """What the planner needs to know about one tool right now."""

    name: str
    available: bool
    """Registered, enabled and unlocked (``ToolRegistry.available``)."""
    fallbacks: tuple[str, ...] = ()
    """The manifest's fallback chain, filtered to tools that can be called."""
    breaker: BreakerState = BreakerState.CLOSED

    @property
    def usable(self) -> bool:
        """Return True when the tool can be called now: available and its breaker not open."""
        return self.available and self.breaker is not BreakerState.OPEN


class ToolCatalog(AraModel):
    """The tools a plan may name, with their availability and circuit state."""

    tools: dict[str, ToolInfo]

    def knows(self, name: str) -> bool:
        """Return True when the manifest declares ``name`` (it may still be unavailable)."""
        return name in self.tools

    def usable(self, name: str) -> bool:
        """Return True when ``name`` exists and can be called now."""
        info = self.tools.get(name)
        return info is not None and info.usable


class BudgetView(AraModel):
    """The slice of the run budget a plan must fit (ADR-007)."""

    calls_remaining: int = Field(ge=0)
    max_steps: int = Field(ge=1)
    tokens_remaining: int | None = Field(default=None, ge=0)
    """The run's remaining LLM token allowance; None means the plan is not fitted to it."""


class PlanContext(AraModel):
    """Everything the planner reads (PRD §16 inputs)."""

    request: Request
    profile: QueryProfile
    assumptions: tuple[Assumption, ...] = ()
    scope_entities: tuple[EntityRef, ...] = ()
    """The entities to research: the profile's, plus those of an assumed reading (banks -> six)."""
    memory_hits: tuple[MemoryHit, ...] = ()
    hints: tuple[RankedHint, ...] = ()
    policy: tuple[PolicyEffects, ...] = ()
    catalog: ToolCatalog
    budget: BudgetView
    template: ReportTemplate
    budget_multiplier: float = Field(default=1.0, ge=1.0, le=5.0)
    """From a ``raise_budget`` episodic hint; applied to the call allowance (P20)."""


# ---------------------------------------------------------------------------- model-facing schema
class StepDraft(AraModel):
    """One step as the model proposes it (no cross-field rules: those are the validator's job)."""

    step_id: str = Field(max_length=40)
    objective: str = Field(max_length=500)
    tool_candidates: tuple[str, ...] = Field(max_length=6)
    expected_output: str = Field(max_length=500)
    depends_on: tuple[str, ...] = Field(default=(), max_length=12)
    success_criteria: str = Field(max_length=500)
    priority: int = Field(ge=1, le=5)
    est_calls: int = Field(ge=1, le=20)
    target_sections: tuple[str, ...] = Field(default=(), max_length=8)
    tool_rationale: str | None = Field(default=None, max_length=300)
    subject_tickers: tuple[str, ...] = Field(default=(), max_length=8)
    satisfiable_from_memory: bool = False
    memory_rationale: str | None = Field(default=None, max_length=500)


class PlanDraft(AraModel):
    """The structured output requested from the model."""

    rationale: str = Field(max_length=1500)
    steps: tuple[StepDraft, ...] = Field(max_length=30)
    gaps: tuple[PlanGap, ...] = Field(default=(), max_length=8)


# ---------------------------------------------------------------------------- validation
class IssueCode(StrEnum):
    """What a validator or lint rule can report."""

    # structure (errors)
    SCHEMA = "schema"
    NO_STEPS = "no_steps"
    DUPLICATE_ID = "duplicate_id"
    UNKNOWN_DEPENDENCY = "unknown_dependency"
    DEPENDENCY_ORDER = "dependency_order"
    SELF_DEPENDENCY = "self_dependency"
    # tools (errors / warnings)
    UNKNOWN_TOOL = "unknown_tool"
    UNAVAILABLE_TOOL = "unavailable_tool"
    NO_USABLE_TOOL = "no_usable_tool"
    # budget (errors)
    BUDGET_CALLS = "budget_calls"
    BUDGET_STEPS = "budget_steps"
    # coverage
    SECTION_UNCOVERED = "section_uncovered"
    SECTION_UNPRODUCIBLE = "section_unproducible"
    ENTITY_UNCOVERED = "entity_uncovered"
    NO_REPORT_STEP = "no_report_step"
    REPORT_NOT_LAST = "report_not_last"
    # memory
    MEMORY_UNSUPPORTED = "memory_unsupported"
    MEMORY_NOT_SUBSTITUTABLE = "memory_not_substitutable"
    # duplicates
    DUPLICATE_STEP = "duplicate_step"
    NEAR_DUPLICATE = "near_duplicate"
    # PRD §20 lint (warnings)
    WEB_FOR_STRUCTURED = "web_for_structured"
    NO_VERIFICATION = "no_verification"
    WEB_OVERRELIANCE = "web_overreliance"
    WRONG_GRANULARITY = "wrong_granularity"
    IGNORED_MEMORY = "ignored_memory"
    FEW_CANDIDATES = "few_candidates"


class ValidationIssue(AraModel):
    """One problem found in a plan."""

    code: IssueCode
    severity: Literal["error", "warning"]
    message: str = Field(min_length=1, max_length=500)
    step_id: str | None = None


class ValidationReport(AraModel):
    """Everything the validator found."""

    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        """The issues that make a plan unusable."""
        return tuple(i for i in self.issues if i.severity == "error")

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        """The issues that are worth reporting but do not block execution."""
        return tuple(i for i in self.issues if i.severity == "warning")

    @property
    def ok(self) -> bool:
        """Return True when there is no error."""
        return not self.errors

    def codes(self) -> frozenset[IssueCode]:
        """Return the set of codes present."""
        return frozenset(i.code for i in self.issues)

    def feedback(self) -> str:
        """Return the errors as one block of text for a repair prompt."""
        return "\n".join(
            f"- [{i.code.value}]{f' step {i.step_id}:' if i.step_id else ''} {i.message}"
            for i in self.errors
        )


# ---------------------------------------------------------------------------- results
class PlanFlagCode(StrEnum):
    """Why the plan departs from what the model proposed."""

    LLM_REPAIRED = "llm_repaired"
    DEFAULT_PLAN = "default_plan"
    MEMORY_MARKED = "memory_marked"
    MEMORY_CLAIM_DROPPED = "memory_claim_dropped"
    TOOL_EXCLUDED = "tool_excluded"
    STEP_DROPPED = "step_dropped"
    TOOL_DEMOTED = "tool_demoted"
    HINTS_APPLIED = "hints_applied"
    BUDGET_PRUNED = "budget_pruned"
    BUDGET_RAISED = "budget_raised"
    RECHECK_ADDED = "recheck_added"
    SECTION_GAP = "section_gap"


class PlanFlag(AraModel):
    """One adjustment or fallback, for the trace and the report's limitations.

    A detail longer than the limit is cut with an ellipsis rather than refused: it is a note for a
    reader, and a plan with many candidate tools made one long enough to stop the whole run
    (Challenge 4 on the offline replay, found by the P57 replay of all eight challenges).
    """

    code: PlanFlagCode
    detail: str = Field(min_length=1, max_length=MAX_FLAG_DETAIL)

    @field_validator("detail", mode="before")
    @classmethod
    def _clip(cls, value: object) -> object:
        if isinstance(value, str) and len(value) > MAX_FLAG_DETAIL:
            return value[: MAX_FLAG_DETAIL - 1] + "…"
        return value


class PrunedStep(AraModel):
    """A step removed to fit the budget."""

    step_id: str
    reason: str
    est_calls: int = Field(ge=0)
    objective: str = ""
    """What the step was for, so the disclosure says which company or topic is not covered."""


class PlanQuality(AraModel):
    """AB-3 rubric data: what a judge needs to assess planning quality (PRD §62)."""

    required_sections: int = Field(ge=0)
    covered_sections: int = Field(ge=0)
    declared_gaps: int = Field(ge=0)
    section_coverage: float = Field(ge=0.0, le=1.0)
    steps: int = Field(ge=0)
    steps_with_fallback: int = Field(ge=0)
    memory_satisfiable_steps: int = Field(ge=0)
    verification_steps: int = Field(ge=0)
    est_calls: int = Field(ge=0)
    call_budget: int = Field(ge=0)
    budget_utilisation: float = Field(ge=0.0)
    lint_warnings: dict[str, int] = Field(default_factory=dict)
    errors: int = Field(ge=0)
    method: str
    repairs: int = Field(ge=0)
    revisions: int = Field(default=0, ge=0)
    revision_reasons: tuple[str, ...] = ()


class PlanResult(AraModel):
    """What :meth:`~agent.planner.Planner.plan` returns."""

    plan: ResearchPlan
    report: ValidationReport
    method: Literal["llm", "llm_repaired", "default"]
    repairs: int = Field(ge=0)
    template_id: str
    flags: tuple[PlanFlag, ...] = ()
    pruned: tuple[PrunedStep, ...] = ()
    quality: PlanQuality
    provider: str | None = None
    model: str | None = None
    tokens_used: int = Field(default=0, ge=0)
    prompt_version: str


class PlanDelta(AraModel):
    """What a replan changed."""

    kept: tuple[str, ...] = ()
    """Completed steps, preserved exactly."""
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()


class ReplanResult(AraModel):
    """What :meth:`~agent.planner.Planner.replan` returns."""

    plan: ResearchPlan
    revision: PlanRevision
    delta: PlanDelta
    report: ValidationReport
    flags: tuple[PlanFlag, ...] = ()
    pruned: tuple[PrunedStep, ...] = ()
