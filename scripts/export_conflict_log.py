"""Export a run's conflict log as JSON (P46, Challenge 5).

    python -m scripts.export_conflict_log <run-dir> --output results/challenge_5_conflict_log.json

The log is rebuilt from the run's ``state.json`` with the same function the report uses
(:func:`agent.draft_investigation.build_log`), so the file and the report's conflict table cannot
disagree. It adds what the conflict detector and the resolution protocol recorded in the run
(usually nothing for a claim-versus-filings contradiction, and the file says so) and the
triangulations of the figures the claims were tested against.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any

import typer

from agent.draft_config import load_drafter_config
from agent.draft_format import citation_for
from agent.draft_inquiry_log import build_log
from ara.models.evidence import Evidence
from ara.models.synthesis import CalcRecord
from evaluation.run_models import load_run

__all__ = ["export", "main"]

app = typer.Typer(add_completion=False, help=__doc__)


def export(run_dir: Path) -> dict[str, Any]:
    """Return the conflict log of the run in ``run_dir`` as a JSON-ready mapping."""
    run = load_run(run_dir)
    state = run.state
    evidence = [Evidence.model_validate(e) for e in state.get("evidence", [])]
    live = [e for e in evidence if citation_for(e) is not None]
    calcs = {c["calc_id"]: CalcRecord.model_validate(c) for c in state.get("calculations", [])}
    log = build_log(live, calcs, {e.evidence_id: e for e in evidence}, load_drafter_config())
    detector = {
        "conflicts": state.get("conflicts", []),
        "resolutions": state.get("resolutions", []),
    }
    return {
        "run": str(run_dir),
        "query": state.get("query_raw"),
        "method": (
            "Each entry is a news sentence matching a configured cue (config/drafter.yaml, "
            "investigation). 'operating' claims are tested against the engine's growth records; "
            "'market' claims (price, valuation, sentiment) are not testable from filings."
        ),
        "claims": [asdict(e) for e in log],
        "detector": detector,
        "detector_note": (
            "The conflict detector compares records of the same metric and period; it recorded "
            f"{len(detector['conflicts'])} conflict(s) and {len(detector['resolutions'])} "
            "resolution(s) in this run."
        ),
        "triangulations": [
            {k: t.get(k) for k in ("entity_id", "metric", "independent_origins", "agreed", "note")}
            for t in state.get("triangulations", [])
        ],
    }


@app.command()
def main(
    run_dir: Annotated[Path, typer.Argument(help="A finished run directory.")],
    output: Annotated[Path, typer.Option(help="Where to write the JSON.")] = Path(
        "results/challenge_5_conflict_log.json"
    ),
) -> None:
    """Write the run's conflict log."""
    data = export(run_dir)
    output.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    typer.echo(f"{len(data['claims'])} claim(s) logged -> {output}")


if __name__ == "__main__":
    app()
