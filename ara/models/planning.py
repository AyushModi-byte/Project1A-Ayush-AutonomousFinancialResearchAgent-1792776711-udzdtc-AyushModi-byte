"""Request intake, query analysis, disambiguation, planning and budgets.

PRD §7, §14-16, §83; Blueprint §3. These are the models produced before any external call is made,
and they are where the run's scope is fixed and disclosed: an :class:`Assumption` that is not
recorded here cannot appear in the report's "Scope & Assumptions" section, which is the whole point
of recording it (PRD §15).

:class:`Budgets` is the only model here that is mutable, because it is spent down as the run
proceeds (ADR-006/ADR-007).
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel, MutableAraModel
from ara.models.enums import QueryType, ReportFormat, ReportSection, Stakeholder, Urgency
from ara.models.primitives import EntityRef, Period

__all__ = [
    "AmbiguityReport",
    "Assumption",
    "Budgets",
    "Clarification",
    "Interpretation",
    "PlanGap",
    "PlanRevision",
    "PlanStep",
    "QueryProfile",
    "Request",
    "ResearchPlan",
]

#: SLA minutes per urgency level (PRD §7, source B4.1).
SLA_MINUTES: dict[Urgency, int] = {
    Urgency.STANDARD: 240,
    Urgency.URGENT: 60,
    Urgency.CRITICAL: 30,
}


def _utc(value: datetime) -> datetime:
    """Require an aware UTC timestamp."""
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
    return value.astimezone(UTC)


class Request(AraModel):
    """The incoming research request (PRD §7, Blueprint §3)."""

    query: str = Field(min_length=1, max_length=4000)
    stakeholder: Stakeholder | None = None
    urgency: Urgency = Urgency.STANDARD
    output_format: ReportFormat = ReportFormat.FULL_REPORT
    received_at: datetime
    deadline: datetime | None = None
    interactive: bool = True
    """False in non-interactive mode, where the disambiguator assumes rather than asks (PRD §7)."""

    @field_validator("received_at", "deadline")
    @classmethod
    def _utc_timestamps(cls, value: datetime | None) -> datetime | None:
        """Require aware UTC timestamps."""
        return None if value is None else _utc(value)

    @model_validator(mode="after")
    def _check_deadline(self) -> Self:
        """A deadline before the request arrived is unsatisfiable."""
        if self.deadline is not None and self.deadline <= self.received_at:
            raise ValueError("deadline is at or before received_at")
        return self

    @property
    def sla_minutes(self) -> int:
        """Return the SLA budget in minutes implied by the urgency."""
        return SLA_MINUTES[self.urgency]


class QueryProfile(AraModel):
    """Classification of the request (PRD §14, FR-002).

    ``ambiguity`` drives the ask-or-assume decision; ``missing_dimensions`` names what is
    unclear, so the disambiguator can act on it rather than restate that something is vague.
    """

    query_type: QueryType
    complexity: int = Field(ge=1, le=5)
    entities: tuple[EntityRef, ...] = ()
    periods: tuple[Period, ...] = ()
    timeframe_note: str | None = Field(default=None, max_length=300)
    ambiguity: float = Field(ge=0.0, le=1.0)
    missing_dimensions: tuple[str, ...] = ()
    temporal_sensitivity: bool = False
    """Set when the subject is changing fast enough that as-of stamps matter (FR-010)."""
    metric_focus: tuple[str, ...] = ()
    requested_sections: tuple[ReportSection, ...] = ()
    """Report sections the request asks for or implies (P21); empty means the template decides."""
    unresolved_entities: tuple[str, ...] = ()
    """Names the SEC table could not identify (private, foreign or unknown), never guessed (P21)."""
    temporal_signals: tuple[str, ...] = ()
    """Which rate-of-change cues fired, so the as-of requirement can be explained (FR-010)."""
    as_of_date: date | None = None
    """The date the answer must be current to; required whenever ``temporal_sensitivity`` is set."""

    @model_validator(mode="after")
    def _check_ambiguity_evidence(self) -> Self:
        """High ambiguity must say what is ambiguous."""
        if self.ambiguity >= 0.5 and not self.missing_dimensions:
            raise ValueError(
                f"ambiguity {self.ambiguity} is high but no missing_dimensions are named; "
                "the disambiguator has nothing to act on"
            )
        return self

    @model_validator(mode="after")
    def _check_as_of(self) -> Self:
        """A time-sensitive request must say what it is time-sensitive to."""
        if self.temporal_sensitivity and self.as_of_date is None:
            raise ValueError("temporal_sensitivity requires an as_of_date (FR-010)")
        return self


class Interpretation(AraModel):
    """One candidate reading of an ambiguous query (PRD §15)."""

    label: str = Field(min_length=1, max_length=200)
    probability: float = Field(ge=0.0, le=1.0)
    entities: tuple[EntityRef, ...] = ()
    implied_tools: tuple[str, ...] = ()
    note: str | None = Field(default=None, max_length=500)


class Assumption(AraModel):
    """A disclosed assumption (PRD §15).

    Every assumption is rendered into the report's "Scope & Assumptions" section. ``alternatives``
    records what was *not* assumed, so the reader can see the fork rather than only the branch
    taken.
    """

    assumption_id: str = Field(min_length=2, max_length=40)
    dimension: str = Field(min_length=1, max_length=80)
    chosen: str = Field(min_length=1, max_length=500)
    alternatives: tuple[str, ...] = ()
    rationale: str = Field(min_length=1, max_length=1000)
    confidence: float = Field(ge=0.0, le=1.0)


class Clarification(AraModel):
    """The single clarifying question the CLI may ask, and its answer (PRD §7, Blueprint §2)."""

    question: str = Field(min_length=1, max_length=1000)
    asked_at: datetime
    answer: str | None = Field(default=None, max_length=2000)
    answered_at: datetime | None = None

    @field_validator("asked_at", "answered_at")
    @classmethod
    def _utc_timestamps(cls, value: datetime | None) -> datetime | None:
        """Require aware UTC timestamps."""
        return None if value is None else _utc(value)

    @model_validator(mode="after")
    def _check_answer_pairing(self) -> Self:
        """An answer needs a timestamp, and cannot predate the question."""
        if (self.answer is None) != (self.answered_at is None):
            raise ValueError("answer and answered_at must be set together")
        if self.answered_at is not None and self.answered_at < self.asked_at:
            raise ValueError("answered_at precedes asked_at")
        return self

    @property
    def is_answered(self) -> bool:
        """Return True once an answer has come back."""
        return self.answer is not None


class AmbiguityReport(AraModel):
    """The disambiguator's output (PRD §15, Blueprint §3).

    ``decision`` records which branch of the ask-or-assume rule fired, and the rule itself is
    enforced here: asking is only justified when ambiguity is high *and* the candidate readings
    would lead to different tool plans.
    """

    ambiguity: float = Field(ge=0.0, le=1.0)
    interpretations: tuple[Interpretation, ...] = ()
    missing_dimensions: tuple[str, ...] = ()
    decision: str = Field(pattern="^(ask|assume|unambiguous)$")
    plans_diverge: bool = False
    rationale: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def _check_decision_rule(self) -> Self:
        """Enforce PRD §15: ask iff ambiguity >= 0.75 and the cheapest readings diverge."""
        if self.decision == "ask":
            if self.ambiguity < 0.75 or not self.plans_diverge:
                raise ValueError(
                    "asking requires ambiguity >= 0.75 and diverging tool plans (PRD §15); "
                    f"got ambiguity={self.ambiguity}, plans_diverge={self.plans_diverge}"
                )
            if len(self.interpretations) < 2:
                raise ValueError("asking requires at least two candidate interpretations")
        if self.decision == "unambiguous" and self.missing_dimensions:
            raise ValueError("a query with missing dimensions is not unambiguous")
        return self


class PlanStep(AraModel):
    """One step of a research plan (PRD §16).

    ``tool_candidates`` is ordered: primary first, then fallbacks, which is what gives ERR-002 its
    two-fallback minimum something to draw on.
    """

    step_id: str = Field(min_length=1, max_length=40)
    objective: str = Field(min_length=1, max_length=500)
    tool_candidates: tuple[str, ...] = Field(min_length=1)
    expected_output: str = Field(min_length=1, max_length=500)
    depends_on: tuple[str, ...] = ()
    success_criteria: str = Field(min_length=1, max_length=500)
    priority: int = Field(ge=1, le=5)
    """1 is the most important step and 5 the least; budget pruning removes 5s first (P23)."""
    est_calls: int = Field(ge=1, le=20)
    satisfiable_from_memory: bool = False
    memory_rationale: str | None = Field(default=None, max_length=500)
    target_sections: tuple[str, ...] = ()
    tool_rationale: str | None = Field(default=None, max_length=300)
    """Why the primary tool was chosen over the alternatives (PRD §20); required to justify a
    web search for numbers a structured tool could supply."""
    subject_tickers: tuple[str, ...] = ()
    """Companies the step is about, so memory can be matched to the step (P23)."""

    @model_validator(mode="after")
    def _check_memory_rationale(self) -> Self:
        """A step that claims memory can replace a call must say why (PRD §16)."""
        if self.satisfiable_from_memory and not self.memory_rationale:
            raise ValueError(
                f"step {self.step_id} claims memory can substitute an external call but gives no "
                "rationale"
            )
        if self.step_id in self.depends_on:
            raise ValueError(f"step {self.step_id} depends on itself")
        return self


class PlanRevision(AraModel):
    """A record of why the plan changed (Blueprint §3, AB-3)."""

    version: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=1000)
    trigger: str = Field(min_length=1, max_length=120)
    revised_at: datetime
    steps_added: tuple[str, ...] = ()
    steps_removed: tuple[str, ...] = ()
    steps_changed: tuple[str, ...] = ()
    """Steps kept but altered (for example a tool dropped from the candidates)."""

    @field_validator("revised_at")
    @classmethod
    def _utc_revised_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _utc(value)


class PlanGap(AraModel):
    """A report section the plan knowingly does not produce, and why (PRD §16)."""

    section: str = Field(min_length=1, max_length=60)
    reason: str = Field(min_length=1, max_length=400)


class ResearchPlan(AraModel):
    """A validated, versioned research plan (PRD §16, FR-001).

    Validation here covers what can be checked without the tool registry: unique step ids, a true
    DAG, and dependencies that exist. Tool existence and budget fit are checked by the plan
    validator node, which has the registry and the budget to hand.
    """

    plan_id: str = Field(min_length=2, max_length=40)
    version: int = Field(default=1, ge=1)
    steps: tuple[PlanStep, ...] = Field(min_length=1)
    created_at: datetime
    rationale: str = Field(min_length=1, max_length=2000)
    est_total_calls: int = Field(ge=1)
    gaps: tuple[PlanGap, ...] = ()
    """Template sections declared as not covered, so coverage is disclosed, not silent."""

    @field_validator("created_at")
    @classmethod
    def _utc_created_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _utc(value)

    @model_validator(mode="after")
    def _check_dag(self) -> Self:
        """Step ids must be unique, dependencies must exist, and there must be no cycle."""
        ids = [step.step_id for step in self.steps]
        if len(set(ids)) != len(ids):
            raise ValueError(f"plan {self.plan_id} repeats a step id")
        known = set(ids)
        for step in self.steps:
            unknown = set(step.depends_on) - known
            if unknown:
                raise ValueError(
                    f"step {step.step_id} depends on unknown step(s) {sorted(unknown)}"
                )
        order = {step_id: index for index, step_id in enumerate(ids)}
        for step in self.steps:
            for dependency in step.depends_on:
                if order[dependency] >= order[step.step_id]:
                    raise ValueError(
                        f"step {step.step_id} depends on {dependency}, which is not earlier in the "
                        "plan; steps must form a DAG in execution order"
                    )
        estimated = sum(step.est_calls for step in self.steps)
        if self.est_total_calls < estimated:
            raise ValueError(
                f"plan {self.plan_id}: est_total_calls {self.est_total_calls} is below the sum of "
                f"its steps ({estimated})"
            )
        return self

    def step(self, step_id: str) -> PlanStep:
        """Return the step with ``step_id``.

        Raises:
            KeyError: If no such step exists.
        """
        for candidate in self.steps:
            if candidate.step_id == step_id:
                return candidate
        raise KeyError(f"plan {self.plan_id} has no step {step_id!r}")


class Budgets(MutableAraModel):
    """Run budgets, spent down as the run proceeds (PRD §83, ADR-006/ADR-007).

    Logical calls and physical attempts are counted separately on purpose: a flaky API must not be
    able to consume the research budget through retries (ADR-007).
    """

    max_logical_calls: int = Field(ge=1)
    max_attempts: int = Field(ge=1)
    max_tokens: int = Field(ge=1)
    max_steps: int = Field(default=30, ge=1)
    deadline: datetime | None = None
    logical_calls_used: int = Field(default=0, ge=0)
    attempts_used: int = Field(default=0, ge=0)
    tokens_used: int = Field(default=0, ge=0)
    provider_quota_remaining: dict[str, int] = Field(default_factory=dict)
    degraded: bool = False
    """Set when a budget or breaker forced degradation, which the report must disclose."""

    @field_validator("deadline")
    @classmethod
    def _utc_deadline(cls, value: datetime | None) -> datetime | None:
        """Require an aware UTC timestamp."""
        return None if value is None else _utc(value)

    @model_validator(mode="after")
    def _check_attempt_allowance(self) -> Self:
        """Attempts must allow at least one per logical call, or no call could complete."""
        if self.max_attempts < self.max_logical_calls:
            raise ValueError(
                f"max_attempts {self.max_attempts} is below max_logical_calls "
                f"{self.max_logical_calls}; every logical call needs at least one attempt"
            )
        return self

    @property
    def calls_remaining(self) -> int:
        """Return the logical calls still available."""
        return max(self.max_logical_calls - self.logical_calls_used, 0)

    @property
    def tokens_remaining(self) -> int:
        """Return the token allowance still available."""
        return max(self.max_tokens - self.tokens_used, 0)

    def exhausted(self, now: datetime | None = None) -> bool:
        """Return True when any budget dimension is spent.

        Args:
            now: Current time, injected rather than read from the clock, so the check is testable.
        """
        if self.calls_remaining == 0 or self.tokens_remaining == 0:
            return True
        if self.attempts_used >= self.max_attempts:
            return True
        return bool(self.deadline and now and now >= self.deadline)
