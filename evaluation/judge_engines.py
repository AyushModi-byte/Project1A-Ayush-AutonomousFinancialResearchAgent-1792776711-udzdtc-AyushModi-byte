"""The judged metrics and the judge parts of the auto+judge metrics (P40; PRD §62, §65).

Two kinds of use, one :class:`~evaluation.judge.Judge`:

* **Judge metrics** AD-1, CS-1, CS-3 and AB-3 get their value from the judge: CS-1, CS-3 and AB-3
  the median 1-5 score, AD-1 the median count of verified non-obvious observations per page.
* **Judge parts** of FA-3, CO-4, AD-4, CS-2 and CS-4 are companion reviews. The automated value
  stays the metric's value (P39); the review is attached to the outcome as ``judge`` with its
  median 1-5 score and the passages it found. The two numbers are never blended: they answer
  different questions (the automated part counts, the review rules on what the count cannot).
"""

from __future__ import annotations

from ara.models.enums import MetricID
from ara.models.runtime import MetricResult
from evaluation.judge import Judge
from evaluation.judge_inputs import build_input, page_estimate
from evaluation.judge_models import JudgeVerdict
from evaluation.metric_config import MetricConfig
from evaluation.metrics_common import Engine, gap
from evaluation.rubric import Rubric
from evaluation.run_models import EvaluationReport, MetricOutcome, OutcomeStatus, RunArtifacts
from evaluation.run_view import view
from evaluation.specs import MetricSpec

__all__ = ["JUDGE_METRICS", "REVIEWED_METRICS", "JudgeSuite"]

JUDGE_METRICS: tuple[MetricID, ...] = (
    MetricID.AD_1,
    MetricID.CS_1,
    MetricID.CS_3,
    MetricID.AB_3,
)
REVIEWED_METRICS: tuple[MetricID, ...] = (
    MetricID.FA_3,
    MetricID.CO_4,
    MetricID.AD_4,
    MetricID.CS_2,
    MetricID.CS_4,
)


class JudgeSuite:
    """The judge engines for one evaluation, with the verdicts they produced."""

    def __init__(self, judge: Judge, config: MetricConfig) -> None:
        self._judge = judge
        self._config = config
        self.verdicts: dict[MetricID, JudgeVerdict] = {}

    # ------------------------------------------------------------------ judge metrics
    def engines(self) -> dict[MetricID, Engine]:
        """Return the engine of each judge metric."""
        return {metric: self._engine(metric) for metric in JUDGE_METRICS}

    def _engine(self, metric: MetricID) -> Engine:
        rubric = self._judge.rubrics.get(metric)

        def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
            v = view(run)
            text, why = build_input(rubric.inputs, v, self._config)
            if text is None:
                return gap(spec, why)
            verdict = self._judge.judge(rubric, text)
            self.verdicts[metric] = verdict
            if verdict.value is None:
                return gap(spec, verdict.reason_if_none or "the judge gave no value", rubric.key)
            value, extra = verdict.value, ""
            if rubric.kind == "count":
                pages = page_estimate(v.markdown, self._config)
                value, extra = verdict.value / pages, f" count={verdict.value:g} pages={pages:.2f}"
            flags = f" injection={len(verdict.injection_flags)}" if verdict.injection_flags else ""
            return MetricResult(
                metric_id=metric,
                value=value,
                unit=spec.unit,
                method="judge",
                inputs_ref=(
                    f"{rubric.key} samples={len(verdict.samples)} spread={verdict.spread:g}"
                    f"{extra}{flags}"
                )[:200],
                judge_model="+".join(verdict.models)[:80],
                samples=min(len(verdict.samples), 9),
            )

        return compute

    # ------------------------------------------------------------------ judge parts
    def review(self, metric: MetricID, run: RunArtifacts) -> JudgeVerdict:
        """Return the companion review of ``metric`` for ``run``."""
        rubric: Rubric = self._judge.rubrics.get(metric, review=True)
        text, why = build_input(rubric.inputs, view(run), self._config)
        if text is None:
            return JudgeVerdict(metric=metric, rubric=rubric.key, value=None, reason_if_none=why)
        return self._judge.judge(rubric, text)

    def annotate(self, report: EvaluationReport, run: RunArtifacts) -> EvaluationReport:
        """Attach the judge's work: each judge metric's verdict, each auto+judge metric's review."""
        outcomes: list[MetricOutcome] = []
        for item in report.outcomes:
            metric = item.result.metric_id
            if metric in REVIEWED_METRICS:
                outcomes.append(
                    item.model_copy(
                        update={"judge": self.review(metric, run), "pending_prompt": None}
                    )
                    if item.status is not OutcomeStatus.PENDING
                    else item
                )
            elif metric in self.verdicts:
                outcomes.append(item.model_copy(update={"judge": self.verdicts[metric]}))
            else:
                outcomes.append(item)
        return report.model_copy(update={"outcomes": tuple(outcomes)})
