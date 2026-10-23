"""Replay all eight challenges offline and report what each produced (P57).

    python -m scripts.replay_challenges [--output results/offline_replay_challenges.md]

Each challenge runs on the recorded cassettes with no network and no key, in a temporary folder, with
its own failure profile (Challenge 8's seed is the committed one). The report says, per challenge,
whether the run finished, how long the report is, whether it carries statement tags and a data
limitations section, how many requests had no recording, and how many metrics the in-run evaluator
computed. **A replay is not a live result:** the cassettes hold recorded responses for a few
companies, so a challenge about another company runs with most of its sources missing, and says so.
The point is that every challenge's path through the system works end to end without credentials.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Annotated

import typer

from ara.config import project_root
from graph.challenges import load_challenge
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult, run_research

__all__ = ["app", "main", "replay_all"]

app = typer.Typer(add_completion=False, help=__doc__)
CHALLENGES = range(1, 9)


async def _one(number: int) -> tuple[int, RunResult | None, str]:
    spec = load_challenge(number)
    options = RunOptions(interactive=False, mode=OFFLINE_REPLAY, fault_profile=spec.faults)
    with tempfile.TemporaryDirectory(prefix=f"ara-replay-c{number}-") as tmp:
        try:
            result = await run_research(
                spec.query, options=options, output_dir=Path(tmp), use_memory=False
            )
        except Exception as exc:  # noqa: BLE001 - the report must name a failing challenge, not stop
            return number, None, f"{type(exc).__name__}: {str(exc)[:120]}"
        report = (Path(tmp) / "report.md").read_text(encoding="utf-8")
        tags = sum(
            report.count(t) for t in ("FACT", "CALCULATION", "INTERPRETATION", "UNCERTAINTY")
        )
        note = (
            f"{len(report.split()):,} words; {tags} tags; "
            f"data limitations: {'yes' if 'Data Limitations' in report else 'NO'}; "
            f"unrecorded requests: {len(set(result.replay_misses))}; "
            f"in-run metrics: {len(result.state.get('metrics', {}))}"
        )
        return number, result, note


async def replay_all() -> list[tuple[int, RunResult | None, str]]:
    """Run the eight challenges one after another."""
    return [await _one(n) for n in CHALLENGES]


@app.command()
def main(
    output: Annotated[Path, typer.Option(help="Where to write the report.")] = Path(
        "results/offline_replay_challenges.md"
    ),
) -> None:
    """Replay every challenge offline and write the report."""
    rows = asyncio.run(replay_all())
    lines = [
        "# Offline replay of all eight challenges",
        "",
        "Recorded cassettes only: no network, no key. A replay is not a live result; the cassettes cover a few "
        "companies, so challenges about other companies run with most sources missing and say so in the report.",
        "",
        "| challenge | finished | what the run produced |",
        "|---|---|---|",
    ]
    for number, result, note in rows:
        lines.append(f"| {number} | {'yes' if result is not None else '**NO**'} | {note} |")
    text = "\n".join(lines) + "\n"
    (project_root() / output).write_text(text, encoding="utf-8")
    typer.echo(text)
    if any(r is None for _, r, _ in rows):
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
