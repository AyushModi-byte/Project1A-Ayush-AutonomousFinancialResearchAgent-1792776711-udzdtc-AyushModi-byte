"""The synthesis bundle: everything the synthesizer produces for the drafter (P30; Blueprint §8).

``SynthesisBundle`` collects the products of the stage in one value: the conflicts and how they were
resolved, triangulations, derived calculations, sentiment-fact alignments, narrative threads and
insights, with confidence by id and the counts the evaluation metrics read (AD-2 cross-source
instances, AD-3 original calculations). :func:`trace_problems` is the traceability check: every
handle in a thread or an insight resolves to a record, and nothing is left uncited.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

from pydantic import Field

from ara.models.base import AraModel
from ara.models.evidence import Evidence
from ara.models.synthesis import (
    CalcRecord,
    Conflict,
    Insight,
    Resolution,
    Thread,
    Triangulation,
)
from synthesis.conflict_models import ComparabilityFinding
from synthesis.insight_support import cited_ids, uncited_units
from synthesis.sentiment_fact import Alignment

__all__ = ["SynthesisBundle", "cross_source_count", "trace_problems"]


class SynthesisBundle(AraModel):
    """The output of the synthesis stage."""

    conflicts: tuple[Conflict, ...] = ()
    comparability: tuple[ComparabilityFinding, ...] = ()
    resolutions: tuple[Resolution, ...] = ()
    triangulations: tuple[Triangulation, ...] = ()
    calculations: tuple[CalcRecord, ...] = ()
    """Calculations this stage requested (new ones only; earlier ones stay in the state)."""
    alignments: tuple[Alignment, ...] = ()
    threads: tuple[Thread, ...] = ()
    insights: tuple[Insight, ...] = ()
    confidence: dict[str, float] = Field(default_factory=dict)
    original_calculations: int = 0
    """Calculations made by this stage that did not exist before (AD-3)."""
    cross_source_instances: int = 0
    """Threads and insights resting on two or more source types (AD-2)."""
    notes: tuple[str, ...] = ()
    """What was not done and why."""


def cross_source_count(
    threads: Collection[Thread],
    insights: Collection[Insight],
    evidence: Mapping[str, Evidence],
    source_type: Mapping[str, str],
) -> int:
    """Count threads and insights that span at least two kinds of source."""

    def types(ids: Collection[str]) -> int:
        return len(
            {
                source_type.get(evidence[i].source.doc_type.value, "other")
                for i in ids
                if i in evidence
            }
        )

    return sum(len(set(t.source_types)) >= 2 for t in threads) + sum(
        types(i.evidence_ids) >= 2 for i in insights
    )


def trace_problems(
    threads: Collection[Thread],
    insights: Collection[Insight],
    evidence_ids: Collection[str],
    calc_ids: Collection[str],
) -> list[str]:
    """Return every traceability failure: an unresolved handle, or text that cites nothing."""
    known = set(evidence_ids) | set(calc_ids)
    problems: list[str] = []
    for t in threads:
        for bare in uncited_units(t.thesis):
            problems.append(f"{t.thread_id}: uncited text {bare[:60]!r}")
        for handle in cited_ids(t.thesis):
            if handle not in known:
                problems.append(f"{t.thread_id}: cites {handle}, which is not held")
        for node in t.nodes:
            problems += [
                f"{t.thread_id}: node cites {i}, which is not held"
                for i in node.evidence_ids
                if i not in known
            ]
    for ins in insights:
        for bare in uncited_units(ins.statement):
            problems.append(f"{ins.insight_id}: uncited text {bare[:60]!r}")
        refs = [
            *ins.evidence_ids,
            *ins.calc_ids,
            *ins.counter_evidence_ids,
            *cited_ids(ins.statement),
            *(i for p in ins.premises for i in (*p.evidence_ids, *p.calc_ids)),
        ]
        problems += [
            f"{ins.insight_id}: refers to {i}, which is not held" for i in refs if i not in known
        ]
    return problems
