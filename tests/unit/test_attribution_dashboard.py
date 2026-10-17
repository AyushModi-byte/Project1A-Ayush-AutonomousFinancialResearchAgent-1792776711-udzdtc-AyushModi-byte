"""Attribution and the dashboard / evaluation report on hand-built evaluations (P41)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ara.errors import EvaluationError
from evaluation.attribution import attribute
from evaluation.benchmarks.compare import compare_run
from evaluation.benchmarks.loader import load_gold
from evaluation.dashboard import (
    DashboardEntry,
    collect,
    latest_per_challenge,
    render_html,
    render_markdown,
    write_dashboard,
)
from evaluation.evaluation_report import render_evaluation_report
from evaluation.metrics import automated_engines
from evaluation.run_eval import evaluate_run, write_report
from evaluation.run_models import EvaluationReport, RunArtifacts
from tests.unit.eval_runs import claim, evidence, para, run, section, stmt

THREAD_TEXT = "ACME revenue rose 10.0% in FY2025 [E1]."
INSIGHT_TEXT = "Margins narrowed while revenue grew [E2]."


def attribution_run() -> RunArtifacts:
    return run(
        evidence_records=[
            evidence("E1", tool="financial_data_api"),
            evidence("E2", tool="financial_data_api"),
            evidence("E3", tool="sec_filing_search", doc_type="10-K", text="risk"),
            evidence("E4", tool="web_search", doc_type="web_page", text="unused page"),
        ],
        sections=[
            section(
                "financial_analysis",
                para(stmt(THREAD_TEXT, ev=("E1",)), stmt(INSIGHT_TEXT, ev=("E2",))),
                para(stmt("A filing risk [E3].", ev=("E3",))),
            )
        ],
        claims=[
            claim("c1", "x", ev=("E1",)),
            claim("c2", "y", ev=("E1", "E3")),
            claim("c3", "z", ev=("E3",)),
            claim("c4", "w", ev=("E2",)),
        ],
        bundle={
            "threads": [
                {
                    "thread_id": "t1",
                    "thesis": THREAD_TEXT,
                    "nodes": [{"evidence_ids": ["E1"]}],
                },
                {"thread_id": "t2", "thesis": "Never shown.", "nodes": [{"evidence_ids": ["E4"]}]},
            ],
            "insights": [
                {
                    "insight_id": "i1",
                    "rule": "margin_pressure",
                    "statement": INSIGHT_TEXT,
                    "evidence_ids": ["E2"],
                    "premises": [],
                },
                {
                    "insight_id": "i2",
                    "rule": "trend_inflection",
                    "statement": "Not in the report.",
                    "evidence_ids": ["E4"],
                    "premises": [],
                },
            ],
        },
    )


# ------------------------------------------------------------------ attribution
def test_tool_shares_known_answer() -> None:
    attr = attribute(attribution_run())
    tools = {t.tool: t for t in attr.tools}
    assert attr.claims == 4
    assert attr.cited_evidence == 3
    fda = tools["financial_data_api"]
    assert (fda.evidence, fda.cited) == (2, 2)
    assert fda.share_of_cited == pytest.approx(2 / 3)
    assert fda.claims_supported == 3  # c1, c2, c4
    assert fda.share_of_claims == pytest.approx(3 / 4)
    sec = tools["sec_filing_search"]
    assert (sec.cited, sec.claims_supported) == (1, 2)
    web = tools["web_search"]
    assert (web.evidence, web.cited, web.claims_supported, web.share_of_cited) == (1, 0, 0, 0.0)
    assert attr.tools[0].tool == "financial_data_api"  # most cited first


def test_strategy_shares_count_what_reached_the_report() -> None:
    attr = attribute(attribution_run())
    by = {s.strategy: s for s in attr.strategies}
    assert (by["narrative_thread"].produced, by["narrative_thread"].carried) == (2, 1)
    assert by["narrative_thread"].evidence_cited == 1
    assert (by["insight:margin_pressure"].produced, by["insight:margin_pressure"].carried) == (1, 1)
    assert by["insight:trend_inflection"].carried == 0
    assert by["insight:trend_inflection"].evidence_cited == 0


def test_a_run_with_nothing_to_attribute_has_no_shares_and_says_so() -> None:
    attr = attribute(run(markdown="# R\n"))
    assert attr.tools == ()
    assert attr.strategies == ()
    assert any("no synthesis stage" in n for n in attr.notes)
    assert any("no verified claims" in n for n in attr.notes)


def test_a_share_without_a_denominator_is_none_not_zero() -> None:
    only = run(evidence_records=[evidence("E1")], markdown="# R\n")
    tool = attribute(only).tools[0]
    assert tool.share_of_cited is None
    assert tool.share_of_claims is None


# ------------------------------------------------------------------ dashboard
def evaluated(tmp_path: Path, name: str, *, challenge: int | None, mode: str = "test") -> Path:
    artifacts = attribution_run()
    directory = tmp_path / name
    directory.mkdir()
    state = dict(artifacts.state)
    state["mode"] = mode
    (directory / "report.md").write_text(
        "# ACME\n\n## Executive Summary\n\nText.\n", encoding="utf-8"
    )
    (directory / "state.json").write_text(json.dumps(state), encoding="utf-8")
    (directory / "trace.jsonl").write_text("", encoding="utf-8")
    report = evaluate_run(directory, engines=automated_engines(), challenge=challenge)
    report = report.model_copy(
        update={
            "attribution": attribute(artifacts),
            "benchmark": compare_run(artifacts, load_gold()),
        }
    )
    json_path, _ = write_report(report, directory)
    return json_path


def entries_for(tmp_path: Path) -> list[DashboardEntry]:
    for name, challenge in (
        ("challenge_1.metrics", 1),
        ("challenge_1_run1.metrics", 1),
        ("challenge_2_run1.metrics", 2),
    ):
        src = evaluated(tmp_path, name.replace(".", "_"), challenge=challenge)
        (tmp_path / f"{name}.json").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    return collect(tmp_path)


def test_collect_reads_versions_from_file_names(tmp_path: Path) -> None:
    entries = entries_for(tmp_path)
    assert sorted((e.challenge, e.version) for e in entries if e.challenge) == [
        (1, "final"),
        (1, "run1"),
        (2, "run1"),
    ]


def test_the_latest_version_prefers_final_then_the_highest_run(tmp_path: Path) -> None:
    entries = entries_for(tmp_path)
    latest = latest_per_challenge(entries)
    assert latest[1].version == "final"
    assert latest[2].version == "run1"


def test_markdown_dashboard_has_matrix_versions_and_benchmark(tmp_path: Path) -> None:
    md = render_markdown(entries_for(tmp_path))
    assert "## Matrix (latest version of each challenge)" in md
    assert "| Challenge 1 | final |" in md
    assert "| Challenge 2 | run1 |" in md
    assert "FA-1" in md
    assert "(na)" in md
    assert "## Versions" in md
    assert md.count("| Challenge 1 |") >= 3  # matrix row plus two version rows
    assert "NO_GOLD: 0 of 5 computed" in md or "NOT_AUTHORED: 0 of 5 computed" in md


def test_html_dashboard_is_self_contained_with_dark_mode_and_escaped(tmp_path: Path) -> None:
    page = render_html(entries_for(tmp_path))
    assert page.startswith("<!doctype html>")
    assert "prefers-color-scheme:dark" in page
    assert 'class="met"' in page or 'class="unmet"' in page or 'class="na"' in page
    assert "<script" not in page
    assert "http://" not in page.replace("http://www.w3.org", "")


def test_an_empty_dashboard_says_so() -> None:
    assert "No evaluated run was found" in render_markdown([])
    assert "No evaluated run was found" in render_html([])
    assert "No evaluated run was found" in render_evaluation_report([])


def test_write_dashboard_writes_both_files(tmp_path: Path) -> None:
    entries = entries_for(tmp_path)
    md, page = write_dashboard(entries, tmp_path / "out")
    assert md.read_text(encoding="utf-8").startswith("# Evaluation dashboard")
    assert page.read_text(encoding="utf-8").startswith("<!doctype html>")


def test_a_file_that_is_not_an_evaluation_is_refused(tmp_path: Path) -> None:
    (tmp_path / "challenge_3.metrics.json").write_text("{}", encoding="utf-8")
    with pytest.raises(EvaluationError, match="not an evaluation report"):
        collect(tmp_path)


# ------------------------------------------------------------------ evaluation report
def test_the_report_is_read_from_the_data_with_replays_disclosed(tmp_path: Path) -> None:
    path = evaluated(tmp_path, "r", challenge=1, mode="offline_replay")
    entry = DashboardEntry(
        "final", EvaluationReport.model_validate_json(path.read_text("utf-8")), path.name
    )
    text = render_evaluation_report([entry])
    assert "## Challenge 1 (version final)" in text
    assert "offline replays of recorded data" in text
    assert "### Strengths" in text
    assert "### Weaknesses" in text
    assert "### Not computed" in text
    assert "### Benchmark" in text
    assert "### Attribution" in text
    assert "`financial_data_api`" in text
    for outcome in entry.report.outcomes:
        met = outcome.result.met_target
        marker = f"**{outcome.result.metric_id.value}**"
        if outcome.result.value is not None and met is True:
            strengths = text.split("### Strengths")[1].split("###")[0]
            assert marker in strengths


def test_across_challenges_lists_metrics_unmet_in_several(tmp_path: Path) -> None:
    entries = [
        DashboardEntry(
            "final",
            EvaluationReport.model_validate_json(
                evaluated(tmp_path, f"c{n}", challenge=n).read_text("utf-8")
            ),
            f"c{n}",
        )
        for n in (1, 2)
    ]
    text = render_evaluation_report(entries)
    assert "## Across challenges" in text
    assert "target not met in 2 of 2 challenges" in text
