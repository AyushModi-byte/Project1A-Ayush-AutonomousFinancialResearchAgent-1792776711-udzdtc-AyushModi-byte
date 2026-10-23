"""The evaluator node: the automated metrics of the finished run, computed in the run (P57).

Until P57 this stage was a placeholder (TD-137) and the metrics were computed afterwards by
``scripts/evaluate_run.py``. The node now reads exactly what that script reads - the final report,
the run's state as the state file would hold it, and the spans written so far - and runs the same
automated engines, so ``state['metrics']`` holds the run's own measured values and the memory
writer can store them in the episode.

Only the automated engines run here. The judged metrics (AD-1, CS-1, CS-3 and the rubric parts of
AB-3) need a model call per sample and stay pending; the benchmark and the cross-challenge badges
are comparisons across runs and stay with ``scripts/evaluate_run.py`` and the final report. A
metric that cannot be computed is left out with its reason in the run's degradation notes, never
filled with a number. The trace is read up to this point, so the evaluator's own span and the memory
writer's are not in it.
"""

from __future__ import annotations

import json

from ara.errors import AraError
from ara.models.enums import ReportSection
from ara.models.report import DegradationNote
from ara.tracing import Span
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_artifacts
from evaluation.run_models import OutcomeStatus, RunArtifacts
from graph.instrument import Delta, NodeFn
from graph.runtime import GraphRuntime
from graph.state import GraphState
from graph.summary import state_to_json

__all__ = ["evaluator"]


def _note(cause: str, tried: str, impact: str) -> DegradationNote:
    return DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause=cause,
        tried=(tried,),
        impact=impact,
        user_suggestion="Run `python -m scripts.evaluate_run <run folder>` on the finished run.",
        confidence_delta=0.0,
    )


def evaluator(rt: GraphRuntime) -> NodeFn:
    """Compute the automated metrics of the run and publish them in ``state['metrics']``."""

    async def run(state: GraphState) -> Delta:
        out = rt.options.output_dir
        report_path = None if out is None else out / rt.graph_config.output.report_filename
        if out is None or report_path is None or not report_path.is_file():
            return {
                "degradation_notes": (
                    _note(
                        "no final report file exists for this run",
                        "the evaluator looked for the report in the output directory",
                        "no metric was computed or estimated",
                    ),
                )
            }
        spans: list[Span] = []
        if rt.trace_ref is not None:
            try:
                with open(rt.trace_ref, encoding="utf-8") as handle:
                    spans = [Span.from_line(x) for x in handle.read().splitlines() if x.strip()]
            except (OSError, ValueError):
                spans = []
        artifacts = RunArtifacts(
            out,
            report_path.read_text(encoding="utf-8"),
            json.loads(state_to_json(state)),
            tuple(spans),
        )
        try:
            report = evaluate_artifacts(artifacts, engines=automated_engines(), clock=rt.clock)
        except AraError as exc:
            return {
                "degradation_notes": (
                    _note(
                        f"the evaluation could not run: {exc.message[:200]}",
                        "the evaluator ran the automated metric engines on the run",
                        "no metric was computed or estimated",
                    ),
                )
            }
        metrics = {
            o.result.metric_id: o.result
            for o in report.outcomes
            if o.status is OutcomeStatus.COMPUTED and o.result.value is not None
        }
        return {"metrics": metrics}

    return run
