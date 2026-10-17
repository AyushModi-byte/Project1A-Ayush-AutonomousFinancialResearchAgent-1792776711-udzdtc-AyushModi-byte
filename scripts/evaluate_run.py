"""Evaluate a finished run: the automated metrics and the judge (P38-P40).

    python -m scripts.evaluate_run <run-dir> --challenge 1            # automated metrics only
    python -m scripts.evaluate_run <run-dir> --challenge 1 --judge    # plus the LLM judge (keys)

``--judge`` calls the free-tier models on the ``judge`` route (about 27 calls for one run: nine
rubrics, three samples each) and caches every judgment under ``--cache-dir`` (default
``results/judge_cache``), so a repeated evaluation of the same run makes no call. Without keys the
judge metrics stay pending and say so.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from ara.config import get_settings, project_root
from ara.errors import AraError
from evaluation.judge import FileJudgeCache, Judge
from evaluation.judge_engines import JudgeSuite
from evaluation.metric_config import load_metric_config
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run, write_report
from evaluation.run_models import load_run
from scripts.judge_router import RouterJudge

__all__ = ["main"]

app = typer.Typer(add_completion=False, help=__doc__)


@app.command()
def main(
    run_dir: Annotated[Path, typer.Argument(help="a run directory (report.md, state.json, trace)")],
    challenge: Annotated[int | None, typer.Option(help="challenge number for the matrix")] = None,
    judge: Annotated[bool, typer.Option("--judge", help="run the LLM judge (live calls)")] = False,
    cache_dir: Annotated[Path | None, typer.Option(help="judge cache directory")] = None,
    out: Annotated[Path | None, typer.Option(help="where to write (default: the run)")] = None,
) -> None:
    """Write ``metrics.json`` and ``metrics.md`` for ``run_dir``."""
    engines = automated_engines()
    suite: JudgeSuite | None = None
    try:
        if judge:
            with RouterJudge(get_settings()) as model:
                suite = JudgeSuite(
                    Judge(
                        model,
                        cache=FileJudgeCache(
                            cache_dir or project_root() / "results" / "judge_cache"
                        ),
                    ),
                    load_metric_config(),
                )
                engines.update(suite.engines())
                report = evaluate_run(run_dir, challenge=challenge, engines=engines)
                report = suite.annotate(report, load_run(run_dir))
        else:
            report = evaluate_run(run_dir, challenge=challenge, engines=engines)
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
