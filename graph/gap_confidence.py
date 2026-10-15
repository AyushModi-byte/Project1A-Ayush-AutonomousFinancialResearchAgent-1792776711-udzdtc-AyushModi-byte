"""Which report sections rest on weak evidence (P26; PRD §57).

There are no ``Evidence`` records yet (the normalizer is P27), so the link from evidence to a
template section is the one the plan itself declares: a step's ``target_sections``, and the tool
calls that step made. A call is *low-confidence* when its result carries a confidence penalty (a
fallback or stale source, ``config/fallbacks.yaml``) or was served by a different tool than the
one asked. A section is low-confidence when every call that produced it was (``low_share``). This
is read from the calls as they were recorded; nothing is estimated.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ara.models.enums import StepStatus
from ara.models.evidence import ToolCallRecord
from ara.models.planning import ResearchPlan
from graph.gap_config import ConfidenceConfig

__all__ = ["call_is_weak", "evidence_by_section", "low_confidence_sections"]

_USABLE = (StepStatus.DONE, StepStatus.SATISFIED_BY_MEMORY)


def call_is_weak(call: ToolCallRecord, config: ConfidenceConfig) -> str | None:
    """Return why a successful call's result is weak evidence, or ``None``."""
    result = call.result
    if result.material:
        return (result.disclosure or f"{call.tool} was answered by {result.served_by}")[:300]
    if result.confidence_penalty >= config.penalty_floor > 0:
        return f"{call.tool} answered with a confidence penalty of {result.confidence_penalty:.2f}"
    if result.served_by and result.served_by.split(":")[0] != call.tool:
        return f"{call.tool} was answered by the fallback {result.served_by}"
    return None


def evidence_by_section(
    plan: ResearchPlan | None,
    calls: Sequence[ToolCallRecord],
    status: Mapping[str, StepStatus],
) -> dict[str, tuple[ToolCallRecord, ...]]:
    """Map each section to the successful calls of the finished steps that target it."""
    if plan is None:
        return {}
    by_step: dict[str, list[ToolCallRecord]] = {}
    for call in calls:
        if call.step_id and call.result.succeeded:
            by_step.setdefault(call.step_id, []).append(call)
    out: dict[str, list[ToolCallRecord]] = {}
    for step in plan.steps:
        if status.get(step.step_id) not in _USABLE:
            continue
        for section in step.target_sections:
            out.setdefault(section, []).extend(by_step.get(step.step_id, ()))
    return {section: tuple(items) for section, items in out.items()}


def low_confidence_sections(
    plan: ResearchPlan | None,
    calls: Sequence[ToolCallRecord],
    status: Mapping[str, StepStatus],
    config: ConfidenceConfig,
) -> dict[str, str]:
    """Return ``{section: reason}`` for sections whose producing calls were mostly weak.

    A section with no call behind it (answered from memory, or nothing ran) is not reported
    here: memory has its own freshness policy and a missing section is a coverage gap.
    """
    weak: dict[str, str] = {}
    for section, items in evidence_by_section(plan, calls, status).items():
        reasons = [r for r in (call_is_weak(c, config) for c in items) if r]
        if items and len(reasons) / len(items) >= config.low_share:
            weak[section] = "; ".join(dict.fromkeys(reasons))[:400]
    return weak
