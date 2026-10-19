"""The executor's :class:`~agent.exec_models.EvidenceSink`: normalise each call as it ends (P27).

The ReAct executor hands every successful tool call to a sink and uses the evidence ids it gets back
to track coverage (P24). :class:`EvidenceCollector` is that sink. It runs the call through the
run's :class:`~synthesis.normalize.normalizer.EvidenceNormalizer`, keeps the records per step so the
graph's ``evidence_normalizer`` node can put them in the state, keeps every
:class:`~synthesis.normalize.models.NormalizationReport` so what was rejected reaches the
run summary,
and - **incrementally, as each call is normalised** - offers the new records to long-term memory
(PRD §24, Blueprint §3 ``memory_write_incremental``).

The memory write is **unverified** by construction: nothing has checked these records against
anything yet, and the semantic-memory service stores them as ``verified=False`` with the extractor's
confidence capped by the source's tier. Verification upgrades them later, in P31. A failed memory
write is recorded and never raises: memory is an optimisation, and a run that cannot write to it is
still a run.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from ara.errors import AraError
from ara.models.evidence import Evidence, ToolCallRecord
from ara.models.memory import MemoryHit
from synthesis.normalize.models import NormalizationReport
from synthesis.normalize.normalizer import EvidenceNormalizer

__all__ = ["EvidenceCollector", "MemoryWriter"]

#: ``LongTermMemory.write_incremental`` fits this: records in, a report (ignored here) out.
MemoryWriter = Callable[[Sequence[Evidence]], Awaitable[object]]


class EvidenceCollector:
    """Normalise calls as they complete and hold the result for the graph."""

    def __init__(
        self,
        normalizer: EvidenceNormalizer,
        *,
        memory_writer: MemoryWriter | None = None,
    ) -> None:
        self._normalizer = normalizer
        self._memory_writer = memory_writer
        self._by_step: dict[str, list[Evidence]] = {}
        self._reports_by_step: dict[str, list[NormalizationReport]] = {}
        self._reports: list[NormalizationReport] = []
        self._memory_errors: list[str] = []
        self._memory_by_step: dict[str, list[Evidence]] = {}
        self._hits_by_step: dict[str, list[MemoryHit]] = {}

    def ingest_memory(
        self, step_id: str, evidence: Sequence[Evidence], hits: Sequence[MemoryHit]
    ) -> None:
        """Keep the records memory answered a step with, so they reach the state like any other.

        They are not offered back to memory: they came from it.
        """
        self._memory_by_step.setdefault(step_id, []).extend(evidence)
        self._hits_by_step.setdefault(step_id, []).extend(hits)

    def memory_hits_for_step(self, step_id: str) -> tuple[MemoryHit, ...]:
        """Return the hits that replaced a call while ``step_id`` ran."""
        return tuple(self._hits_by_step.get(step_id, ()))

    async def ingest(self, step_id: str, call: ToolCallRecord) -> Sequence[str]:
        """Normalise ``call``; return the ids of the evidence it produced or matched.

        A call that produces only records already held (a duplicate, or a replay) still returns
        their ids: the step *did* obtain that evidence, and coverage is judged on that.
        """
        new, report = await self._normalizer.normalize(call)
        self._reports.append(report)
        self._reports_by_step.setdefault(step_id, []).append(report)
        self._by_step.setdefault(step_id, []).extend(new)
        if new and self._memory_writer is not None:
            try:
                await self._memory_writer(new)
            except AraError as exc:
                self._memory_errors.append(f"{call.call_id}: {exc.message}"[:300])
        return report.evidence_ids

    # ------------------------------------------------------------------------------ reads
    def evidence_for_step(self, step_id: str) -> tuple[Evidence, ...]:
        """Return the new records produced while ``step_id`` ran."""
        return (*self._memory_by_step.get(step_id, ()), *self._by_step.get(step_id, ()))

    def reports_for_step(self, step_id: str) -> tuple[NormalizationReport, ...]:
        """Return the normalisation reports of the calls made while ``step_id`` ran."""
        return tuple(self._reports_by_step.get(step_id, ()))

    @property
    def evidence(self) -> tuple[Evidence, ...]:
        """Every record produced this run."""
        return self._normalizer.evidence

    @property
    def reports(self) -> tuple[NormalizationReport, ...]:
        """One report per call ingested, in order."""
        return tuple(self._reports)

    @property
    def memory_errors(self) -> tuple[str, ...]:
        """Memory writes that failed (and were survived)."""
        return tuple(self._memory_errors)

    def rejection_totals(self) -> dict[str, int]:
        """Return how many items were rejected, by code, across the run."""
        totals: dict[str, int] = {}
        for report in self._reports:
            for rejection in report.rejections:
                totals[rejection.code] = totals.get(rejection.code, 0) + rejection.count
        return dict(sorted(totals.items()))
