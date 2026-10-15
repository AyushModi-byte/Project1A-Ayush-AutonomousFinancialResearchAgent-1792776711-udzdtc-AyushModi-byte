"""Run-time bookkeeping models: errors, metric results and per-node accounting.

PRD §46, §58, §62; Blueprint §3, §9. :class:`ErrorRecord` is what AB-2 (error recovery rate) counts,
so it has to record not only that something failed but whether and how it recovered.

:class:`MetricResult` carries ``reason_if_none`` because a metric that could not be computed must
say why rather than report zero: a missing measurement and a measurement of nothing are different
findings, and conflating them would overstate quality.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import ErrorClass, MetricID

__all__ = ["ErrorRecord", "MetricResult", "NodeLatency"]


def _utc(value: datetime) -> datetime:
    """Require an aware UTC timestamp."""
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
    return value.astimezone(UTC)


class ErrorRecord(AraModel):
    """One classified error and its recovery (Blueprint §9, metric AB-2).

    Args:
        error_id: Identity.
        error_class: Taxonomy value from PRD §46, which decides whether a retry is attempted.
        error_kind: The finer kind from ``config/error_policy.yaml`` (one per Blueprint §9
            row), which decides the recovery; ``None`` for a record made before P32.
        exception_type: Class name of the exception raised, e.g. ``LLMRateLimitError``.
        message: **Redacted** description. The logging filter runs over this too, but a secret
            should never reach it in the first place.
        component: Where it happened, e.g. ``tool_runner`` or ``agent.llm.groq``.
        tool: Tool involved, when there was one.
        occurred_at: When.
        recovered: Whether the run continued with usable data.
        recovery_method: How, e.g. ``retry``, ``fallback:sec_edgar``, ``memory``, ``degraded``.
        attempts: Physical attempts spent on it.
        disclosed: Whether this error surfaces in the report, which Blueprint §9 requires for
            fallbacks and degradation.
        trace_span_id: Span that recorded it, so the trace and the error list can be joined.
    """

    error_id: str = Field(min_length=2, max_length=40)
    error_class: ErrorClass
    error_kind: str | None = Field(default=None, max_length=40)
    exception_type: str = Field(min_length=1, max_length=80)
    message: str = Field(min_length=1, max_length=1000)
    component: str = Field(min_length=1, max_length=80)
    tool: str | None = Field(default=None, max_length=64)
    occurred_at: datetime
    recovered: bool = False
    recovery_method: str | None = Field(default=None, max_length=120)
    attempts: int = Field(default=1, ge=0)
    disclosed: bool = False
    trace_span_id: str | None = Field(default=None, max_length=40)

    @field_validator("occurred_at")
    @classmethod
    def _utc_occurred_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _utc(value)

    @model_validator(mode="after")
    def _check_recovery(self) -> Self:
        """A recovery must name its method; an unrecovered error must be disclosed."""
        if self.recovered and not self.recovery_method:
            raise ValueError(
                f"error {self.error_id} is marked recovered but names no recovery_method; AB-2 "
                "counts methods, not optimism"
            )
        if not self.recovered and not self.disclosed:
            raise ValueError(
                f"error {self.error_id} was not recovered and is not disclosed; an undisclosed "
                "unrecovered error is a silent gap (PRD §54)"
            )
        return self

    @property
    def retryable(self) -> bool:
        """Return True when the retry policy may act on this class (PRD §47)."""
        return self.error_class is ErrorClass.TRANSIENT


class MetricResult(AraModel):
    """One evaluation metric outcome (Blueprint §5, PRD §62).

    Args:
        metric_id: Which metric.
        value: The measurement, or ``None`` when it could not be computed.
        reason_if_none: Required when ``value`` is ``None``.
        unit: What the value is in, e.g. ``ratio``, ``percent``, ``count``, ``seconds``.
        method: ``auto``, ``judge`` or ``auto+judge``, matching PRD §62's Kind column.
        inputs_ref: Pointer to the inputs used, so the number can be recomputed.
        target: The target from PRD §62, as text, for the dashboard to show alongside.
        met_target: Whether the target was met, when that is determinable.
        judge_model: Model used when a judge produced the value, so bias is auditable (R8).
        samples: Number of judge samples taken; Blueprint §11 asks for median of three.
    """

    metric_id: MetricID
    value: float | None = None
    reason_if_none: str | None = Field(default=None, max_length=500)
    unit: str = Field(default="ratio", max_length=24)
    method: str = Field(pattern="^(auto|judge|auto\\+judge)$")
    inputs_ref: str | None = Field(default=None, max_length=200)
    target: str | None = Field(default=None, max_length=80)
    met_target: bool | None = None
    judge_model: str | None = Field(default=None, max_length=80)
    samples: int = Field(default=1, ge=1, le=9)

    @model_validator(mode="after")
    def _check_value_reason(self) -> Self:
        """A missing value must be explained, and a judged value must name its judge."""
        if self.value is None and not self.reason_if_none:
            raise ValueError(
                f"metric {self.metric_id.value} has no value and no reason; report the gap, not a "
                "silent zero"
            )
        if self.value is not None and self.reason_if_none:
            raise ValueError(
                f"metric {self.metric_id.value} carries both a value and a reason_if_none"
            )
        if self.method != "auto" and self.value is not None and not self.judge_model:
            raise ValueError(
                f"metric {self.metric_id.value} was judged but names no judge_model; judge "
                "attribution is required for bias calibration (Blueprint §11)"
            )
        if self.value is None and self.met_target is not None:
            raise ValueError(
                f"metric {self.metric_id.value} has no value, so met_target cannot be determined"
            )
        return self


class NodeLatency(AraModel):
    """Wall time spent in one graph node (Blueprint §3 ``latency``, metric AB-5)."""

    node: str = Field(min_length=1, max_length=80)
    latency_ms: int = Field(ge=0)
    invocations: int = Field(default=1, ge=1)

    @property
    def mean_ms(self) -> float:
        """Return the mean latency per invocation."""
        return self.latency_ms / self.invocations

    def merged_with(self, other: NodeLatency) -> NodeLatency:
        """Return the sum of two records for the same node.

        Raises:
            ValueError: If the records describe different nodes.
        """
        if self.node != other.node:
            raise ValueError(f"cannot merge latency for {self.node!r} with {other.node!r}")
        return NodeLatency(
            node=self.node,
            latency_ms=self.latency_ms + other.latency_ms,
            invocations=self.invocations + other.invocations,
        )
