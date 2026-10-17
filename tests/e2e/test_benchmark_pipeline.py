"""P41 acceptance: the benchmark, attribution and dashboard pipeline on a real P37 run.

The packaged gold summaries are NOT_AUTHORED stubs, so every gold-based metric must say so rather
than produce a number; attribution, the dashboard and the evaluation report must still work.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from evaluation.attribution import attribute
from evaluation.benchmarks.compare import compare_run
from evaluation.benchmarks.loader import load_gold
from evaluation.dashboard import DashboardEntry, render_html, render_markdown, write_dashboard
from evaluation.evaluation_report import render_evaluation_report
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run
from evaluation.run_models import load_run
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
            output_dir=tmp_path_factory.mktemp("bench_c1"),
            use_memory=False,
        )
    )


def test_gold_metrics_are_not_available_while_the_stubs_are_not_authored(c1: RunResult) -> None:
    report = compare_run(load_run(c1.output_dir), load_gold())
    assert report.ticker == "MSFT"
    assert report.gold_status == "NOT_AUTHORED"
    assert [r.metric for r in report.results] == ["BM-1", "BM-2", "BM-3", "BM-4", "BM-5"]
    for item in report.results:
        assert item.value is None
        assert "NOT AUTHORED" in (item.reason_if_none or "")


def test_attribution_of_the_real_run_adds_up(c1: RunResult) -> None:
    attr = attribute(load_run(c1.output_dir))
    assert attr.claims > 0
    assert attr.cited_evidence == sum(t.cited for t in attr.tools)
    assert sum(t.share_of_cited or 0 for t in attr.tools) == pytest.approx(1.0)
    for tool in attr.tools:
        assert tool.cited <= tool.evidence
        assert tool.claims_supported <= attr.claims
    for strategy in attr.strategies:
        assert strategy.carried <= strategy.produced


def test_dashboard_and_report_render_from_the_real_run(c1: RunResult, tmp_path: Path) -> None:
    run = load_run(c1.output_dir)
    report = evaluate_run(c1.output_dir, challenge=1, engines=automated_engines()).model_copy(
        update={"benchmark": compare_run(run, load_gold()), "attribution": attribute(run)}
    )
    entries = [DashboardEntry("replay", report, "metrics.json")]
    md = render_markdown(entries)
    assert "| Challenge 1 | replay |" in md
    assert "NOT_AUTHORED: 0 of 5 computed" in md
    assert "offline_replay" in md
    assert render_html(entries).startswith("<!doctype html>")
    written = write_dashboard(entries, tmp_path)
    assert all(p.is_file() for p in written)
    text = render_evaluation_report(entries)
    assert "offline replays of recorded data" in text
    assert "NOT_AUTHORED" in text
    assert "### Attribution" in text
