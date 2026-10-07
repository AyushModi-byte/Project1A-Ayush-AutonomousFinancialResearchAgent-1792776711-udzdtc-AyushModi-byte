"""Report AST, claims, verification results and disclosures (PRD §43-45, §54; Blueprint §5, §10).

The report is held as a tree of :class:`ReportSectionNode` carrying :class:`Claim` objects, not as a
markdown string, because the verifier has to reason about individual claims: find the numbers, map
each to its evidence, and remove the ones that fail. Markdown is rendered from the tree at the end,
once every claim has a verdict.

:class:`Claim` enforces the rule from Blueprint §10: no numeric claim without an evidence id or a
calculation id.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import ClaimKind, CoverageState, ReportSection, Verdict
from ara.models.primitives import Period, Quantity
from ara.models.report_blocks import Block

__all__ = [
    "Citation",
    "Claim",
    "DegradationNote",
    "ReportDoc",
    "ReportSectionNode",
    "VerifChecks",
    "VerifResult",
]


class Claim(AraModel):
    """One tagged statement in the report (Blueprint §5, CLAUDE.md §0.8).

    Args:
        claim_id: Identity, referenced by verification results.
        text: The sentence as it will appear.
        kind: FACT, CALCULATION, INTERPRETATION or UNCERTAINTY.
        numeric: The figure, when the claim asserts one.
        metric: Canonical metric name for a numeric claim.
        entity_id: Entity the claim is about, for the contamination check.
        period: Period the claim refers to.
        evidence_ids: Supporting evidence.
        calc_ids: Supporting calculation records.
        section: Report section the claim belongs to.
        confidence: Propagated confidence (Blueprint §8 step 5).
    """

    claim_id: str = Field(min_length=2, max_length=40)
    text: str = Field(min_length=1, max_length=4000)
    kind: ClaimKind
    numeric: Quantity | None = None
    metric: str | None = Field(default=None, max_length=80)
    entity_id: str | None = Field(default=None, max_length=32)
    period: Period | None = None
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()
    section: ReportSection
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _check_grounding(self) -> Self:
        """Enforce Blueprint §10: a numeric claim must be traceable to evidence or a calculation."""
        if self.numeric is not None and not (self.evidence_ids or self.calc_ids):
            raise ValueError(
                f"claim {self.claim_id} states a number with no evidence_ids and no calc_ids; "
                "an untraceable number is a hallucination by definition (FA-5)"
            )
        if self.kind is ClaimKind.CALCULATION and not self.calc_ids:
            raise ValueError(
                f"claim {self.claim_id} is tagged CALCULATION but names no calculation record"
            )
        if self.kind is ClaimKind.FACT and not self.evidence_ids:
            raise ValueError(
                f"claim {self.claim_id} is tagged FACT but names no evidence; an unsourced "
                "assertion is at best an INTERPRETATION"
            )
        if self.kind is ClaimKind.UNCERTAINTY and self.numeric is not None:
            raise ValueError(
                f"claim {self.claim_id} is tagged UNCERTAINTY but asserts a figure; state the gap "
                "instead of a number"
            )
        return self

    @property
    def is_grounded(self) -> bool:
        """Return True when the claim names at least one source."""
        return bool(self.evidence_ids or self.calc_ids)


class VerifChecks(AraModel):
    """Outcome of each deterministic check in the pipeline (Blueprint §10).

    ``None`` means the check did not apply - a qualitative claim has no numeric check to run - which
    is different from ``False``, meaning it ran and failed.
    """

    numeric: bool | None = None
    citation: bool | None = None
    temporal: bool | None = None
    entity: bool | None = None
    contradiction: bool | None = None

    @property
    def any_failed(self) -> bool:
        """Return True when at least one applicable check failed."""
        return any(result is False for result in self.model_dump().values())

    @property
    def applied(self) -> tuple[str, ...]:
        """Return the names of the checks that actually ran."""
        return tuple(name for name, result in self.model_dump().items() if result is not None)


class VerifResult(AraModel):
    """Verdict for one claim (Blueprint §5, §10).

    Deterministic checks run first and an LLM entailment judgement never overrides a numeric
    mismatch (ADR-008), which is why a ``VERIFIED`` verdict with a failed check is rejected here.
    """

    claim_id: str = Field(min_length=2, max_length=40)
    verdict: Verdict
    checks: VerifChecks = Field(default_factory=VerifChecks)
    confidence: float = Field(ge=0.0, le=1.0)
    note: str | None = Field(default=None, max_length=1000)
    corrected_text: str | None = Field(default=None, max_length=4000)
    attempt: int = Field(default=1, ge=1, le=3)
    """Correction loop iteration. Blueprint §10 caps the loop at two corrections."""

    @model_validator(mode="after")
    def _check_verdict_agreement(self) -> Self:
        """The verdict must be consistent with the checks and carry what it implies."""
        if self.verdict is Verdict.VERIFIED and self.checks.any_failed:
            raise ValueError(
                f"claim {self.claim_id} cannot be verified while a deterministic check failed "
                "(ADR-008: deterministic checks are not overridable)"
            )
        if self.verdict is Verdict.CORRECTED and self.corrected_text is None:
            raise ValueError(f"claim {self.claim_id} is marked corrected but carries no new text")
        needs_note = self.verdict in {Verdict.REMOVED, Verdict.DOWNGRADED, Verdict.UNVERIFIABLE}
        if needs_note and self.note is None:
            raise ValueError(
                f"claim {self.claim_id}: verdict {self.verdict.value} must explain itself, "
                "because it becomes a disclosure in the report"
            )
        return self


class Citation(AraModel):
    """A bibliography entry (PRD §45).

    ``retrieved_at`` is what makes a citation checkable: the verifier confirms the source was
    actually fetched during this run, which is how invented citations are caught (FA-2).
    """

    marker: str = Field(min_length=2, max_length=16)
    """Inline marker, e.g. ``[E12]``."""
    evidence_id: str = Field(min_length=2, max_length=32)
    source_type: str = Field(min_length=1, max_length=60)
    title: str | None = Field(default=None, max_length=400)
    url: str | None = None
    accession: str | None = Field(default=None, max_length=32)
    published_at: datetime | None = None
    retrieved_at: datetime
    tier: int = Field(ge=1, le=5)

    @field_validator("published_at", "retrieved_at")
    @classmethod
    def _utc_timestamps(cls, value: datetime | None) -> datetime | None:
        """Require aware UTC timestamps."""
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _check_locatable(self) -> Self:
        """A citation nobody can follow is not a citation."""
        if not (self.url or self.accession):
            raise ValueError(f"citation {self.marker} has neither a url nor an accession number")
        return self


class DegradationNote(AraModel):
    """A disclosed gap (PRD §54, Blueprint §9).

    The four fields are the ones the source document's graceful-degradation protocol requires:
    which section is affected, why, what was tried, and what the user can do about it.
    """

    section: ReportSection
    cause: str = Field(min_length=1, max_length=500)
    tried: tuple[str, ...] = Field(min_length=1)
    impact: str = Field(min_length=1, max_length=1000)
    user_suggestion: str = Field(min_length=1, max_length=1000)
    confidence_delta: float = Field(default=0.0, le=0.0, ge=-1.0)
    """Confidence deduction applied, never positive."""


class ReportSectionNode(AraModel):
    """One section of the report tree."""

    section: ReportSection
    heading: str = Field(min_length=1, max_length=200)
    claim_ids: tuple[str, ...] = ()
    body_markdown: str = Field(default="", max_length=60000)
    coverage: CoverageState = CoverageState.COMPLETE
    tables: tuple[str, ...] = ()
    chart_paths: tuple[str, ...] = ()
    blocks: tuple[Block, ...] = ()
    """Structured content (P17); the renderer produces ``body_markdown`` from it."""

    @model_validator(mode="after")
    def _check_completeness(self) -> Self:
        """A section claiming completeness must have something in it."""
        if self.coverage is CoverageState.COMPLETE and not (
            self.claim_ids or self.body_markdown or self.tables or self.blocks
        ):
            raise ValueError(
                f"section {self.section.value} is marked complete but is empty; use PARTIAL or "
                "DISCLOSED_GAP instead"
            )
        return self


class ReportDoc(AraModel):
    """The report as a tree, before or after rendering (Blueprint §3, §5).

    ``version`` increments on each correction loop so the draft, the corrected draft and the final
    document are distinguishable in the trace.
    """

    report_id: str = Field(min_length=2, max_length=40)
    title: str = Field(min_length=1, max_length=300)
    version: int = Field(default=1, ge=1)
    sections: tuple[ReportSectionNode, ...] = Field(min_length=1)
    citations: tuple[Citation, ...] = ()
    disclaimer: str = Field(min_length=1, max_length=1000)
    """Required on every report: research output, not investment advice (PRD §81)."""
    markdown: str | None = Field(default=None, max_length=400000)
    generated_at: datetime

    @field_validator("generated_at")
    @classmethod
    def _utc_generated_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        if value.tzinfo is None:
            raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _check_sections_unique(self) -> Self:
        """A section must appear once, or claims cannot be placed unambiguously."""
        seen = [node.section for node in self.sections]
        if len(set(seen)) != len(seen):
            raise ValueError(f"report {self.report_id} repeats a section")
        return self

    @property
    def claim_ids(self) -> tuple[str, ...]:
        """Return every claim id referenced, in section order."""
        return tuple(claim_id for node in self.sections for claim_id in node.claim_ids)
