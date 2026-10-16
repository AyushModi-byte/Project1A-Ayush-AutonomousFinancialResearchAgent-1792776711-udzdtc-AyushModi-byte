"""The evaluation runner on a real P37 run (offline replay of Challenge 1; P38 acceptance).

The metric engines arrive in P39 and P40, so on this run every metric is reported as pending
with the prompt that delivers it: no number is invented, and the score says it cannot be computed.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from evaluation.run_eval import evaluate_run, main
from evaluation.run_models import OutcomeStatus
from graph.challenges import load_challenge
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult
from scripts.run_challenge import run_challenge

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def c1(tmp_path_factory: pytest.TempPathFactory) -> RunResult:
    return asyncio.run(
        run_challenge(
            query=load_challenge(1).query,
            options=RunOptions(interactive=False, mode=OFFLINE_REPLAY),
            output_dir=tmp_path_factory.mktemp("eval_c1"),
            use_memory=False,
        )
    )


def test_the_runner_evaluates_the_p37_output_with_every_metric_pending(c1: RunResult) -> None:
    report = evaluate_run(c1.output_dir, challenge=1)
    assert report.counts() == {"computed": 0, "pending": 22, "not_available": 0}
    assert report.run.mode == "offline_replay"
    assert report.run.template == "company_profile"
    assert report.run.claims == len(c1.state["verified_claims"]) > 0
    assert all(
        o.status is OutcomeStatus.PENDING and o.result.value is None for o in report.outcomes
    )
    judged = [o for o in report.outcomes if o.kind == "judge"]
    assert {o.pending_prompt for o in judged} == {"P40"}


def test_the_score_is_provisional_with_no_points_invented(c1: RunResult) -> None:
    report = evaluate_run(c1.output_dir, challenge=1)
    assert report.score is not None
    assert report.score.points is None
    assert not report.score.complete
    assert report.score.max_points == 50


def test_the_command_line_writes_metrics_next_to_the_run(c1: RunResult) -> None:
    assert main([str(c1.output_dir), "--challenge", "1"]) == 0
    document = json.loads((c1.output_dir / "metrics.json").read_text("utf-8"))
    assert len(document["outcomes"]) == 22
    md = Path(c1.output_dir / "metrics.md").read_text("utf-8")
    assert "Recorded data: nothing below measures a live system." in md
    assert "PENDING: pending P39" in md
