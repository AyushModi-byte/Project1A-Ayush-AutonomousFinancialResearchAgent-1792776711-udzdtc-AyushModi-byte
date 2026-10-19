"""The evaluation runner and the automated metrics on a real P37 run (Challenge 1 replay).

P39 acceptance: every automated metric is computed on the P37 output, or says why it cannot be; the
judge metrics (P40) are pending and carry no value. The replay is historical data, so no assertion
is about what Microsoft earned: they are about the pipeline's own bookkeeping - every statement
traces to a record, every citation points at the evidence, the counts agree with the state.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from ara.models.enums import MetricID
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run, main
from evaluation.run_models import EvaluationReport, OutcomeStatus
from graph.challenges import load_challenge
from graph.runtime import OFFLINE_REPLAY, RunOptions
from scripts.research_run import RunResult
from scripts.run_challenge import run_challenge

pytestmark = pytest.mark.slow

JUDGE_ONLY = {MetricID.AD_1, MetricID.CS_1, MetricID.CS_3, MetricID.AB_3}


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


@pytest.fixture(scope="module")
def evaluated(c1: RunResult) -> EvaluationReport:
    return evaluate_run(c1.output_dir, challenge=1, engines=automated_engines())


def value(report: EvaluationReport, metric: MetricID) -> float | None:
    return report.outcome(metric).result.value


def test_every_automated_metric_is_computed_or_says_why_and_only_judge_ones_are_pending(
    evaluated: EvaluationReport,
) -> None:
    pending = {o.result.metric_id for o in evaluated.outcomes if o.status is OutcomeStatus.PENDING}
    assert pending == JUDGE_ONLY
    for item in evaluated.outcomes:
        if item.status is OutcomeStatus.NOT_AVAILABLE:
            assert item.result.reason_if_none
        if item.status is OutcomeStatus.COMPUTED:
            assert item.result.value is not None
            assert item.result.inputs_ref
    unavailable = {
        o.result.metric_id for o in evaluated.outcomes if o.status is OutcomeStatus.NOT_AVAILABLE
    }
    assert unavailable == {MetricID.CO_4, MetricID.AD_4}  # no 10-K risk text; no outlook section


def test_the_judged_parts_of_the_auto_plus_judge_metrics_are_marked_pending_p40(
    evaluated: EvaluationReport,
) -> None:
    for metric in (MetricID.FA_3, MetricID.CS_2, MetricID.CS_4):
        item = evaluated.outcome(metric)
        assert item.status is OutcomeStatus.COMPUTED
        assert item.pending_prompt == "P40"


def test_the_pipeline_s_bookkeeping_is_consistent_with_the_state(
    evaluated: EvaluationReport,
) -> None:
    assert value(evaluated, MetricID.FA_5) == 0.0  # every statement traces to a record
    assert value(evaluated, MetricID.FA_2) == 1.0  # every citation matches its evidence
    assert value(evaluated, MetricID.FA_1) == 1.0  # every figure matches the record it cites
    assert value(evaluated, MetricID.FA_3) == 1.0
    assert value(evaluated, MetricID.FA_4) == 1.0
    assert value(evaluated, MetricID.CO_1) == 1.0  # every required section, one a disclosed gap
    # Five of six checks always hold; length can miss by a few words when every droppable block is
    # already gone and the mandatory disclosure sections alone exceed the page target (TD-216).
    assert (value(evaluated, MetricID.CS_4) or 0.0) >= 5 / 6
    calculations = value(evaluated, MetricID.AD_3)
    assert calculations is not None
    assert calculations > 0


def test_the_measurements_say_what_the_replay_could_not_show(evaluated: EvaluationReport) -> None:
    assert value(evaluated, MetricID.AB_4) == 0.0  # memory was off
    assert "memory=off" in (evaluated.outcome(MetricID.AB_4).result.inputs_ref or "")
    assert value(evaluated, MetricID.AB_2) == 0.0  # the two news failures were not recoverable
    assert value(evaluated, MetricID.CO_2) == 2.0  # structured data and filings only
    assert evaluated.outcome(MetricID.CO_2).result.met_target is False
    assert evaluated.outcome(MetricID.CO_3).result.met_target is True
    ab5 = value(evaluated, MetricID.AB_5)
    assert ab5 is not None
    assert 0 < ab5 < 300


def test_the_score_uses_the_computed_metrics_and_is_still_provisional(
    evaluated: EvaluationReport,
) -> None:
    score = evaluated.score
    assert score is not None
    assert score.points is not None
    assert 0 < score.points <= score.max_points
    assert score.quality is not None
    assert not score.complete
    assert score.quality_provisional
    assert {m for d in score.dimensions for m in d.missing} >= JUDGE_ONLY


def test_an_uncited_claim_added_to_the_real_report_is_found_by_fa_5(
    c1: RunResult, tmp_path: Path
) -> None:
    copy = tmp_path / "run"
    ignored = shutil.ignore_patterns("*.sqlite", "data", "assets")
    shutil.copytree(c1.output_dir, copy, ignore=ignored)
    state = json.loads((copy / "state.json").read_text("utf-8"))
    block = state["final_report"]["sections"][0]["blocks"][0]
    block["statements"].append(
        {
            "text": "ACME will triple its sales.",
            "kind": "FACT",
            "evidence_ids": [],
            "calc_ids": [],
            "claim_id": "CL_INJECTED",
            "assumptions": [],
            "confidence": 1.0,
        }
    )
    (copy / "state.json").write_text(json.dumps(state), encoding="utf-8")
    report = evaluate_run(copy, engines=automated_engines())
    assert value(report, MetricID.FA_5) == 1.0
    assert "CL_INJECTED" in (report.outcome(MetricID.FA_5).result.inputs_ref or "")


def test_the_command_line_writes_metrics_next_to_the_run(c1: RunResult) -> None:
    assert main([str(c1.output_dir), "--challenge", "1"]) == 0
    document = json.loads((c1.output_dir / "metrics.json").read_text("utf-8"))
    assert len(document["outcomes"]) == 22
    statuses = [o["status"] for o in document["outcomes"]]
    assert statuses.count("pending") == 4
    assert statuses.count("computed") == 16
    md = (c1.output_dir / "metrics.md").read_text("utf-8")
    assert "Recorded data: nothing below measures a live system." in md
    assert "PENDING: pending P40" in md
