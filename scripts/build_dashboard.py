"""Build the dashboard and the evaluation report from evaluations (P41).

    python -m scripts.build_dashboard                       # scans results/challenge_*.metrics.json
    python -m scripts.build_dashboard --add replay=path/to/metrics.json

Writes ``results/dashboard.md``, ``results/dashboard.html`` and ``results/evaluation_report.md``.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from ara.config import project_root
from ara.errors import AraError
from evaluation.dashboard import collect, write_dashboard
from evaluation.evaluation_report import render_evaluation_report

__all__ = ["main"]

app = typer.Typer(add_completion=False, help=__doc__)


@app.command()
def main(
    results_dir: Annotated[Path | None, typer.Option(help="where the evaluations are")] = None,
    add: Annotated[
        list[str] | None, typer.Option(help="an extra evaluation as LABEL=path/to/metrics.json")
    ] = None,
    out: Annotated[Path | None, typer.Option(help="where to write (default: results dir)")] = None,
) -> None:
    """Write the dashboard (markdown and HTML) and the evaluation report."""
    folder = results_dir or project_root() / "results"
    extra: list[tuple[str, Path]] = []
    for item in add or []:
        label, _, path = item.partition("=")
        if not label or not path:
            sys.stderr.write(f"--add expects LABEL=path, got {item!r}\n")
            raise typer.Exit(2)
        extra.append((label, Path(path)))
    try:
        entries = collect(folder, extra)
    except AraError as exc:
        sys.stderr.write(f"error: {exc.message}\n")
        raise typer.Exit(1) from exc
    target = out or folder
    md, page = write_dashboard(entries, target)
    report = target / "evaluation_report.md"
    report.write_text(render_evaluation_report(entries), encoding="utf-8")
    sys.stdout.write(f"{md}\n{page}\n{report}\n")
    sys.stderr.write(f"{len(entries)} evaluation(s)\n")


if __name__ == "__main__":
    app()
