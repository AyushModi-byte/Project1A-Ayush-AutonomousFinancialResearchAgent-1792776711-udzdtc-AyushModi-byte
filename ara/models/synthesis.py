"""Synthesis outputs: conflicts, resolutions, triangulation, insights, threads, calculations.

PRD §33, §38-42; Blueprint §8. The models encode the two rules that matter most in this layer:

* A conflict is only resolved once the *cause* is named. ``RANGE_REPORTED`` exists so that
  "the sources disagree and here is why" is a representable outcome, and there is deliberately no
  way to express an average of conflicting financial values (Blueprint §8 step 4).
* A calculation carries its formula, inputs and intermediate steps, because the LLM never does
  arithmetic (PRD §42) and a derived number has to be re-checkable by the verifier.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Self

from pydantic import Field, model_validator

from ara.models.base import AraModel
from ara.models.enums import (
    RECONCILABLE_CAUSES,
    CalcType,
    ClaimKind,
    ConflictCause,
    ConflictKind,
    InsightKind,
    ResolutionMethod,
    TriangulationOutcome,
)
from ara.models.primitives import Period, Quantity

__all__ = [
    "CalcRecord",
    "CalcStep",
    "Conflict",
    "Insight",
    "InsightPremise",
    "Resolution",
    "Thread",
    "ThreadNode",
    "Triangulation",
]


class Conflict(AraModel):
    """Two or more evidence records disagreeing about the same thing (PRD §35).

    The grouping key is (entity, metric, period) after normalisation, so a difference in units or
    period labelling is not a conflict — it is a normalisation failure, caught earlier.
    """

    conflict_id: str = Field(min_length=2, max_length=40)
    entity_id: str = Field(min_length=1, max_length=32)
    metric: str = Field(min_length=1, max_length=80)
    kind: ConflictKind = ConflictKind.QUANTITATIVE
    period: Period | None = None
    """Required for a quantitative conflict; a stance conflict has a topic and a time window."""
    topic: str | None = Field(default=None, max_length=120)
    """What a stance conflict is about, e.g. ``overall`` sentiment or a metric's outlook."""
    members: tuple[str, ...] = Field(min_length=2)
    """Evidence ids in disagreement; fewer than two is not a conflict."""
    cause_candidates: tuple[ConflictCause, ...] = ()
    detected_by: str = Field(min_length=1, max_length=60)
    max_relative_difference: Decimal | None = None
    tolerance_applied: Decimal | None = None
    flagged: bool = False
    """True when the difference exceeds the cross-source flag threshold (PRD §35: 5%)."""
    notes: tuple[str, ...] = ()
    """The signals behind the cause candidates, in plain words, for the resolution and the audit."""

    @model_validator(mode="after")
    def _check_members(self) -> Self:
        """Members must be distinct, and a quantitative conflict must say which period."""
        if len(set(self.members)) != len(self.members):
            raise ValueError(f"conflict {self.conflict_id} lists a duplicate evidence id")
        if self.kind is ConflictKind.QUANTITATIVE and self.period is None:
            raise ValueError(f"quantitative conflict {self.conflict_id} must name its period")
        if self.kind is ConflictKind.STANCE and self.topic is None:
            raise ValueError(f"stance conflict {self.conflict_id} must name its topic")
        return self


class Resolution(AraModel):
    """How a conflict was settled (PRD §38).

    Args:
        conflict_id: Conflict this resolves.
        method: Rule that decided it.
        cause: Diagnosed cause.
        chosen_evidence: Evidence ids reported. More than one when a range is reported or scopes
            were separated.
        rejected_evidence: Evidence ids set aside.
        superseded_evidence: Evidence ids marked superseded by a restatement.
        rationale: Why, in prose, for the audit trail.
        residual_uncertainty: What remains unresolved after the rule was applied.
        disclosure_text: Sentence rendered into "Cross-Source Findings" and Data Limitations. A
            resolved conflict is always disclosed (Blueprint §8 step 6).
        confidence: Confidence in the chosen value after the resolution.
    """

    conflict_id: str = Field(min_length=2, max_length=40)
    method: ResolutionMethod
    cause: ConflictCause
    chosen_evidence: tuple[str, ...] = ()
    rejected_evidence: tuple[str, ...] = ()
    superseded_evidence: tuple[str, ...] = ()
    rationale: str = Field(min_length=1, max_length=2000)
    residual_uncertainty: str | None = Field(default=None, max_length=1000)
    disclosure_text: str = Field(min_length=1, max_length=2000)
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_method_agreement(self) -> Self:
        """The method must be consistent with the cause and with what was chosen."""
        if self.method is ResolutionMethod.RANGE_REPORTED:
            if len(self.chosen_evidence) < 2:
                raise ValueError(
                    f"{self.conflict_id}: a reported range needs at least two chosen values"
                )
        elif self.method is ResolutionMethod.SCOPE_SEPARATED:
            if len(self.chosen_evidence) < 2:
                raise ValueError(
                    f"{self.conflict_id}: separating scopes keeps both values, so at least two "
                    "must be chosen"
                )
        elif self.method is ResolutionMethod.UNRESOLVED:
            if self.residual_uncertainty is None:
                raise ValueError(
                    f"{self.conflict_id}: an unresolved conflict must state its residual "
                    "uncertainty"
                )
        elif not self.chosen_evidence:
            raise ValueError(f"{self.conflict_id}: method {self.method.value} chose no evidence")

        if self.method is ResolutionMethod.RESTATEMENT_LATEST and not self.superseded_evidence:
            raise ValueError(
                f"{self.conflict_id}: a restatement resolution must name the superseded evidence"
            )
        if self.method is ResolutionMethod.HIGHEST_TIER and self.cause in RECONCILABLE_CAUSES:
            raise ValueError(
                f"{self.conflict_id}: cause {self.cause.value!r} is reconcilable, so the tier rule "
                "must not be reached (PRD §38 applies it only after the earlier checks)"
            )
        overlap = set(self.chosen_evidence) & set(self.rejected_evidence)
        if overlap:
            raise ValueError(
                f"{self.conflict_id}: evidence both chosen and rejected: {sorted(overlap)}"
            )
        return self


