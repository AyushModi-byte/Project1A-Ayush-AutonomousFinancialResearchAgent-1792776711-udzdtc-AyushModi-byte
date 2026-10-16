"""Records of the verification pipeline (P31; Blueprint §10).

:class:`Issue` is one finding about one claim: which check raised it, how serious it is under
``config/verification.yaml`` and, for a correctable finding, the :class:`Fix` that repairs it from
the evidence. :class:`ClaimFix` is the repair applied to a claim during the correction loop, and
:class:`VerificationAppendix` is the data the report's verification section renders.

Nothing here decides anything; the checks create issues and the pipeline reads them.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import Field

from ara.models.base import AraModel
from ara.models.enums import ClaimKind, Verdict
from ara.models.primitives import Period, Quantity

__all__ = [
    "Check",
    "ClaimFix",
    "ClaimOutcome",
    "Fix",
    "Issue",
    "IssueCode",
    "PendingFix",
    "Severity",
    "TextEdit",
    "VerificationAppendix",
]


class Check(StrEnum):
    """The stage of the pipeline that raised a finding."""

    POLICY = "policy"
    GAP = "gap"
    NUMERIC = "numeric"
    CITATION = "citation"
    TEMPORAL = "temporal"
    ENTITY = "entity"
    CONTRADICTION = "contradiction"
    SUPPORT = "support"


class Severity(StrEnum):
    """What a finding does to the claim."""

    BLOCK = "block"
    """The claim is removed at once; there is nothing to repair."""
    FIX = "fix"
    """Corrected from the evidence when that is unambiguous, otherwise removed."""
    DOWNGRADE = "downgrade"
    """Kept with lower confidence and a disclosure."""


class IssueCode(StrEnum):
    """Every finding the pipeline can raise."""

    GAP_SECTION = "gap_section"
    POLICY_RECOMMENDATION = "policy_recommendation"
    POLICY_PREDICTION = "policy_prediction"
    UNMAPPED = "unmapped"
    EVIDENCE_MISSING = "evidence_missing"
    CALC_MISSING = "calc_missing"
    CITATION_PROVENANCE = "citation_provenance"
    SNIPPET_MISMATCH = "snippet_mismatch"
    LINK_UNREACHABLE = "link_unreachable"
    NUMBER_MISMATCH = "number_mismatch"
    SCALE_SLIP = "scale_slip"
    UNIT_MISMATCH = "unit_mismatch"
    SIGN_MISMATCH = "sign_mismatch"
    UNGROUNDED_NUMBER = "ungrounded_number"
    RECOMPUTE_MISMATCH = "recompute_mismatch"
    RECOMPUTE_UNAVAILABLE = "recompute_unavailable"
    PERIOD_MISMATCH = "period_mismatch"
    PERIOD_UNSTATED = "period_unstated"
    PERIOD_MIXING = "period_mixing"
    ENTITY_MISMATCH = "entity_mismatch"
    ENTITY_UNKNOWN = "entity_unknown"
    ENTITY_CONTAMINATION = "entity_contamination"
    CONTRADICTION_REPORT = "contradiction_report"
    CONTRADICTION_EVIDENCE = "contradiction_evidence"
    PRINCIPLE = "principle"
    SINGLE_SOURCE = "single_source"
    ENTAIL_CONTRADICTS = "entail_contradicts"
    ENTAIL_UNSUPPORTED = "entail_unsupported"
    NOT_CHECKED = "not_checked"
    INTERPRETATION_NO_PREMISE = "interpretation_no_premise"


class TextEdit(AraModel):
    """Replace ``old`` by ``new`` in the claim's text (first occurrence)."""

    old: str = Field(min_length=1, max_length=300)
    new: str = Field(max_length=300)


class Fix(AraModel):
    """A repair derived from the evidence; every part is optional."""

    edits: tuple[TextEdit, ...] = ()
    drop_evidence: tuple[str, ...] = ()
    drop_calcs: tuple[str, ...] = ()
    numeric: Quantity | None = None
    period: Period | None = None


class Issue(AraModel):
    """One finding about one claim."""

    code: IssueCode
    check: Check
    severity: Severity
    message: str = Field(min_length=1, max_length=600)
    evidence_ids: tuple[str, ...] = ()
    fix: Fix | None = None


class PendingFix(AraModel):
    """A repair the verifier proposes and the corrector applies."""

    fix: Fix
    codes: tuple[IssueCode, ...] = ()
    text: str = Field(min_length=1, max_length=4000)
    """The claim's text when the repair was proposed."""


class ClaimFix(AraModel):
    """The repair applied to a claim during the correction loop, kept for the appendix."""

    claim_id: str = Field(min_length=2, max_length=40)
    original_text: str = Field(min_length=1, max_length=4000)
    fixes: tuple[Fix, ...] = Field(min_length=1)
    """Applied in order: each later repair is relative to the claim the earlier ones produced."""
    codes: tuple[IssueCode, ...] = ()
    attempts: int = Field(ge=1, le=3)


class ClaimOutcome(AraModel):
    """The final disposition of one claim, as the appendix shows it."""

    claim_id: str = Field(min_length=2, max_length=40)
    kind: ClaimKind
    verdict: Verdict
    codes: tuple[IssueCode, ...] = ()
    note: str | None = Field(default=None, max_length=1000)
    original_text: str | None = Field(default=None, max_length=4000)
    final_text: str | None = Field(default=None, max_length=4000)
    confidence: float = Field(ge=0.0, le=1.0)


class VerificationAppendix(AraModel):
    """Verification data for the report's "Confidence & Verification Notes" section (PRD §44)."""

    attempts: int = Field(ge=0)
    max_corrections: int = Field(ge=0)
    total: int = Field(ge=0)
    verified: int = Field(ge=0)
    corrected: int = Field(ge=0)
    downgraded: int = Field(ge=0)
    unverifiable: int = Field(ge=0)
    removed: int = Field(ge=0)
    failures_by_check: dict[str, int] = Field(default_factory=dict)
    outcomes: tuple[ClaimOutcome, ...] = ()
    report_issues: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    entailment: str = Field(default="unavailable", pattern=r"^(used|unavailable)$")
