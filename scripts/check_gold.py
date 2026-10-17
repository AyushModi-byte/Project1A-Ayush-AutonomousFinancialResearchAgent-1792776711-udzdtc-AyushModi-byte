"""Validate the gold benchmark summaries (P41): ``python -m scripts.check_gold [directory]``.

Prints one line per summary (AUTHORED or NOT_AUTHORED) and every problem found; exits 1 on any.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import typer

from ara.errors import EvaluationError
from evaluation.benchmarks.loader import GOLD_DIR, load_gold

__all__ = ["main"]

app = typer.Typer(add_completion=False, help=__doc__)


@app.command()
def main(
    directory: Annotated[Path | None, typer.Argument(help="gold directory")] = None,
) -> None:
    """Validate every gold summary under ``directory`` (default: the packaged ``gold/``)."""
    try:
        gold = load_gold(directory or GOLD_DIR)
    except EvaluationError as exc:
        sys.stderr.write(f"{exc.message}\n".replace("; ", "\n  "))
        raise typer.Exit(1) from exc
    for ticker, summary in sorted(gold.summaries.items()):
        sys.stdout.write(f"{ticker}: {summary.status.value} ({len(summary.key_facts)} facts)\n")
    waiting = [t for t, s in gold.summaries.items() if s.status.value == "NOT_AUTHORED"]
    sys.stdout.write(
        "OK"
        + (f" ({len(waiting)} still to author: {', '.join(sorted(waiting))})" if waiting else "")
        + "\n"
    )


if __name__ == "__main__":
    app()
