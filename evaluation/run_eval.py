"""Evaluate a finished run: every metric, the scores, the badges (P38; PRD §61-§64).

    python -m evaluation.run_eval results/runs/challenge_1_offline_replay --challenge 1

The runner loads a run directory (:func:`~evaluation.run_models.load_run`), asks each metric's
engine for a :class:`~ara.models.runtime.MetricResult`, and writes ``metrics.json`` and
``metrics.md``.

**Engines are injected.** An engine is a function ``(spec, run) -> MetricResult``. The automated
engines arrive in P39 and the judge in P40; until a metric has one, the runner reports it as
``pending`` with the prompt that delivers it and ``value=None`` - never a placeholder number. What
the runner does check now: every engine's result is for the metric asked, a value outside the
specification's expected range is refused (``None`` with the reason), the target and
``met_target`` come from the specification, and an engine that raises produces ``not_available``
with the error, not a crash or a zero.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from ara.clock import Clock, SystemClock
from ara.errors import AraError
from ara.models.enums import MetricID
from ara.models.runtime import MetricResult
from evaluation.metrics import automated_engines
from evaluation.render import render_markdown
from evaluation.run_models import (
    EvaluationReport,
    MetricOutcome,
    OutcomeStatus,
    RunArtifacts,
    RunFacts,
    load_run,
)
from evaluation.scoring import score_challenge
from evaluation.scoring_config import ScoringConfig, load_scoring_config
from evaluation.specs import MetricSpec, MetricSpecs, load_specs

__all__ = ["Engine", "evaluate_artifacts", "evaluate_run", "main", "write_report"]

Engine = Callable[[MetricSpec, RunArtifacts], MetricResult]


def _facts(run: RunArtifacts) -> RunFacts:
    state = run.state
    context = state.get("plan_context") or {}
    template = (context.get("template") or {}).get("id") if isinstance(context, dict) else None
    return RunFacts(
        directory=str(run.directory),
        session_id=state.get("session_id"),
        mode=state.get("mode"),
        template=template,
        query=state.get("query_raw"),
        claims=len(state.get("verified_claims") or ()),
        evidence=len(state.get("evidence") or ()),
        tool_calls=len(state.get("tool_calls") or ()),
        spans=len(run.spans),
    )


def _pending(spec: MetricSpec) -> MetricOutcome:
    prompts = [spec.implementation.prompt] if spec.automated else []
    if spec.judged:
        prompts.append(spec.implementation.judge_prompt or spec.implementation.prompt)
    prompt = " and ".join(dict.fromkeys(prompts))
    what = (
        "automated engine is"
        if spec.kind == "auto"
        else ("judge is" if spec.kind == "judge" else "automated engine and the judge are")
    )
    result = MetricResult(
        metric_id=spec.id,
        value=None,
        reason_if_none=f"pending {prompt}: the {what} not built yet; no value is estimated",
        unit=spec.unit,
        method=spec.kind,
        target=spec.target.text[:80],
    )
    return MetricOutcome(
        result=result,
        name=spec.name,
        kind=spec.kind,
        status=OutcomeStatus.PENDING,
        pending_prompt=prompt,
    )


def _unavailable(spec: MetricSpec, reason: str) -> MetricOutcome:
    result = MetricResult(
        metric_id=spec.id,
        value=None,
        reason_if_none=reason[:500],
        unit=spec.unit,
        method=spec.kind,
        target=spec.target.text[:80],
    )
    return MetricOutcome(
        result=result, name=spec.name, kind=spec.kind, status=OutcomeStatus.NOT_AVAILABLE
    )


def _checked(spec: MetricSpec, raw: MetricResult) -> MetricOutcome:
    """Validate an engine's result against the specification."""
    if raw.metric_id is not spec.id:
        return _unavailable(spec, f"the engine returned {raw.metric_id.value}, not {spec.id.value}")
    if raw.value is None:
        return _unavailable(spec, raw.reason_if_none or "the engine gave no reason")
    low, high = spec.expected_range
    if (low is not None and raw.value < low) or (high is not None and raw.value > high):
        return _unavailable(
            spec, f"value {raw.value:g} is outside the expected range {spec.expected_range}"
        )
    met = spec.target.met(raw.value)
    result = raw.model_copy(
        update={"target": spec.target.text[:80], "met_target": met, "unit": raw.unit or spec.unit}
    )
    return MetricOutcome(
        result=result,
        name=spec.name,
        kind=spec.kind,
        status=OutcomeStatus.COMPUTED,
        # an auto+judge metric is computed on its automated part; the judge part is still to come
        pending_prompt=spec.implementation.judge_prompt if spec.judged else None,
    )


