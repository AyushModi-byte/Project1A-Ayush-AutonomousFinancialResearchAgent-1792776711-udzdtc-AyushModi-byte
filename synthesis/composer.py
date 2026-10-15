"""The synthesis composer: detection and settlement in, a :class:`SynthesisBundle` out (P30).

Order of the stage (PRD §33, Blueprint §8): the conflicts and their resolutions (P28, P29) are
already known; this stage

1. picks the **settled value** of every (entity, metric, period) - never one that was left as a
   range, a separated scope or an unresolved disagreement;
2. requests **derived calculations** (growth, margins) from the calculation engine for those values;
3. **aligns** coverage tone with the figures and turns a divergence into an insight;
4. runs the **insight rules** (growth against risk disclosures, guidance against risk factors, trend
   inflections);
5. builds **narrative threads**, each sentence citing what it rests on;
6. checks **traceability** and drops anything that does not resolve (counted in the notes), and
   counts the cross-source instances (AD-2) and original calculations (AD-3).

Every step degrades visibly: with no calculation engine nothing is derived, with no classifier
management tone is not scored, with no writer the threads are the deterministic sentences alone.
Each says so in ``notes``.
"""

from __future__ import annotations

from collections.abc import Sequence

from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord, Insight, Thread
from synthesis.bundle import SynthesisBundle, cross_source_count, trace_problems
from synthesis.confidence import ConfidenceModel
from synthesis.conflict_config import StanceConfig
from synthesis.conflict_models import DetectionResult
from synthesis.conflict_stance import StanceClassifier
from synthesis.derived import CalculationProvider, DerivedAnalyzer, settle_values
from synthesis.insights import find_hits, generate
from synthesis.narrative import ThesisWriter, build_threads
from synthesis.sentiment_fact import align
from synthesis.settlement import Settlement
from synthesis.synth_config import SynthesisConfig

__all__ = ["SynthesisComposer"]


class SynthesisComposer:
    """Compose the bundle from evidence, detection and settlement.

    Args:
        config: ``config/synthesis.yaml``.
        stance_config: The stance section of ``config/conflict.yaml`` (verification limits).
        confidence: The confidence model, to score the calculations this stage adds.
        calculator: Runs growth and margin calculations; ``None`` derives nothing.
        classifier: Scores management tone from text; ``None`` skips it.
        writer: Proposes one summarising sentence per thread; ``None`` adds none.
    """

    def __init__(
        self,
        *,
        config: SynthesisConfig,
        stance_config: StanceConfig,
        confidence: ConfidenceModel,
        calculator: CalculationProvider | None = None,
        classifier: StanceClassifier | None = None,
        writer: ThesisWriter | None = None,
    ) -> None:
        self._cfg = config
        self._stance = stance_config
        self._conf = confidence
        self._analyzer = DerivedAnalyzer(config.derived, calculator)
        self._classifier = classifier
        self._writer = writer

    async def compose(
        self,
        *,
        evidence: Sequence[Evidence],
        detection: DetectionResult,
        settlement: Settlement,
        calculations: Sequence[CalcRecord] = (),
    ) -> SynthesisBundle:
        """Compose the bundle; see the module docstring for the order."""
        cfg = self._cfg
        notes: list[str] = list(detection.notes) + list(settlement.notes)
        settled = settle_values(evidence, detection.conflicts, settlement.resolutions)
        derived = await self._analyzer.run(settled, calculations)
        notes += derived.notes

        confidence = dict(settlement.confidence)
        for calc in derived.calculations:
            value, missing = self._conf.calculation(calc, confidence)
            confidence[calc.calc_id] = value
            if missing:
                notes.append(
                    f"calculation {calc.calc_id} has unscored inputs: {', '.join(missing)}"
                )
        for calc in calculations:  # earlier calculations are cited too, so they need a score
            if calc.calc_id not in confidence:
                confidence[calc.calc_id] = self._conf.calculation(calc, confidence)[0]

        alignments, divergences, align_notes = await align(
            evidence, derived.growth, cfg.alignment, self._stance, self._classifier, confidence
        )
        notes += align_notes
        insights: list[Insight] = divergences + generate(
            evidence, derived.growth, cfg.insights, confidence
        )
        risk_hits = find_hits(evidence, cfg.insights, cfg.insights.risk_doc_types)
        threads, thread_notes = await build_threads(
            evidence=evidence,
            settled=settled,
            growth=derived.growth,
            alignments=alignments,
            risk_hits=risk_hits,
            conflicts=detection.conflicts,
            resolutions=settlement.resolutions,
            triangulations=settlement.triangulations,
            confidence=confidence,
            cfg=cfg.narrative,
            forbidden=cfg.narrative.forbidden_phrases,
            writer=self._writer,
        )
        notes += thread_notes

        all_calcs = [*calculations, *derived.calculations]
        threads, insights = self._keep_traceable(threads, insights, evidence, all_calcs, notes)
        by_id = {e.evidence_id: e for e in evidence}
        return SynthesisBundle(
            conflicts=detection.conflicts,
            comparability=detection.findings,
            resolutions=settlement.resolutions,
            triangulations=settlement.triangulations,
            calculations=derived.calculations,
            alignments=tuple(alignments),
            threads=tuple(threads),
            insights=tuple(insights),
            confidence=confidence,
            original_calculations=derived.new_calculations,
            cross_source_instances=cross_source_count(
                threads, insights, by_id, cfg.narrative.source_types
            ),
            notes=tuple(notes),
        )

    @staticmethod
    def _keep_traceable(
        threads: list[Thread],
        insights: list[Insight],
        evidence: Sequence[Evidence],
        calcs: Sequence[CalcRecord],
        notes: list[str],
    ) -> tuple[list[Thread], list[Insight]]:
        """Drop a thread or insight with an unresolved handle or text that cites nothing."""
        ev_ids = {e.evidence_id for e in evidence}
        calc_ids = {c.calc_id for c in calcs}
        kept_t = [t for t in threads if not trace_problems([t], [], ev_ids, calc_ids)]
        kept_i = [i for i in insights if not trace_problems([], [i], ev_ids, calc_ids)]
        dropped = (len(threads) - len(kept_t)) + (len(insights) - len(kept_i))
        if dropped:
            notes.append(
                f"{dropped} thread(s) or insight(s) were dropped because they were not traceable"
            )
        return kept_t, kept_i
