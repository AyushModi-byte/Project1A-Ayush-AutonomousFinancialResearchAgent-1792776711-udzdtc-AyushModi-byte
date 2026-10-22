r"""Write the Challenge 8 failure log from the traces of the fault-injected runs (P49; ADR-136).

    python -m scripts.export_failure_log --run results/_c8run3=80000008 --run results/_c8run4=7 \\
        --primary 80000008 --output results/challenge_8_failure_log.json

Each ``--run`` is a run directory and the seed it ran with. Every number is counted from that run's
``trace.jsonl`` (``evaluation/failure_log.py``); the AB-2 figure beside it is the evaluator's own,
read from the run's ``metrics.json`` when that exists.
"""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
from typing import Annotated, Any

import typer

from agent.fault_injection import FaultInjector, load_fault_config
from ara.errors import AraError
from evaluation.failure_log import aggregate, build_run_log, load_trace, wilson_interval

__all__ = ["app", "main"]

app = typer.Typer(add_completion=False, help=__doc__)
TARGETS = ("financial_data_api", "sec_filing_search")


def _ab2(run_dir: Path) -> dict[str, Any] | None:
    path = run_dir / "metrics.json"
    if not path.exists():
        return None
    for item in json.loads(path.read_text(encoding="utf-8")).get("outcomes", []):
        result = item.get("result", {})
        if result.get("metric_id") == "AB-2":
            return {
                k: result.get(k) for k in ("value", "inputs_ref", "reason_if_none", "met_target")
            }
    return None


def _quality(run_dir: Path, baseline: float) -> dict[str, Any] | None:
    """The run's research-quality score and its ratio to the Challenge 1 baseline (Resilience)."""
    path = run_dir / "metrics.json"
    if not path.exists():
        return None
    score = json.loads(path.read_text(encoding="utf-8")).get("score", {})
    quality = score.get("quality")
    return {
        "quality": quality,
        "provisional": score.get("quality_provisional"),
        "ratio_to_challenge_1": round(quality / baseline, 4) if quality is not None else None,
        "meets_80_percent": quality is not None and quality > 0.8 * baseline,
    }


def _calibrate(seed: int, strikes: int) -> dict[str, Any]:
    """Draw ``strikes`` seeded attempts per target tool through the injector and count the faults.

    No tool is called and nothing is traced: this measures the injector's own rate, a calibration
    beside the runs' evidence (a run makes only a handful of attempts per tool).
    """
    config = load_fault_config("challenge_8").model_copy(update={"seed": seed})
    gate = FaultInjector(config=config)
    out: dict[str, Any] = {"seed": seed, "strikes_per_tool": strikes}
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        for tool in TARGETS:
            failed = 0
            for _ in range(strikes):
                try:
                    gate.strike(tool)
                except AraError:
                    failed += 1
            out[tool] = {
                "failed": failed,
                "rate": round(failed / strikes, 4),
                "failure_rate_95ci": wilson_interval(failed, strikes),
            }
    return out


def _parse(spec: str) -> tuple[Path, int]:
    path, _, seed = spec.rpartition("=")
    if not path or not seed.isdigit():
        raise typer.BadParameter(f"{spec!r}: expected DIR=SEED")
    return Path(path), int(seed)


@app.command()
def main(
    run: Annotated[list[str], typer.Option("--run", help="DIR=SEED; repeat for each seed.")],
    primary: Annotated[int, typer.Option(help="The seed whose run is the headline run.")],
    output: Annotated[Path, typer.Option(help="Where to write the JSON.")] = Path(
        "results/challenge_8_failure_log.json"
    ),
    strikes: Annotated[int, typer.Option(help="Calibration draws per target tool.")] = 2000,
) -> None:
    """Count each run's attempts and faults from its trace and write the log."""
    parsed = [_parse(spec) for spec in run]
    if primary not in {seed for _, seed in parsed}:
        raise typer.BadParameter(f"--primary {primary} is not one of the seeds given")
    baseline_path = Path("results/quality_baseline.json")
    baseline = float(json.loads(baseline_path.read_text(encoding="utf-8"))["quality"])
    runs: list[dict[str, Any]] = []
    for directory, seed in parsed:
        log = build_run_log(load_trace(directory / "trace.jsonl"), seed=seed)
        log["run_dir"] = str(directory)
        log["error_recovery_ab2"] = _ab2(directory)
        log["quality"] = _quality(directory, baseline)
        runs.append(log)
    document = {
        "challenge": 8,
        "profile": "challenge_8",
        "targets": list(TARGETS),
        "primary_seed": primary,
        "method": (
            "Counted from the runs' own trace spans: attempts (attempt spans), failures "
            "(non-success attempts), injected faults (injected_fault spans), logical calls "
            "(tool_call spans). The injector draws once per attempt, so the failure rate is per "
            "attempt. Real failures are failed attempts minus injected ones."
        ),
        "injector_calibration": _calibrate(primary, strikes),
        "challenge_1_quality_baseline": baseline,
        "runs": runs,
        "aggregate": aggregate(runs, TARGETS),
    }
    output.write_text(json.dumps(document, indent=2, default=str) + "\n", encoding="utf-8")
    typer.echo(f"wrote {output}")


if __name__ == "__main__":
    app()
