"""Which plan steps memory can answer (P23; PRD §16, §20 heuristic 1, ADR-067).

PRD §16: "Plans record why memory can substitute an external call." A step is marked
``satisfiable_from_memory`` only when recalled records actually qualify, by the same rule the
runtime substitution uses (:mod:`config/recall.yaml`): the step's primary tool is one memory may
replace, the record is about the step's company, is of a source type that tool may be answered
with, is verified and not stale, and carries enough confidence after age decay. The rationale cites
the record ids, so the claim can be checked and a model's unsupported claim can be rejected.

Only tools listed under ``substitution.tools`` can be answered from memory. Marking is a plan-time
promise to *try memory first*; the executor still re-checks freshness when it makes the call
(:meth:`memory.service.LongTermMemory.lookup_before_call`), so a stale record is never served.
"""

from __future__ import annotations

from collections.abc import Sequence

from agent.plan_models import PlanFlag, PlanFlagCode
from ara.models.memory import MemoryHit
from ara.models.planning import PlanStep
from memory.recall_policy import SubstitutionPolicy

__all__ = ["SubstitutionPolicyView", "mark_memory", "supporting_hits"]

#: The recall policy's substitution rules are what the plan checks against.
SubstitutionPolicyView = SubstitutionPolicy


def _held(hit: MemoryHit) -> float | None:
    """The confidence a substitute is judged on: age of the reading, else of the document."""
    return hit.held_confidence if hit.held_confidence is not None else hit.effective_confidence


def supporting_hits(
    step: PlanStep, hits: Sequence[MemoryHit], policy: SubstitutionPolicy
) -> list[MemoryHit]:
    """Return the recalled records that would let memory answer ``step``, or [] if none do.

    Needs the step's primary tool to be substitutable, at least ``min_hits`` qualifying records for
    one of the step's companies, and a step that names its company (memory is keyed by company).
    """
    rule = policy.tools.get(step.tool_candidates[0])
    if rule is None or not step.subject_tickers:
        return []
    allowed = set(rule.allowed_doc_types) or ({rule.doc_type} if rule.doc_type else set())
    qualifying = [
        h
        for h in hits
        if h.ticker in step.subject_tickers
        and h.source_type is not None
        and h.source_type.value in allowed
        and h.verified
        and not h.stale
        and (_held(h) is None or (_held(h) or 0.0) >= policy.min_effective_confidence)
    ]
    # min_hits is per company: one stray passage is not "the call" (recall.yaml)
    for ticker in step.subject_tickers:
        mine = [h for h in qualifying if h.ticker == ticker]
        if len(mine) < rule.min_hits:
            return []
    return qualifying


def mark_memory(
    steps: Sequence[PlanStep], hits: Sequence[MemoryHit], policy: SubstitutionPolicy
) -> tuple[list[PlanStep], list[PlanFlag]]:
    """Set ``satisfiable_from_memory`` from the recalled records, overriding any prior claim.

    A claim with no supporting record is dropped (and flagged); a step with supporting records is
    marked with a rationale that cites them.
    """
    out: list[PlanStep] = []
    flags: list[PlanFlag] = []
    for step in steps:
        support = supporting_hits(step, hits, policy)
        if support:
            ids = ", ".join(h.record_id for h in support[:3])
            types = ", ".join(sorted({h.source_type.value for h in support if h.source_type}))
            oldest = max(h.age_days for h in support)
            out.append(
                step.model_copy(
                    update={
                        "satisfiable_from_memory": True,
                        "memory_rationale": (
                            f"memory holds {len(support)} verified {types} record(s) for "
                            f"{', '.join(step.subject_tickers)} "
                            f"(oldest {oldest:.0f} days; e.g. {ids}); "
                            "try memory before calling the source"
                        )[:500],
                    }
                )
            )
            if not step.satisfiable_from_memory:
                flags.append(
                    PlanFlag(
                        code=PlanFlagCode.MEMORY_MARKED,
                        detail=f"{step.step_id} can be answered from memory ({ids})",
                    )
                )
        elif step.satisfiable_from_memory:
            out.append(
                step.model_copy(update={"satisfiable_from_memory": False, "memory_rationale": None})
            )
            flags.append(
                PlanFlag(
                    code=PlanFlagCode.MEMORY_CLAIM_DROPPED,
                    detail=f"{step.step_id} claimed memory could answer it, but no recalled "
                    "record qualifies",
                )
            )
        else:
            out.append(step)
    return out, flags
