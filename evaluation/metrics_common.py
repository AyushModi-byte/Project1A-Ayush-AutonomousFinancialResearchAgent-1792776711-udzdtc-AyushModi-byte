"""What every automated metric engine shares: results with an audit reference (P39)."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Final

from ara.models.runtime import MetricResult
from evaluation.run_models import RunArtifacts
from evaluation.specs import MetricSpec

__all__ = ["Engine", "gap", "joined", "result"]

Engine = Callable[[MetricSpec, RunArtifacts], MetricResult]

_REF_LIMIT: Final[int] = 200


def joined(label: str, ids: Sequence[str], limit: int = 6) -> str:
    """Return ``label=a,b,c (+n)``: the first ids of a list, so a failure can be found."""
    shown = ",".join(ids[:limit])
    more = f" (+{len(ids) - limit})" if len(ids) > limit else ""
    return f"{label}={shown}{more}" if ids else f"{label}=none"


def result(spec: MetricSpec, value: float, inputs: str) -> MetricResult:
    """A measured ``value`` with the inputs it was computed from (for audit).

    The method is ``auto`` even for an auto+judge metric: this is its automated part, and the judge
    part is delivered in P40 (the runner records that on the outcome).
    """
    return MetricResult(
        metric_id=spec.id,
        value=value,
        unit=spec.unit,
        method="auto",
        inputs_ref=inputs[:_REF_LIMIT],
        judge_model=None,
    )


def gap(spec: MetricSpec, reason: str, inputs: str | None = None) -> MetricResult:
    """No value, with the reason (never a silent 0 or 1)."""
    return MetricResult(
        metric_id=spec.id,
        value=None,
        reason_if_none=reason[:500],
        unit=spec.unit,
        method=spec.kind,
        inputs_ref=None if inputs is None else inputs[:_REF_LIMIT],
    )