class Triangulation(AraModel):
    """Independent corroboration of one figure (PRD §39).

    ``independent_origins`` counts *originating datasets*, not sources: two aggregators mirroring
    the same upstream feed corroborate nothing, which is why independence is defined by origin
    (`config/source_origins.yaml`).
    """

    triangulation_id: str = Field(min_length=2, max_length=40)
    entity_id: str = Field(min_length=1, max_length=32)
    metric: str = Field(min_length=1, max_length=80)
    period: Period
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    independent_origins: int = Field(ge=1)
    agreeing_count: int = Field(ge=0)
    tolerance: Decimal
    agreed: bool
    single_source: bool = False
    confidence_cap: float | None = Field(default=None, ge=0.0, le=1.0)
    note: str | None = Field(default=None, max_length=1000)
    low: Decimal | None = None
    high: Decimal | None = None
    """Smallest and largest canonical value held, set for a RANGE (never an average)."""

    @model_validator(mode="after")
    def _check_counts(self) -> Self:
        """Agreement counts and the single-source flag must match the evidence actually held."""
        if self.agreeing_count > len(self.evidence_ids):
            raise ValueError(
                f"{self.triangulation_id}: {self.agreeing_count} agreeing exceeds "
                f"{len(self.evidence_ids)} evidence records"
            )
        if self.independent_origins > len(self.evidence_ids):
            raise ValueError(
                f"{self.triangulation_id}: more independent origins than evidence records"
            )
        expected_single = self.independent_origins < 2
        if expected_single != self.single_source:
            raise ValueError(
                f"{self.triangulation_id}: single_source={self.single_source} contradicts "
                f"independent_origins={self.independent_origins}"
            )
        if self.single_source and self.confidence_cap is None:
            raise ValueError(
                f"{self.triangulation_id}: a single-source figure must carry a confidence cap "
                "(PRD §39)"
            )
        if self.agreed and self.agreeing_count < 2:
            raise ValueError(
                f"{self.triangulation_id}: agreement requires at least two agreeing sources"
            )
        if self.outcome is TriangulationOutcome.RANGE and (self.low is None or self.high is None):
            raise ValueError(f"{self.triangulation_id}: a reported range needs its low and high")
        return self

    @property
    def outcome(self) -> TriangulationOutcome:
        """HIGH, RANGE or SINGLE_SOURCE, always consistent with the counts."""
        if self.single_source:
            return TriangulationOutcome.SINGLE_SOURCE
        return TriangulationOutcome.HIGH if self.agreed else TriangulationOutcome.RANGE


class InsightPremise(AraModel):
    """One thing an insight takes as given, with the records that show it (PRD §40, AD-1).

    An interpretation is only as good as its premises; listing them, each resolvable to evidence or
    a calculation, is what lets a reader (and the verifier) check the step from facts to inference.
    """

    text: str = Field(min_length=1, max_length=600)
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _check_grounded(self) -> Self:
        """A premise that points at nothing is an assertion, not a premise."""
        if not self.evidence_ids and not self.calc_ids:
            raise ValueError(f"premise {self.text[:40]!r} names no evidence or calculation")
        return self


