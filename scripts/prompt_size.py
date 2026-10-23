"""Size of the executor system prompt, all tools listed versus the step candidates only (P51).

    python -m scripts.prompt_size [--results results] [--output results/prompt_size.md]

The executor sends its system prompt on every model turn. This opens the real 12-tool registry (no
network, no key, nothing is called), renders the prompt for each plan step of the saved runs
(``results/challenge_*.state.json``) both ways, and weighs each step by the turns it took in the
matching trace (``results/traces``: one ``thought`` span per turn). Token counts are the project's
heuristic counter (3.5 characters per token); they are an estimate of input size, not the billed
figure, which the router records only as a total (``scripts.token_usage``).
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
from collections import Counter
from pathlib import Path
from typing import Annotated, Any

import typer

from agent.exec_prompt import build_system_prompt
from agent.rule_reasoner import RuleReasoner
from ara.config import project_root
from graph.runtime import OFFLINE_REPLAY, RunOptions
from graph.wiring import WiringSpec, open_runtime
from memory.context_tokens import HeuristicCounter
from scripts.offline_replay import offline_settings
from tools.tool_registry import ToolRegistry

__all__ = ["app", "main", "measure", "render"]

app = typer.Typer(add_completion=False, help=__doc__)
COUNTER = HeuristicCounter()


def _turns(trace: Path) -> Counter[str]:
    """Model turns per step id: one ``thought`` span per turn, named ``<step>#<iteration>``."""
    turns: Counter[str] = Counter()
    for line in trace.read_text(encoding="utf-8").splitlines():
        span = json.loads(line)
        if span["kind"] == "thought":
            turns[span["name"].rsplit("#", 1)[0]] += 1
    return turns


def measure(registry: ToolRegistry, results: Path) -> list[dict[str, Any]]:
    """Return, per saved run, the turns and the system-prompt tokens spent both ways."""
    rows = []
    for state_path in sorted(results.glob("challenge_*.state.json")):
        name = state_path.name.removesuffix(".state.json")
        trace = results / "traces" / f"{name}.trace.jsonl"
        if not trace.exists():
            continue
        steps = json.loads(state_path.read_text(encoding="utf-8")).get("plan", {}).get("steps", [])
        turns = _turns(trace)
        full = narrow = used = 0
        for step in steps:
            count = turns.get(step["step_id"], 0)
            if not count:
                continue
            all_tools = COUNTER.count(
                build_system_prompt(registry, calls_left=40, max_iterations=3)
            )
            candidates = COUNTER.count(
                build_system_prompt(
                    registry,
                    calls_left=40,
                    max_iterations=3,
                    only=tuple(step["tool_candidates"]),
                )
            )
            full, narrow, used = full + all_tools * count, narrow + candidates * count, used + count
        rows.append({"run": name, "turns": used, "full": full, "narrow": narrow})
    return rows


def render(rows: list[dict[str, Any]], registry: ToolRegistry) -> str:
    """The report: per-run table and the totals."""
    empty = COUNTER.count(build_system_prompt(registry, calls_left=40, max_iterations=3, only=()))
    full_one = COUNTER.count(build_system_prompt(registry, calls_left=40, max_iterations=3))
    tools = len(registry.available_names())
    total_full, total_narrow = sum(r["full"] for r in rows), sum(r["narrow"] for r in rows)
    out = [
        "# Executor system prompt size",
        "",
        f"Counter: {COUNTER.name}. Registry: {tools} callable tools. The prompt without any tool "
        f"list is {empty} tokens; with all {tools} tools it is {full_one}. Turns are the "
        "`thought` spans of each saved trace.",
        "",
        "| run | turns | all tools (tokens sent) | step candidates only | saved | share |",
        "|---|---|---|---|---|---|",
    ]
    for r in rows:
        saved = r["full"] - r["narrow"]
        share = f"{saved / r['full']:.0%}" if r["full"] else "-"
        out.append(
            f"| {r['run']} | {r['turns']} | {r['full']:,} | {r['narrow']:,} | {saved:,} | {share} |"
        )
    saved = total_full - total_narrow
    out += [
        f"| **total** | {sum(r['turns'] for r in rows)} | {total_full:,} | {total_narrow:,} | "
        f"{saved:,} | {saved / total_full:.0%} |",
        "",
        "Estimated input tokens only; the saved figure is the system prompt, not the whole turn.",
    ]
    return "\n".join(out) + "\n"


async def _registry() -> tuple[Any, ToolRegistry]:
    tmp = Path(tempfile.mkdtemp(prefix="ara-promptsize-"))
    settings = offline_settings()
    spec = WiringSpec(
        settings=settings,
        options=RunOptions(mode=OFFLINE_REPLAY, interactive=False),
        query="size probe",
        session_id="ses_probe",
        trace_id="tr_probe",
        output_dir=tmp,
        data_dir=tmp / "data",
        chroma_dir=tmp / "chroma",
        reasoner=RuleReasoner(),
        use_memory=False,
    )
    async with open_runtime(spec) as rt:
        return None, rt.registry


@app.command()
def main(
    results: Annotated[Path, typer.Option(help="Folder with the saved runs.")] = Path("results"),
    output: Annotated[Path, typer.Option(help="Where to write the report.")] = Path(
        "results/prompt_size.md"
    ),
) -> None:
    """Write the report."""
    root = project_root()
    _, registry = asyncio.run(_registry())
    text = render(measure(registry, root / results), registry)
    (root / output).write_text(text, encoding="utf-8")
    typer.echo(re.sub(r"\n+$", "", text))


if __name__ == "__main__":
    app()
