"""Before/after report for the optimization pass (P51).

    python -m scripts.compare_runs results/_c1run12 results/_p51_c1 --output results/evaluation_report_v2.md

Reads two run folders (``metrics.json``, ``state.json``, ``trace.jsonl``) and writes the metric table,
the token and time profile and the plan shape of each. Every number is read from those files. The two
runs are live runs on different days with a model-written plan, so the report states what differs
between them; it does not attribute a difference to a change that the runs do not isolate.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer

__all__ = ["app", "compare", "main"]

app = typer.Typer(add_completion=False, help=__doc__)


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _metrics(run: Path) -> dict[str, float | None]:
    outcomes = _json(run / "metrics.json")["outcomes"]
    return {o["result"]["metric_id"]: o["result"]["value"] for o in outcomes}


def _profile(run: Path) -> dict[str, Any]:
    state = _json(run / "state.json")
    spans = [json.loads(x) for x in (run / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    tokens = {n: int(u.get("total_tokens", 0)) for n, u in (state.get("token_usage") or {}).items()}
    turns = sum(1 for s in spans if s["kind"] == "thought")
    verifier_ms = sum(s["latency_ms"] for s in spans if s["attrs"].get("node") == "verifier")
    appendix = state.get("verification_appendix") or {}
    return {
        "tokens": tokens,
        "total": sum(tokens.values()),
        "executor": tokens.get("executor", 0),
        "turns": turns,
        "per_turn": round(tokens.get("executor", 0) / turns) if turns else 0,
        "steps": sum(1 for s in spans if s["kind"] == "step"),
        "calls": sum(1 for s in spans if s["kind"] == "tool_call"),
        "planner": tokens.get("planner", 0),
        "claims": len(state.get("claims", [])),
        "verified": len(state.get("verified_claims", [])),
        "verifier_s": round(verifier_ms / 1000, 1),
        "passes": appendix.get("attempts"),
    }


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.3f}".rstrip("0").rstrip(".")


def compare(before: Path, after: Path) -> str:
    """The report text for two run folders."""
    mb, ma = _metrics(before), _metrics(after)
    pb, pa = _profile(before), _profile(after)
    rows = [
        "| metric | before | after | change |",
        "|---|---|---|---|",
    ]
    for key in sorted(set(mb) | set(ma)):
        x, y = mb.get(key), ma.get(key)
        change = (
            ""
            if x == y
            else ("not evaluable on one side" if x is None or y is None else f"{y - x:+.3f}")
        )
        rows.append(f"| {key} | {_fmt(x)} | {_fmt(y)} | {change} |")
    shape = [
        "| what | before | after |",
        "|---|---|---|",
        f"| plan steps / tool calls / executor turns | {pb['steps']} / {pb['calls']} / {pb['turns']} | {pa['steps']} / {pa['calls']} / {pa['turns']} |",
        f"| planner tokens (0 = template plan, no model call) | {pb['planner']:,} | {pa['planner']:,} |",
        f"| executor tokens | {pb['executor']:,} | {pa['executor']:,} |",
        f"| executor tokens per turn | {pb['per_turn']:,} | {pa['per_turn']:,} |",
        f"| all billed tokens | {pb['total']:,} | {pa['total']:,} |",
        f"| claims drafted / surviving verification | {pb['claims']} / {pb['verified']} | {pa['claims']} / {pa['verified']} |",
        f"| verification passes | {pb['passes']} | {pa['passes']} |",
        f"| verifier node time (s) | {pb['verifier_s']} | {pa['verifier_s']} |",
    ]
    return (
        "\n".join(
            [
                "# Evaluation report v2 (P51)",
                "",
                f"Before: `{before.as_posix()}`. After: `{after.as_posix()}`. Both are live Challenge 1 runs; the metrics are the 22 "
                "of `evaluation/metric_specs.yaml` as the runner computed them, with no definition or threshold changed.",
                "",
                "## Run shape and cost",
                "",
                *shape,
                "",
                "The runs differ in more than the code: the plan is model-written in one and a template in the other (rows 1 and 2), "
                "memory held more runs by the second, and the providers answered on different days. The per-turn row is the fairest "
                "single comparison; the totals are not like for like.",
                "",
                "## Metrics",
                "",
                *rows,
                "",
                "A blank change means identical values. `n/a` means the metric could not be evaluated for that run "
                "(for example a section the plan did not produce).",
                "",
            ]
        )
        + "\n"
    )


@app.command()
def main(
    before: Annotated[Path, typer.Argument(help="The earlier run folder.")],
    after: Annotated[Path, typer.Argument(help="The later run folder.")],
    output: Annotated[Path, typer.Option(help="Where to write the report.")] = Path(
        "results/evaluation_report_v2.md"
    ),
) -> None:
    """Write the before/after report."""
    output.write_text(compare(before, after), encoding="utf-8")
    typer.echo(f"wrote {output}")


if __name__ == "__main__":
    app()