class Insight(AraModel):
    """A non-obvious observation that goes beyond restating a retrieved fact (AD-1, PRD §40).

    Every insight names the evidence it rests on. An observation with no evidence links is an
    opinion, and the verifier removes it.
    """

    insight_id: str = Field(min_length=2, max_length=40)
    kind: InsightKind
    statement: str = Field(min_length=1, max_length=2000)
    evidence_ids: tuple[str, ...] = Field(min_length=1)
    calc_ids: tuple[str, ...] = ()
    entity_ids: tuple[str, ...] = ()
    confidence: float = Field(ge=0.0, le=1.0)
    counter_evidence_ids: tuple[str, ...] = ()
    """Evidence that argues against the insight. Recorded, not hidden."""
    label: ClaimKind = ClaimKind.INTERPRETATION
    """The statement tag (CLAUDE.md §0.8): an insight is an inference, never a FACT."""
    premises: tuple[InsightPremise, ...] = ()
    """What the inference takes as given; required for an INTERPRETATION."""
    rule: str | None = Field(default=None, max_length=60)
    """The generation rule that produced it, for the audit trail."""

    @model_validator(mode="after")
    def _check_cross_source(self) -> Self:
        """A cross-source synthesis must actually span more than one piece of evidence."""
        if self.kind is InsightKind.CROSS_SOURCE_SYNTHESIS and len(self.evidence_ids) < 2:
            raise ValueError(
                f"insight {self.insight_id} claims cross-source synthesis from a single "
                "evidence record"
            )
        return self

    @model_validator(mode="after")
    def _check_premises(self) -> Self:
        """An interpretation lists its premises (P30, PRD §40)."""
        if self.label is ClaimKind.INTERPRETATION and not self.premises:
            raise ValueError(
                f"insight {self.insight_id} is an interpretation and lists no premises"
            )
        return self


class ThreadNode(AraModel):
    """One beat in a narrative thread."""

    label: str = Field(min_length=1, max_length=200)
    period: Period | None = None
    evidence_ids: tuple[str, ...] = Field(min_length=1)


class Thread(AraModel):
    """A story arc assembled across sources and time (PRD §41, Blueprint §8).

    ``single_source`` marks a thread that rests on one source type, which Blueprint §8 requires be
    labelled rather than presented as corroborated narrative.
    """

    thread_id: str = Field(min_length=2, max_length=40)
    theme: str = Field(min_length=1, max_length=200)
    thesis: str = Field(min_length=1, max_length=2000)
    nodes: tuple[ThreadNode, ...] = Field(min_length=1)
    source_types: tuple[str, ...] = Field(min_length=1)
    single_source: bool = False
    counter_evidence_ids: tuple[str, ...] = ()
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_single_source_flag(self) -> Self:
        """The flag must agree with the source types actually spanned."""
        expected = len(set(self.source_types)) < 2
        if expected != self.single_source:
            raise ValueError(
                f"thread {self.thread_id}: single_source={self.single_source} contradicts "
                f"{len(set(self.source_types))} distinct source types"
            )
        return self


class CalcStep(AraModel):
    """One intermediate step of a calculation, so the arithmetic can be followed."""

    description: str = Field(min_length=1, max_length=300)
    expression: str = Field(min_length=1, max_length=300)
    value: Decimal


class CalcRecord(AraModel):
    """A deterministic calculation and everything needed to re-check it (PRD §42, AD-3).

    Args:
        calc_id: Citation handle, referenced by claims alongside evidence ids.
        calc_type: Operation performed.
        inputs: Named inputs, each a validated :class:`~ara.models.primitives.Quantity`.
        input_evidence_ids: Evidence the inputs came from. A calculation on unsourced inputs is not
            verifiable, so at least one is required.
        formula: Human-readable formula, e.g. ``(end / start) ** (1 / years) - 1``.
        steps: Intermediate values.
        result: The outcome, with its own unit and scale.
        warnings: Conditions the caller should know about, e.g. a negative base for CAGR.
        assumptions: Stated assumptions, required for scenario work (CLAUDE.md §0.7).
        input_evidence: Which evidence id each named input came from, so every operand is
            traceable individually rather than only as a set.
        version: Calculation-engine version that produced the record; a formula change bumps it.
    """

    calc_id: str = Field(min_length=2, max_length=40)
    calc_type: CalcType
    inputs: dict[str, Quantity] = Field(min_length=1)
    input_evidence_ids: tuple[str, ...] = Field(min_length=1)
    formula: str = Field(min_length=1, max_length=500)
    steps: tuple[CalcStep, ...] = ()
    result: Quantity
    warnings: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    input_evidence: dict[str, str] = Field(default_factory=dict)
    version: str = Field(default="1.0.0", min_length=1, max_length=20)
    entity_id: str | None = Field(default=None, max_length=32)
    period: Period | None = None

    @model_validator(mode="after")
    def _check_scenario_assumptions(self) -> Self:
        """A DCF without stated assumptions is a prediction dressed as a calculation."""
        if self.calc_type is CalcType.DCF and not self.assumptions:
            raise ValueError(
                f"calculation {self.calc_id}: a DCF must state its assumptions "
                "(CLAUDE.md §0.7 forbids unlabelled projections)"
            )
        return self
