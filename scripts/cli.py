"""The ``ara`` command line (P25): ``ara research`` and ``ara resume``.

    ara research "Create a comprehensive profile of Microsoft ..." --offline-replay
    ara research "..." --live --urgency urgent --format executive_brief
    ara resume ses_0123456789ab --output-dir results/runs/ses_0123456789ab --offline-replay

**Nothing reaches the network unless you say so.** A run needs exactly one of ``--live`` (real
providers, within the free-tier budget, needs an LLM key) or ``--offline-replay`` (recorded data, no
key; the summary is bannered as such). Neither is an error, not a default, because a default would
decide for you whether to spend a quota.

Progress is printed to stderr as each graph node completes (``--quiet`` silences it); the path of
the run summary is printed to stdout, so ``ara research ... | xargs cat`` works.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any

import typer
from rich.console import Console

from ara.errors import AraError
from ara.models.enums import ReportFormat, Stakeholder, Urgency
from graph.runtime import LIVE, OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult, resume_research, run_research

__all__ = ["app", "main"]

app = typer.Typer(
    name="ara",
    help="ARA-1: autonomous financial research agent.",
    no_args_is_help=True,
    add_completion=False,
)
_err = Console(stderr=True)
_out = Console()


def _mode(live: bool, offline_replay: bool) -> str:
    """Return the run mode, insisting that exactly one was chosen."""
    if live == offline_replay:
        raise typer.BadParameter(
            "choose exactly one of --live (real providers, spends free-tier quota) or "
            "--offline-replay (recorded data, no network, no key)."
        )
    return LIVE if live else OFFLINE_REPLAY


def _progress(quiet: bool) -> Any:
    """Return a node-completion listener that prints one line per node, or ``None``."""
    if quiet:
        return None

    def show(node: str, delta: Mapping[str, Any]) -> None:
        notes = len(delta.get("degradation_notes") or ())
        suffix = f" [yellow]({notes} disclosed)[/yellow]" if notes else ""
        _err.print(f"[green]ok[/green] {node}{suffix}")

    return show


async def _ask(question: str, options: list[str]) -> str:
    """Ask the clarifying question on the terminal and return the reply."""
    _err.print(f"\n[bold]Clarification needed:[/bold] {question}")
    reply: str = await asyncio.to_thread(typer.prompt, "Your choice (number or text)", "1")
    return reply


def _report(result: RunResult) -> None:
    _err.print(f"\nRun [bold]{result.session_id}[/bold] finished.")
    if result.replay_misses:
        _err.print(
            f"[yellow]{len(set(result.replay_misses))} request(s) had no recording and behaved "
            "as an unreachable network (listed in the summary).[/yellow]"
        )
    _err.print(f"Trace: {result.trace_path}")
    _out.print(str(result.summary_path), soft_wrap=True, highlight=False)


def _fail(exc: AraError) -> typer.Exit:
    _err.print(f"[red]error:[/red] {exc.message}")
    return typer.Exit(code=1)


@app.command()
def research(
    query: Annotated[str, typer.Argument(help="The research request, in your own words.")],
    live: Annotated[
        bool, typer.Option("--live", help="Use real providers (needs an LLM key).")
    ] = False,
    offline_replay: Annotated[
        bool, typer.Option("--offline-replay", help="Run on recorded data: no network, no key.")
    ] = False,
    urgency: Annotated[
        Urgency, typer.Option(help="Sets the SLA: 4 h, 1 h or 30 min.")
    ] = Urgency.STANDARD,
    output_format: Annotated[
        ReportFormat | None, typer.Option("--format", help="Deliverable shape.")
    ] = None,
    stakeholder: Annotated[Stakeholder | None, typer.Option(help="Who is asking.")] = None,
    non_interactive: Annotated[
        bool, typer.Option("--non-interactive", help="Assume instead of asking a question.")
    ] = False,
    inject_faults: Annotated[
        str, typer.Option("--inject-faults", help="Failure-injection profile (config/faults.yaml).")
    ] = "off",
    output_dir: Annotated[
        Path | None, typer.Option("--output-dir", help="Where to write the artefacts.")
    ] = None,
    no_memory: Annotated[bool, typer.Option("--no-memory", help="Disable memory.")] = False,
    quiet: Annotated[bool, typer.Option("--quiet", help="No progress output.")] = False,
    progression: Annotated[
        bool,
        typer.Option(
            "--progression", help="Unlock tools by challenges completed (see --completed)."
        ),
    ] = False,
    completed: Annotated[
        int, typer.Option(min=0, max=8, help="Challenges completed, for --progression.")
    ] = 0,
) -> None:
    """Research a question and write the run summary, state and trace."""
    mode = _mode(live, offline_replay)
    options = RunOptions(
        urgency=urgency,
        output_format=output_format,
        stakeholder=stakeholder,
        interactive=not non_interactive,
        mode=mode,
        fault_profile=inject_faults,
        challenges_completed=completed if progression else None,
    )
    try:
        result = asyncio.run(
            run_research(
                query,
                options=options,
                output_dir=output_dir,
                use_memory=not no_memory,
                answer=None if non_interactive else _ask,
                on_update=_progress(quiet),
            )
        )
    except AraError as exc:
        raise _fail(exc) from exc
    _report(result)


@app.command()
def resume(
    session_id: Annotated[str, typer.Argument(help="The session id printed by the original run.")],
    output_dir: Annotated[
        Path, typer.Option("--output-dir", help="The original run's output directory.")
    ],
    live: Annotated[bool, typer.Option("--live")] = False,
    offline_replay: Annotated[bool, typer.Option("--offline-replay")] = False,
    no_memory: Annotated[bool, typer.Option("--no-memory")] = False,
    quiet: Annotated[bool, typer.Option("--quiet")] = False,
) -> None:
    """Resume an interrupted run from its checkpoint."""
    mode = _mode(live, offline_replay)
    try:
        result = asyncio.run(
            resume_research(
                session_id,
                output_dir=output_dir,
                mode=mode,
                use_memory=not no_memory,
                answer=_ask,
                on_update=_progress(quiet),
            )
        )
    except AraError as exc:
        raise _fail(exc) from exc
    _report(result)


def main() -> None:
    """Console-script entry point (``ara``)."""
    app()


if __name__ == "__main__":
    main()
