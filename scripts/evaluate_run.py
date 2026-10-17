"""Evaluate a finished run: the automated metrics, the judge, the benchmark (P38-P41).

    python -m scripts.evaluate_run <run-dir> --challenge 1                      # automated
    python -m scripts.evaluate_run <run-dir> --challenge 1 --judge              # plus the judge
    python -m scripts.evaluate_run <run-dir> --challenge 1 --benchmark          # plus gold
    python -m scripts.evaluate_run <run-dir> --challenge 1 --benchmark --judge  # and pairwise

``--judge`` calls the free-tier models on the ``judge`` route (about 27 calls for one run: nine
rubrics, three samples each; three more with ``--benchmark``) and caches every judgment under
``--cache-dir`` (default ``results/judge_cache``), so a repeated evaluation of the same run makes no
call. Without keys the judge metrics stay pending and say so. ``--benchmark`` compares the report
with the company's gold summary; a summary no one has written yet is reported ``NOT_AUTHORED``.
Attribution (which tools and synthesis strategies the report rests on) is always added.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from ara.config import get_settings, project_root
from ara.errors import AraError
from evaluation.attribution import attribute
from evaluation.benchmarks.compare import compare_run
from evaluation.benchmarks.loader import load_gold
from evaluation.benchmarks.models import load_rules
from evaluation.benchmarks.pairwise import PairwiseJudge
from evaluation.judge import FileJudgeCache, Judge
from evaluation.judge_engines import JudgeSuite
from evaluation.metric_config import load_metric_config
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run, write_report
from evaluation.run_models import EvaluationReport, load_run
from scripts.judge_router import RouterJudge

__all__ = ["main"]

app = typer.Typer(add_completion=False, help=__doc__)


def _evaluate(
    run_dir: Path, challenge: int | None, judge: bool, benchmark: bool, cache_dir: Path | None
) -> EvaluationReport:
    engines = automated_engines()
    cache = FileJudgeCache(cache_dir or project_root() / "results" / "judge_cache")
    gold = load_gold() if benchmark else None
    run = load_run(run_dir)
    if not judge:
        report = evaluate_run(run_dir, challenge=challenge, engines=engines)
        bench = compare_run(run, gold) if gold is not None else None
    else:
        with RouterJudge(get_settings()) as model:
            suite = JudgeSuite(Judge(model, cache=cache), load_metric_config())
            engines.update(suite.engines())
            report = suite.annotate(
                evaluate_run(run_dir, challenge=challenge, engines=engines), run
            )
            bench = (
                compare_run(
                    run,
                    gold,
                    judge=PairwiseJudge(model, cache=cache, samples=load_rules().pairwise_samples),
                )
                if gold is not None
                else None
            )
    return report.model_copy(update={"benchmark": bench, "attribution": attribute(run)})


@app.command()
def main(
    run_dir: Annotated[Path, typer.Argument(help="a run directory (report.md, state.json, trace)")],
    challenge: Annotated[int | None, typer.Option(help="challenge number for the matrix")] = None,
    judge: Annotated[bool, typer.Option("--judge", help="run the LLM judge (live calls)")] = False,
    benchmark: Annotated[
        bool, typer.Option("--benchmark", help="compare with the gold summary")
    ] = False,
    cache_dir: Annotated[Path | None, typer.Option(help="judge cache directory")] = None,
    out: Annotated[Path | None, typer.Option(help="where to write (default: the run)")] = None,
) -> None:
    """Write ``metrics.json`` and ``metrics.md`` for ``run_dir``."""
    try:
        report = _evaluate(run_dir, challenge, judge, benchmark, cache_dir)
    except AraError as exc:
        sys.stderr.write(f"error: {exc.message}\n")
        raise typer.Exit(1) from exc
    json_path, md_path = write_report(report, out or run_dir)
    counts = report.counts()
    sys.stdout.write(f"{md_path}\n{json_path}\n")
    sys.stderr.write(
        f"metrics: {counts['computed']} computed, {counts['pending']} pending, "
        f"{counts['not_available']} not available\n"
    )


if __name__ == "__main__":
    app()
