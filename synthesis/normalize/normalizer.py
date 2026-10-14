"""The evidence normalizer: tool calls in, de-duplicated tiered :class:`Evidence` out (P27).

One :class:`EvidenceNormalizer` lives for a run. Each call goes through the same steps:

1. the extractor for that tool reads the payload into :class:`~synthesis.normalize.models.Draft`
   records, rejecting (and counting) whatever it cannot stand behind;
2. the optional language-model pass reads the text of a call for figures the rules missed - and only
   what survives :func:`~synthesis.normalize.spans.verify_proposal` becomes a draft;
3. each draft is matched against what the run already holds **by content key**: a repeat call, a
   resumed run or a replayed one yields the same records, not copies (idempotence), and a restated
   figure is linked to the record it supersedes;
4. a new record is given the run's next evidence id and built as an
   :class:`~ara.models.evidence.Evidence`, whose own validators have the last word: a record that
   fails them is a ``malformed`` rejection, and consumes no id.

Nothing here raises into the run for a bad payload or a bad model reply. A tool that is not in
:data:`~synthesis.normalize.extract.EXTRACTORS` or in
:data:`~synthesis.normalize.extract.NOT_EVIDENCE` is reported as unsupported, not skipped quietly.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence

from pydantic import ValidationError

from ara.models.evidence import Evidence, ToolCallRecord
from synthesis.normalize.common import ExtractContext
from synthesis.normalize.config import NormalizationConfig
from synthesis.normalize.entity import EntityDirectory
from synthesis.normalize.extract import EXTRACTORS, NOT_EVIDENCE
from synthesis.normalize.extract_transcript import draft_from_candidate
from synthesis.normalize.metric import MetricRegistry
from synthesis.normalize.models import (
    Draft,
    ExtractResult,
    FigureJob,
    NormalizationReport,
    Rejection,
)
from synthesis.normalize.spans import FigureProposer, FigureSkips, verify_proposal
from synthesis.normalize.tiers import TierTable
from synthesis.normalize.unit import canonical_quantity

__all__ = ["EvidenceNormalizer"]

_PLACEHOLDER_ID = "E0"


def _merged(rejections: Sequence[Rejection]) -> tuple[Rejection, ...]:
    """Combine rejections with the same code and reason, summing their counts."""
    totals: dict[tuple[str, str], int] = {}
    for item in rejections:
        totals[(item.code, item.reason)] = totals.get((item.code, item.reason), 0) + item.count
    return tuple(Rejection(code=c, reason=r, count=n) for (c, r), n in totals.items())


def _conflicts_in_call(draft: Draft, held: dict[tuple[object, ...], object]) -> bool:
    """True when a figure read from prose repeats a metric and period with another value.

    The first value for (entity, metric, period, basis, scope) in a document is kept; a later
    *different* one is not, because prose does not say which of them is company-wide (a
    bullet under a segment heading reads "Second-quarter revenue was $601 million"). The
    same value again is the same fact and passes to de-duplication.
    """
    if not draft.text_derived or draft.quantity is None or draft.period is None:
        return False
    key = (
        draft.entity_id,
        draft.metric,
        draft.period.fiscal_label,
        draft.gaap_basis,
        draft.scope,
        draft.source.url,
    )
    first = held.setdefault(key, draft.quantity.value)
    return first != draft.quantity.value


class EvidenceNormalizer:
    """Normalise tool results into evidence for one run."""

    def __init__(
        self,
        *,
        entities: EntityDirectory,
        metrics: MetricRegistry,
        tiers: TierTable,
        config: NormalizationConfig,
        next_id: Callable[[], str],
        proposer: FigureProposer | None = None,
    ) -> None:
        self._entities = entities
        self._metrics = metrics
        self._tiers = tiers
        self._config = config
        self._next_id = next_id
        self._proposer = proposer
        self._by_key: dict[str, str] = {}
        self._held: dict[str, Evidence] = {}

    # ----------------------------------------------------------------------------- state
    @property
    def evidence(self) -> tuple[Evidence, ...]:
        """Every record this normalizer has produced, in creation order."""
        return tuple(self._held.values())

    # ------------------------------------------------------------------------ one tool call
    async def normalize(
        self, call: ToolCallRecord
    ) -> tuple[tuple[Evidence, ...], NormalizationReport]:
        """Normalise one completed call; return the **new** records and the report."""
        out = ExtractResult()
        result = call.result
        base = NormalizationReport(call_id=call.call_id, tool=call.tool)
        if not result.succeeded:
            return (), base.model_copy(update={"notes": ("the call did not succeed; no evidence",)})
        extractor = EXTRACTORS.get(call.tool)
        if extractor is None:
            why = NOT_EVIDENCE.get(call.tool)
            note = (
                f"no evidence from {call.tool}: {why}" if why else f"no extractor for {call.tool}"
            )
            return (), base.model_copy(update={"handled": why is not None, "notes": (note,)})
        ctx = ExtractContext(
            entities=self._entities,
            metrics=self._metrics,
            tiers=self._tiers,
            config=self._config,
            tool=call.tool,
            retrieved_at=call.started_at,
            confidence_penalty=result.confidence_penalty,
        )
        extractor(ctx, result.data, out)
        for ticker, name in out.executives:
            self._entities.add_executives(ticker, [name])
        llm_count = await self._model_pass(ctx, out)
        if result.status.value == "fallback":
            out.notes.append(
                f"{call.tool} was served by {result.served_by}; confidence penalty "
                f"{result.confidence_penalty:.2f} applies downstream"
            )
        return self._admit(call, out, base, llm_count)

    # ------------------------------------------------------------------------ model pass
    async def _model_pass(self, ctx: ExtractContext, out: ExtractResult) -> int:
        """Ask the model for figures the rules missed; verify every proposal against the source."""
        if self._proposer is None or not out.jobs:
            return 0
        skips = FigureSkips({})
        added = 0
        for job in out.jobs[: self._config.text.max_llm_chunks_per_call]:
            added += await self._one_job(ctx, job, out, skips)
        for code, count in sorted(skips.counts.items()):
            out.reject(code, f"{count} model-proposed figure(s) were not accepted", count)
        return added

    async def _one_job(
        self, ctx: ExtractContext, job: FigureJob, out: ExtractResult, skips: FigureSkips
    ) -> int:
        assert self._proposer is not None  # noqa: S101 - the caller checked
        try:
            proposals = await self._proposer.propose(job.text, max_figures=8)
        except Exception as exc:  # noqa: BLE001 - foreign model code: degrade, never crash the run
            out.notes.append(
                f"the model pass failed for one passage and was skipped: {str(exc)[:160]}"
            )
            return 0
        added = 0
        for proposal in proposals:
            candidate = verify_proposal(
                job.text,
                proposal,
                offset=job.offset,
                registry=self._metrics,
                config=self._config,
            )
            if isinstance(candidate, str):
                skips.add(candidate)
                continue
            if job.entity_id is None:
                skips.add("no_entity")
                continue
            draft = draft_from_candidate(
                ctx,
                candidate,
                entity=job.entity_id,
                call_period=job.period,
                base=job.source,
                skips=skips,
            )
            if draft is not None:
                out.drafts.append(draft)
                added += 1
        return added

    # ------------------------------------------------------------------------- admission
    def _admit(
        self,
        call: ToolCallRecord,
        out: ExtractResult,
        base: NormalizationReport,
        llm_count: int,
    ) -> tuple[tuple[Evidence, ...], NormalizationReport]:
        new: list[Evidence] = []
        duplicates = 0
        held: dict[tuple[object, ...], object] = {}
        for draft in out.drafts:
            if _conflicts_in_call(draft, held):
                out.reject(
                    "unscoped_repeat",
                    f"{draft.metric} {draft.period.fiscal_label if draft.period else ''}: "
                    "a different value appeared again in the same document",
                )
                continue
            if draft.key in self._by_key:
                duplicates += 1
                continue
            built = self._build(draft, out)
            if built is None:
                continue
            record = built.model_copy(update={"evidence_id": self._next_id()})
            self._by_key[draft.key] = record.evidence_id
            self._held[record.evidence_id] = record
            new.append(record)
        ids = tuple(self._by_key[d.key] for d in out.drafts if d.key in self._by_key)
        report = base.model_copy(
            update={
                "evidence_ids": tuple(dict.fromkeys(ids)),
                "emitted": len(new),
                "duplicates": duplicates,
                "rejections": _merged(out.rejections),
                "notes": tuple(dict.fromkeys(out.notes)),
                "llm_figures": llm_count,
                "rule_figures": out.rule_figures,
            }
        )
        return tuple(new), report

    def _build(self, draft: Draft, out: ExtractResult) -> Evidence | None:
        supersedes = self._by_key.get(draft.supersedes_key) if draft.supersedes_key else None
        if draft.supersedes_key and supersedes is None:
            out.reject("malformed", "a restated figure names a record that was not produced")
            return None
        try:
            return Evidence(
                evidence_id=_PLACEHOLDER_ID,
                kind=draft.kind,
                entity_id=draft.entity_id,
                metric=draft.metric,
                quantity=draft.quantity,
                text=draft.text,
                period=draft.period,
                as_of=draft.as_of,
                filing_date=draft.filing_date,
                source=draft.source,
                extraction_confidence=draft.extraction_confidence,
                gaap_basis=draft.gaap_basis,
                scope=draft.scope,
                restated=draft.restated,
                supersedes=supersedes,
            )
        except (ValidationError, ValueError) as exc:
            out.reject("malformed", f"evidence rejected by its own validators: {str(exc)[:300]}")
            return None

    # --------------------------------------------------------------------- idempotent form
    def renormalize(self, evidence: Evidence) -> Evidence:
        """Return ``evidence`` in canonical form; applying it twice changes nothing.

        Canonical form: base-unit quantities with fractions as ratios, the registry's metric name,
        the canonical ticker, and the tier the configuration assigns the document type. Anything
        that does not resolve is left as it is - this function normalises, it never discards.
        """
        update: dict[str, object] = {}
        if evidence.quantity is not None:
            update["quantity"] = canonical_quantity(evidence.quantity)
        if evidence.metric is not None:
            metric = self._metrics.resolve(evidence.metric).metric
            if metric is not None:
                update["metric"] = metric.name
        ticker = self._entities.canonical_ticker(evidence.entity_id)
        if ticker is not None:
            update["entity_id"] = ticker
        decision = self._tiers.decide(evidence.source.doc_type, evidence.source.tier)
        if decision.tier != evidence.source.tier:
            update["source"] = evidence.source.model_copy(update={"tier": decision.tier})
        return evidence.model_copy(update=update) if update else evidence
