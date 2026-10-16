"""Run a challenge (or any query) end to end and write its artefacts (P37).

    python scripts/run_challenge.py --challenge 1 --offline-replay
    python scripts/run_challenge.py --query "Describe Tesla." --offline-replay --format risk_alert
    python scripts/run_challenge.py --challenge 8 --live --seed 7

The generic runner behind P42-P49. It takes a challenge number (the query and default failure
profile come from ``config/challenges.yaml``) or a free query, a mode (``--live`` for real providers
within the free-tier budget, ``--offline-replay`` for the recorded cassettes), a seed for the
failure injector, an injection profile, report options and an output directory, runs the graph, and
writes into that directory: ``report.md``, ``trace.jsonl``, ``state.json``, ``run_summary.md`` and
the charts under ``assets/``.

**Nothing reaches the network unless you say so.** Exactly one of ``--live`` and
``--offline-replay`` is required; an offline replay says so on the report and the summary, and a
replayed report is never a live result.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from ara.config import project_root
from ara.errors import AraError
from ara.models.enums import ReportFormat, Stakeholder, Urgency
from graph.challenges import load_challenge
from graph.runtime import RunOptions
from scripts.cli import _ask, _mode, _progress
from scripts.research_run import RunResult, run_research

__all__ = ["app", "main", "run_challenge"]

app = typer.Typer(
    name="run_challenge",
    help="Run a challenge or a free query end to end and write report, trace and state.",
    add_completion=False,
)
_err = Console(stderr=True)
_out = Console()


def default_dir(label: str, mode: str) -> Path:
    """Return ``results/runs/<label>_<mode>`` under the repository."""
    return project_root() / "results" / "runs" / f"{label}_{mode}"


async def run_challenge(
    *,
    query: str,
    options: RunOptions,
    output_dir: Path,
    use_memory: bool = True,
    quiet: bool = True,
) -> RunResult:
    """Run ``query`` under ``options`` into ``output_dir`` (the library entry the script wraps)."""
    return await run_research(
        query,
        options=options,
        output_dir=output_dir,
        use_memory=use_memory,
        answer=None if not options.interactive else _ask,
        on_update=_progress(quiet),
    )


@app.command()
def main(
    challenge: Annotated[
        int | None, typer.Option("--challenge", help="Challenge number (config/challenges.yaml).")
    ] = None,
    query: Annotated[str | None, typer.Option("--query", help="A free query instead.")] = None,
    live: Annotated[
        bool, typer.Option("--live", help="Real providers (needs an LLM key).")
    ] = False,
    offline_replay: Annotated[
        bool, typer.Option("--offline-replay", help="Recorded data: no network, no key.")
    ] = False,
    seed: Annotated[
        int | None, typer.Option("--seed", help="Seed for the failure injector's RNG.")
    ] = None,
    inject_faults: Annotated[
        str | None,
        typer.Option("--inject-faults", help="Injection profile (default: the challenge's)."),
    ] = None,
    output_format: Annotated[
        ReportFormat | None, typer.Option("--format", help="Deliverable shape.")
    ] = None,
    urgency: Annotated[Urgency, typer.Option(help="Sets the SLA.")] = Urgency.STANDARD,
    stakeholder: Annotated[Stakeholder | None, typer.Option(help="Who is asking.")] = None,
    output_dir: Annotated[
        Path | None, typer.Option("--output-dir", help="Where to write the artefacts.")
    ] = None,
    no_memory: Annotated[bool, typer.Option("--no-memory", help="Disable memory.")] = False,
    interactive: Annotated[
        bool, typer.Option("--interactive", help="May ask the one clarifying question.")
    ] = False,
    quiet: Annotated[bool, typer.Option("--quiet", help="No progress output.")] = False,
) -> None:
    """Run challenge ``--challenge N`` (or ``--query``) and write its artefacts."""
    if (challenge is None) == (query is None):
        raise typer.BadParameter("give exactly one of --challenge and --query.")
    mode = _mode(live, offline_replay)
    try:
        if challenge is not None:
            spec = load_challenge(challenge)
            text, label, profile = spec.query, f"challenge_{challenge}", spec.faults
        else:
            assert query is not None  # noqa: S101 - one of the two was checked above
            text, label, profile = query, "query", "off"
        options = RunOptions(
            urgency=urgency,
            output_format=output_format,
            stakeholder=stakeholder,
            interactive=interactive,
            mode=mode,
            fault_profile=inject_faults or profile,
            seed=seed,
        )
        result = asyncio.run(
            run_challenge(
                query=text,
                options=options,
                output_dir=output_dir or default_dir(label, mode),
                use_memory=not no_memory,
                quiet=quiet,
            )
        )
    except AraError as exc:
        _err.print(f"[red]error:[/red] {exc.message}")
        raise typer.Exit(code=1) from exc
    _err.print(f"\nRun [bold]{result.session_id}[/bold] finished; artefacts in {result.output_dir}")
    for name in ("report.md", "trace.jsonl", "state.json", "run_summary.md"):
        if (result.output_dir / name).exists():
            _out.print(str(result.output_dir / name), soft_wrap=True, highlight=False)


if __name__ == "__main__":
    app()