def evaluate_run(
    run_dir: Path,
    *,
    specs: MetricSpecs | None = None,
    config: ScoringConfig | None = None,
    engines: Mapping[MetricID, Engine] | None = None,
    challenge: int | None = None,
    clock: Clock | None = None,
) -> EvaluationReport:
    """Evaluate the run in ``run_dir``.

    Args:
        run_dir: A directory holding ``report.md``, ``state.json`` and ``trace.jsonl``.
        specs: The metric specifications; defaults to ``evaluation/metric_specs.yaml``.
        config: The scoring configuration; defaults to ``evaluation/scoring.yaml``.
        engines: Metric engines by metric id; a metric without one is reported as pending.
        challenge: The challenge number, which selects the matrix row; ``None`` skips scoring.
        clock: Injected time source.

    Raises:
        ara.errors.EvaluationError: The directory is not a finished run.
    """
    return evaluate_artifacts(
        load_run(run_dir),
        specs=specs,
        config=config,
        engines=engines,
        challenge=challenge,
        clock=clock,
    )


def evaluate_artifacts(
    run: RunArtifacts,
    *,
    specs: MetricSpecs | None = None,
    config: ScoringConfig | None = None,
    engines: Mapping[MetricID, Engine] | None = None,
    challenge: int | None = None,
    clock: Clock | None = None,
) -> EvaluationReport:
    """Evaluate a run already in memory (the graph's evaluator node uses this; P57)."""
    specs = specs or load_specs()
    config = config or load_scoring_config()
    outcomes: list[MetricOutcome] = []
    for spec in specs.metrics:
        engine = (engines or {}).get(spec.id)
        if engine is None:
            outcomes.append(_pending(spec))
            continue
        try:
            outcomes.append(_checked(spec, engine(spec, run)))
        except AraError as exc:
            outcomes.append(_unavailable(spec, f"the engine could not compute it: {exc.message}"))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            # A state not shaped as the engine reads is a gap in that metric, not a crash.
            outcomes.append(
                _unavailable(
                    spec, f"the run's state could not be read ({type(exc).__name__}: {exc})"
                )
            )
    results = {o.result.metric_id: o.result for o in outcomes}
    score = None
    note: str | None = None
    if challenge is None:
        note = "no challenge number was given, so no matrix score was computed (--challenge N)"
    elif challenge not in config.matrix:
        note = f"challenge {challenge} is not in the scoring matrix"
    else:
        score = score_challenge(config, specs, challenge, results)
    notes = (
        "Metrics marked pending have no engine yet; they carry no value and are left out of every "
        "score, which is therefore provisional.",
    )
    return EvaluationReport(
        generated_at=(clock or SystemClock()).now(),
        run=_facts(run),
        challenge=challenge,
        outcomes=tuple(outcomes),
        score=score,
        score_note=note,
        notes=notes if any(o.status is OutcomeStatus.PENDING for o in outcomes) else (),
    )


def write_report(report: EvaluationReport, out_dir: Path) -> tuple[Path, Path]:
    """Write ``metrics.json`` and ``metrics.md`` into ``out_dir``; return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out_dir / "metrics.json", out_dir / "metrics.md"
    json_path.write_text(json.dumps(report.model_dump(mode="json"), indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def main(argv: Sequence[str] | None = None) -> int:
    """Command line: evaluate a run directory and write its metrics."""
    parser = argparse.ArgumentParser(prog="python -m evaluation.run_eval", description=__doc__)
    parser.add_argument(
        "run_dir", type=Path, help="a run directory (report.md, state.json, trace.jsonl)"
    )
    parser.add_argument(
        "--challenge", type=int, default=None, help="challenge number for the matrix score"
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="where to write (default: the run directory)"
    )
    args = parser.parse_args(argv)
    try:
        report = evaluate_run(args.run_dir, challenge=args.challenge, engines=automated_engines())
    except AraError as exc:
        sys.stderr.write(f"error: {exc.message}" + chr(10))
        return 1
    json_path, md_path = write_report(report, args.out or args.run_dir)
    counts = report.counts()
    sys.stdout.write(f"{md_path}{chr(10)}{json_path}{chr(10)}")
    sys.stderr.write(
        f"metrics: {counts['computed']} computed, {counts['pending']} pending, "
        f"{counts['not_available']} not available" + chr(10)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
