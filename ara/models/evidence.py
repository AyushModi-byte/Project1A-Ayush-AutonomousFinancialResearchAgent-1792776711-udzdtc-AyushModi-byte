"""Evidence and tool-execution records (PRD §32; Blueprint §5, §9).

:class:`Evidence` is the unit every report claim must point at. The rule the whole verification
pipeline rests on is simple: no numeric claim without an evidence id or a calculation id
(Blueprint §10). Everything here exists to make that rule enforceable.

:class:`ToolResult`, :class:`ToolCallRecord` and :class:`AttemptRecord` separate the three things
that tool metrics need to count differently: what a tool returned, how many *logical* calls were
made (AB-1, and the ADR-007 budget), and how many *physical* attempts those took (AB-2).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import (
    AttemptOutcome,
    DocType,
    EvidenceKind,
    ToolStatus,
)
from ara.models.primitives import Period, Provenance, Quantity

__all__ = [
    "AttemptRecord",
    "Evidence",
    "RawDocRef",
    "ToolCallRecord",
    "ToolResult",
]


def _utc(value: datetime) -> datetime:
    """Require an aware UTC timestamp."""
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
    return value.astimezone(UTC)


class Evidence(AraModel):
    """One normalised, sourced observation (PRD §32).

    Args:
        evidence_id: Citation handle, rendered as ``[E12]`` in reports (PRD §45).
        kind: What the record carries.
        entity_id: Ticker or CIK of the entity it is about, used for the cross-company
            contamination filter (PRD §55).
        metric: Canonical metric name for numeric evidence, e.g. ``Revenue``.
        quantity: The figure, with unit, scale and currency.
        text: Supporting text for textual, sentiment or event evidence.
        period: Reporting period the figure belongs to.
        as_of: Date the fact describes, when there is no period.
        filing_date: When the source document was filed, which drives restatement detection.
        source: Provenance.
        extraction_confidence: How sure the extractor is that it read the source correctly. This is
            separate from source reliability, which comes from the tier.
        gaap_basis: ``True`` GAAP, ``False`` non-GAAP, ``None`` not stated. Comparing across bases
            is a definition conflict, not a disagreement (Blueprint §8).
        scope: ``consolidated``, a segment name, or None when not applicable.
        restated: Whether this value is itself a restatement of an earlier figure.
        supersedes: Evidence id this restates.
    """

    evidence_id: str = Field(min_length=2, max_length=32)
    kind: EvidenceKind
    entity_id: str | None = Field(default=None, max_length=32)
    metric: str | None = Field(default=None, max_length=80)
    quantity: Quantity | None = None
    text: str | None = Field(default=None, max_length=8000)
    period: Period | None = None
    as_of: datetime | None = None
    filing_date: datetime | None = None
    source: Provenance
    extraction_confidence: float = Field(ge=0.0, le=1.0)
    gaap_basis: bool | None = None
    scope: str | None = Field(default=None, max_length=120)
    restated: bool = False
    supersedes: str | None = Field(default=None, max_length=32)

    @field_validator("as_of", "filing_date")
    @classmethod
    def _utc_timestamps(cls, value: datetime | None) -> datetime | None:
        """Require aware UTC timestamps."""
        return None if value is None else _utc(value)

    @model_validator(mode="after")
    def _check_payload(self) -> Self:
        """Numeric evidence needs a number, a metric and a period; textual evidence needs text."""
        if self.kind is EvidenceKind.NUMERIC:
            missing = [
                name
                for name, value in (
                    ("quantity", self.quantity),
                    ("metric", self.metric),
                    ("period", self.period),
                )
                if value is None
            ]
            if missing:
                raise ValueError(
                    f"numeric evidence {self.evidence_id} is missing {', '.join(missing)}; "
                    "an unanchored number cannot be verified"
                )
        elif self.text is None:
            raise ValueError(f"{self.kind.value} evidence {self.evidence_id} must carry text")
        if self.restated and self.supersedes is None:
            raise ValueError(
                f"evidence {self.evidence_id} is marked restated but names nothing it supersedes"
            )
        if self.period is None and self.as_of is None:
            raise ValueError(
                f"evidence {self.evidence_id} has neither a period nor an as_of date, so it "
                "cannot be placed in time"
            )
        return self

    @property
    def is_primary(self) -> bool:
        """Return True when this came from a tier-1 regulatory source."""
        return self.source.tier == 1

    @property
    def origin_key(self) -> str:
        """Return the grouping key used by conflict detection: entity, metric, period."""
        period = self.period.fiscal_label if self.period else "no-period"
        return f"{self.entity_id or 'no-entity'}|{self.metric or 'no-metric'}|{period}"


class RawDocRef(AraModel):
    """Pointer to a large payload held outside the state (Blueprint §3 ``gathered_raw``).

    Filing text runs to megabytes. Carrying it in the graph state would blow the checkpoint and the
    LLM context alike, so the state holds a reference and a digest while the bytes live in the blob
    store.
    """

    ref: str = Field(min_length=1, max_length=200)
    path: str = Field(min_length=1, max_length=400)
    content_hash: str = Field(min_length=8, max_length=64)
    byte_size: int = Field(ge=0)
    doc_type: DocType
    stored_at: datetime

    @field_validator("stored_at")
    @classmethod
    def _utc_stored_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _utc(value)


class AttemptRecord(AraModel):
    """One physical attempt at a tool call (Blueprint §12 ``attempt`` span, metric AB-2).

    Args:
        attempt: 1-based attempt number within the logical call.
        tool: Tool actually invoked, which differs from the logical tool once a fallback is used.
        outcome: What happened.
        delay_ms: Backoff slept before this attempt.
        jitter_ms: Jitter component of that delay (ERR-001).
        latency_ms: How long the attempt itself took.
        error_class: Error taxonomy value, when it failed.
        error_kind: Finer kind from ``config/error_policy.yaml`` (P32), when it failed.
        message: Redacted failure description.
    """

    attempt: int = Field(ge=1, le=20)
    tool: str = Field(min_length=1, max_length=64)
    outcome: AttemptOutcome
    delay_ms: int = Field(default=0, ge=0)
    jitter_ms: int = Field(default=0, ge=0)
    latency_ms: int = Field(default=0, ge=0)
    error_class: str | None = Field(default=None, max_length=32)
    error_kind: str | None = Field(default=None, max_length=40)
    message: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def _check_failure_detail(self) -> Self:
        """A failed attempt must say why, and jitter cannot exceed the delay it is part of."""
        if self.outcome is not AttemptOutcome.SUCCESS and self.error_class is None:
            raise ValueError(
                f"attempt {self.attempt} failed as {self.outcome.value} with no error_class"
            )
        if self.jitter_ms > self.delay_ms:
            raise ValueError(
                f"jitter_ms {self.jitter_ms} exceeds delay_ms {self.delay_ms}; jitter is part of "
                "the delay, not additional to it"
            )
        return self


class ToolResult(AraModel):
    """What a tool returned (Blueprint §5).

    Args:
        tool: Logical tool id.
        status: Outcome class.
        data: Normalised payload. Large bodies are referenced via ``raw_refs`` instead.
        provenance: One entry per source consulted.
        raw_refs: References to large payloads in the blob store.
        error: Redacted error description when ``status`` is ``error``.
        attempts: Physical attempts made.
        latency_ms: Wall time for the whole logical call.
        cache_hit: Whether the cache served it, in which case no quota was spent.
        confidence_penalty: Deduction applied downstream because a fallback or stale source was
            used (`config/fallbacks.yaml`).
        served_by: Tool that actually produced the data, when a fallback was used. A same-tool
            variant is ``<tool>:<step>`` (``financial_data_api:sec_xbrl``).
        disclosure: What a reader must be told about how this answer was obtained (the failure, the
            step that served it, what it costs), when a fallback was walked (P34).
        material: True when the substitute is of materially lower quality, so the report section
            it feeds carries a degradation note rather than only a lower confidence (P34).
    """

    tool: str = Field(min_length=1, max_length=64)
    status: ToolStatus
    data: dict[str, Any] = Field(default_factory=dict)
    provenance: tuple[Provenance, ...] = ()
    raw_refs: tuple[str, ...] = ()
    error: str | None = Field(default=None, max_length=500)
    attempts: tuple[AttemptRecord, ...] = ()
    latency_ms: int = Field(default=0, ge=0)
    cache_hit: bool = False
    confidence_penalty: float = Field(default=0.0, ge=0.0, le=1.0)
    served_by: str | None = Field(default=None, max_length=64)
    disclosure: str | None = Field(default=None, max_length=1200)
    material: bool = False

    @model_validator(mode="after")
    def _check_status_agreement(self) -> Self:
        """The status must agree with the payload: no silent empty successes."""
        if self.status is ToolStatus.ERROR:
            if self.error is None:
                raise ValueError(f"{self.tool} reported error status with no error message")
        elif self.status is ToolStatus.OK and not (self.data or self.raw_refs):
            raise ValueError(
                f"{self.tool} reported ok with neither data nor raw_refs; an empty success is a "
                "partial result, not a success"
            )
        if self.status is ToolStatus.FALLBACK:
            if self.served_by is None:
                raise ValueError(f"{self.tool} reported fallback status without naming served_by")
            if self.confidence_penalty <= 0:
                raise ValueError(
                    f"{self.tool} used a fallback but applied no confidence penalty; a fallback "
                    "always costs confidence (Blueprint §9)"
                )
        if self.cache_hit and self.attempts:
            raise ValueError("a cache hit cannot have made network attempts")
        return self

    @property
    def succeeded(self) -> bool:
        """Return True when usable data came back, by whatever route."""
        return self.status in {ToolStatus.OK, ToolStatus.PARTIAL, ToolStatus.FALLBACK}


class ToolCallRecord(AraModel):
    """One logical tool call, as counted by AB-1 and the call budget (ADR-007).

    ``reason`` and ``alternatives_rejected`` are the decision record the radical-transparency
    principle requires (source C5.4): not just which tool ran, but why it beat the others.
    """

    call_id: str = Field(min_length=2, max_length=40)
    step_id: str | None = Field(default=None, max_length=40)
    tool: str = Field(min_length=1, max_length=64)
    args_fingerprint: str = Field(min_length=8, max_length=64)
    args_redacted: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=1, max_length=1000)
    alternatives_rejected: tuple[str, ...] = ()
    expected_output: str | None = Field(default=None, max_length=500)
    result: ToolResult
    started_at: datetime
    cited_in_report: bool = False
    """Set by the reporter. AB-1 counts a call useful only if its result is cited."""

    @field_validator("started_at")
    @classmethod
    def _utc_started_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _utc(value)
