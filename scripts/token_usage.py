"""Token and time profile per graph node and per challenge, from the saved run states (P50).

    python -m scripts.token_usage [--results results] [--output results/token_usage_analysis.md]

Every number is read from ``results/challenge_*.state.json``: ``token_usage`` (what each node spent,
as the router billed it), ``budgets`` (the run's allowance and its spend) and ``latency`` (the
milliseconds each node took). Nothing is estimated. Nodes that call no language model have no token
entry, and the records carry billed totals only (the input/output split is zero in them), which the
report says rather than hiding.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Annotated, Any

import typer

__all__ = ["app", "load_runs", "main", "render"]

app = typer.Typer(add_completion=False, help=__doc__)


def load_runs(results: Path) -> dict[str, dict[str, Any]]:
    """Read every ``challenge_*.state.json`` into ``{name: state}``, in challenge order."""
    found = {}
    for path in results.glob("challenge_*.state.json"):
        name = path.name.removesuffix(".state.json")
        found[name] = json.loads(path.read_text(encoding="utf-8"))
    return dict(sorted(found.items(), key=lambda kv: [int(n) for n in re.findall(r"\d+", kv[0])]))


def _tokens(state: dict[str, Any]) -> dict[str, int]:
    return {n: int(u.get("total_tokens", 0)) for n, u in (state.get("token_usage") or {}).items()}


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return out + ["| " + " | ".join(r) + " |" for r in rows]


def render(runs: dict[str, dict[str, Any]]) -> str:
    """Build the report."""
    nodes = sorted({n for s in runs.values() for n in _tokens(s)})
    totals = {name: _tokens(s) for name, s in runs.items()}
    cap = max(int(s["budgets"]["max_tokens"]) for s in runs.values())
    lines = [
        "# Token usage analysis",
        "",
        f"Read from {len(runs)} saved run states (`results/challenge_*.state.json`): the eight "
        "challenge runs and the seeded Challenge 7 run. Tokens are what the router billed per node "
        f"against a per-run allowance of {cap:,}. The input/output split is zero in these records "
        "(only the billed total was kept), so no split is reported. Only the nodes listed below "
        "recorded tokens; every other node has no entry in any record, so whatever else spends "
        "model tokens (the judge, for one) is not in these figures.",
        "",
        "## Tokens per challenge and node",
        "",
    ]
    rows = []
    for name, per in totals.items():
        spent = sum(per.values())
        calls = len(runs[name].get("tool_calls") or [])
        rows.append(
            [
                name,
                *(f"{per.get(n, 0):,}" for n in nodes),
                f"{spent:,}",
                f"{spent / cap:.0%}",
                str(calls),
                f"{spent / calls:,.0f}" if calls else "n/a",
            ]
        )
    lines += _table(["run", *nodes, "total", "of allowance", "tool calls", "tokens/call"], rows)
    grand = sum(sum(p.values()) for p in totals.values())
    by_node = {n: sum(p.get(n, 0) for p in totals.values()) for n in nodes}
    lines += ["", "## Share of all tokens by node", ""]
    lines += _table(
        ["node", "tokens", "share"],
        [
            [n, f"{t:,}", f"{t / grand:.1%}"]
            for n, t in sorted(by_node.items(), key=lambda kv: -kv[1])
        ],
    )
    peak = max(totals, key=lambda k: sum(totals[k].values()))
    top = max(by_node, key=lambda k: by_node[k])
    lines += [
        "",
        "## Findings (computed from the table above)",
        "",
        f"- The `{top}` node spends {by_node[top] / grand:.1%} of all tokens; it is the one a "
        "token optimisation has to start with.",
        f"- The largest run is `{peak}` at {sum(totals[peak].values()):,} tokens "
        f"({sum(totals[peak].values()) / cap:.0%} of the allowance); the mean run is "
        f"{grand / len(totals):,.0f} ({grand / len(totals) / cap:.0%}).",
        f"- {sum(1 for p in totals.values() if sum(p.values()) > cap // 2)} of {len(totals)} runs "
        "used more than half of the allowance.",
        "",
        "## Time per node (seconds)",
        "",
    ]
    stages = sorted({n for s in runs.values() for n in (s.get("latency") or {})})
    time_rows = [
        [name, *(f"{(s.get('latency') or {}).get(n, 0) / 1000:.1f}" for n in stages)]
        for name, s in runs.items()
    ]
    lines += _table(["run", *stages], time_rows)
    slowest = {n: sum((s.get("latency") or {}).get(n, 0) for s in runs.values()) for n in stages}
    worst = max(slowest, key=lambda k: slowest[k])
    lines += [
        "",
        f"The `{worst}` node takes {slowest[worst] / sum(slowest.values()):.0%} of all measured "
        "node time across these runs. Node time includes waiting on providers and rate limits; "
        "it is wall-clock, not compute.",
        "",
    ]
    return "\n".join(lines)


@app.command()
def main(
    results: Annotated[Path, typer.Option(help="Directory with the saved states.")] = Path(
        "results"
    ),
    output: Annotated[Path, typer.Option(help="Where to write the report.")] = Path(
        "results/token_usage_analysis.md"
    ),
) -> None:
    """Write the token and time profile."""
    runs = load_runs(results)
    if not runs:
        raise typer.BadParameter(f"no challenge_*.state.json under {results}")
    output.write_text(render(runs), encoding="utf-8")
    typer.echo(f"wrote {output} from {len(runs)} runs")


if __name__ == "__main__":
    app()
