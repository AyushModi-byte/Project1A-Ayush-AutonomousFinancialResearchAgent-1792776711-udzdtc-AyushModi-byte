"""Recompute the committed metrics from the committed run artefacts and compare (P57).

    python -m scripts.reproduce_metrics [--output results/metrics_reproduction.md]

For each challenge it assembles a run folder from what is committed (``results/challenge_N.md``,
``results/challenge_N.state.json``, ``results/traces/challenge_N.trace.jsonl``), runs the automated
metric engines on it and compares every automated metric with the value in
``results/challenge_N.metrics.json``. The judged metrics and the benchmark need model calls and are
not recomputed; the automated engines are deterministic, so a difference is a finding, not noise.
"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from ara.config import project_root
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run

__all__ = ["app", "compare", "main"]

app = typer.Typer(add_completion=False, help=__doc__)


def compare(root: Path, number: int) -> tuple[int, list[str]]:
    """Return (metrics compared, differences) for challenge ``number``."""
    results = root / "results"
    committed = json.loads(
        (results / f"challenge_{number}.metrics.json").read_text(encoding="utf-8")
    )
    with tempfile.TemporaryDirectory(prefix=f"ara-repro-c{number}-") as tmp:
        folder = Path(tmp)
        shutil.copyfile(results / f"challenge_{number}.md", folder / "report.md")
        shutil.copyfile(results / f"challenge_{number}.state.json", folder / "state.json")
        shutil.copyfile(
            results / "traces" / f"challenge_{number}.trace.jsonl", folder / "trace.jsonl"
        )
        again = evaluate_run(folder, engines=automated_engines(), challenge=number)
    fresh = {o.result.metric_id.value: o.result.value for o in again.outcomes}
    differences: list[str] = []
    compared = 0
    for outcome in committed["outcomes"]:
        if outcome["kind"] != "auto" or outcome["result"]["value"] is None:
            continue
        key, was = outcome["result"]["metric_id"], outcome["result"]["value"]
        now = fresh.get(key)
        compared += 1
        if now is None or abs(float(now) - float(was)) > 1e-6:
            differences.append(f"{key}: committed {was}, recomputed {now}")
    return compared, differences


@app.command()
def main(
    output: Annotated[Path, typer.Option(help="Where to write the report.")] = Path(
        "results/metrics_reproduction.md"
    ),
) -> None:
    """Recompute and compare every challenge; exit 1 on any difference."""
    root = project_root()
    lines = [
        "# Metrics reproduction",
        "",
        "The automated metrics recomputed from the committed run artefacts and compared with the committed "
        "`results/challenge_N.metrics.json`. Judged metrics and the benchmark are not recomputed (they need model calls).",
        "",
        "| challenge | automated metrics compared | differences |",
        "|---|---|---|",
    ]
    failed = False
    for number in range(1, 9):
        compared, diffs = compare(root, number)
        failed = failed or bool(diffs)
        lines.append(f"| {number} | {compared} | {'none' if not diffs else '; '.join(diffs)} |")
    text = "\n".join(lines) + "\n"
    (root / output).write_text(text, encoding="utf-8")
    typer.echo(text)
    if failed:
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
