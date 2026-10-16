"""The evaluation runner: loading a run, pending metrics, injected engines, outputs (P38)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ara.errors import EvaluationError
from ara.models.enums import MetricID, SpanKind
from ara.models.runtime import MetricResult
from ara.tracing import JsonlSpanExporter, Tracer
from evaluation.run_eval import evaluate_run, main, write_report
from evaluation.run_models import OutcomeStatus, RunArtifacts, load_run
from evaluation.specs import MetricSpec
from tests.unit.eval_support import SPECS, result
from tests.unit.query_support import FixedClock


def make_run(directory: Path, *, mode: str = "offline_replay") -> Path:
    """A minimal finished run: a report, a state and a one-span trace."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "report.md").write_text("# Report\n", encoding="utf-8")
    state = {
        "session_id": "ses_test",
        "mode": mode,
        "query_raw": "Describe Acme.",
        "plan_context": {"template": {"id": "company_profile"}},
        "verified_claims": [{}, {}],
        "evidence": [{}],
        "tool_calls": [],
    }
    (directory / "state.json").write_text(json.dumps(state), encoding="utf-8")
    exporter = JsonlSpanExporter(directory / "spans")
    tracer = Tracer(trace_id="tr_test", exporter=exporter, clock=FixedClock())
    with tracer.span(SpanKind.QUERY, "query", component="test"):
        pass
    exporter.close()
    (directory / "trace.jsonl").write_text(
        exporter.path_for("tr_test").read_text("utf-8"), encoding="utf-8"
    )
    return directory


NOW = datetime(2026, 10, 16, 12, 0, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def engine_returning(value: float | None, reason: str = "nothing to measure"):  # type: ignore[no-untyped-def]
    def compute(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        assert run.state["session_id"] == "ses_test"
        return result(spec.id, value, reason)

    return compute


# ------------------------------------------------------------------ loading
def test_a_run_directory_is_read_into_its_three_parts(tmp_path: Path) -> None:
    run = load_run(make_run(tmp_path))
    assert run.report_markdown == "# Report\n"
    assert run.state["session_id"] == "ses_test"
    assert [s.name for s in run.spans] == ["query"]


def test_a_directory_that_is_not_a_finished_run_names_every_missing_file(tmp_path: Path) -> None:
    (tmp_path / "report.md").write_text("x", encoding="utf-8")
    with pytest.raises(EvaluationError, match=r"state\.json is missing; trace\.jsonl is missing"):
        load_run(tmp_path)


def test_unparsable_state_or_trace_is_an_evaluation_error(tmp_path: Path) -> None:
    make_run(tmp_path)
    (tmp_path / "state.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(EvaluationError, match="not valid JSON"):
        load_run(tmp_path)
    (tmp_path / "state.json").write_text("[1]", encoding="utf-8")
    with pytest.raises(EvaluationError, match="state object"):
        load_run(tmp_path)
    make_run(tmp_path)
    (tmp_path / "trace.jsonl").write_text("not a span\n", encoding="utf-8")
    with pytest.raises(EvaluationError, match="line 1 is not a span"):
        load_run(tmp_path)


# ------------------------------------------------------------------ pending metrics
def test_without_engines_every_metric_is_pending_with_the_prompt_that_delivers_it(
    tmp_path: Path,
) -> None:
    report = evaluate_run(make_run(tmp_path), challenge=1, clock=Clock())
    assert len(report.outcomes) == 22
    assert report.counts() == {"computed": 0, "pending": 22, "not_available": 0}
    for item in report.outcomes:
        spec = SPECS.get(item.result.metric_id)
        assert item.result.value is None
        assert item.status is OutcomeStatus.PENDING
        assert item.result.reason_if_none
        assert item.result.reason_if_none.startswith("pending ")
        expected = {"auto": "P39", "judge": "P40", "auto+judge": "P39 and P40"}[spec.kind]
        assert item.pending_prompt == expected
        assert expected in (item.result.reason_if_none or "")


def test_judge_metrics_are_marked_pending_p40_and_never_given_a_number(tmp_path: Path) -> None:
    report = evaluate_run(make_run(tmp_path), clock=Clock())
    for metric in (MetricID.AD_1, MetricID.CS_1, MetricID.CS_3, MetricID.AB_3):
        item = report.outcome(metric)
        assert item.pending_prompt == "P40"
        assert item.result.value is None


def test_pending_metrics_leave_the_score_provisional_and_the_report_says_so(tmp_path: Path) -> None:
    report = evaluate_run(make_run(tmp_path), challenge=1, clock=Clock())
    assert report.score is not None
    assert report.score.points is None
    assert report.score.quality is None
    assert not report.score.complete
    assert report.notes
    assert "provisional" in report.notes[0]


def test_without_a_challenge_number_no_score_is_made_and_the_reason_is_given(
    tmp_path: Path,
) -> None:
    report = evaluate_run(make_run(tmp_path), clock=Clock())
    assert report.score is None
    assert report.score_note
    assert "--challenge" in report.score_note
    other = evaluate_run(make_run(tmp_path / "b"), challenge=99, clock=Clock())
    assert other.score is None
    assert "not in the scoring matrix" in (other.score_note or "")


# ------------------------------------------------------------------ injected engines
def test_an_engine_result_is_checked_and_given_its_target(tmp_path: Path) -> None:
    engines = {MetricID.FA_1: engine_returning(0.99), MetricID.AB_5: engine_returning(400)}
    report = evaluate_run(make_run(tmp_path), engines=engines, clock=Clock())
    fa1, ab5 = report.outcome(MetricID.FA_1), report.outcome(MetricID.AB_5)
    assert fa1.status is OutcomeStatus.COMPUTED
    assert fa1.result.met_target is True
    assert fa1.result.target == ">98%"
    assert ab5.result.met_target is False  # 400 s is over the five-minute target
    assert report.counts()["computed"] == 2


def test_the_computed_metrics_feed_the_score(tmp_path: Path) -> None:
    engines = {m: engine_returning(v) for m, v in {MetricID.FA_5: 0, MetricID.FA_2: 1.0}.items()}
    report = evaluate_run(make_run(tmp_path), engines=engines, challenge=1, clock=Clock())
    assert report.score is not None
    accuracy = report.score.dimension("accuracy")
    assert set(accuracy.used) == {MetricID.FA_2, MetricID.FA_5}
    assert accuracy.points == pytest.approx(20.0)
    assert accuracy.provisional


def test_an_engine_that_cannot_compute_says_why_and_is_not_a_zero(tmp_path: Path) -> None:
    engines = {MetricID.AB_2: engine_returning(None, "no tool error occurred")}
    report = evaluate_run(make_run(tmp_path), engines=engines, clock=Clock())
    item = report.outcome(MetricID.AB_2)
    assert item.status is OutcomeStatus.NOT_AVAILABLE
    assert item.result.value is None
    assert item.result.reason_if_none == "no tool error occurred"


def test_an_engine_that_raises_is_reported_not_propagated(tmp_path: Path) -> None:
    def broken(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        raise EvaluationError("the trace has no report span")

    report = evaluate_run(make_run(tmp_path), engines={MetricID.AB_5: broken}, clock=Clock())
    item = report.outcome(MetricID.AB_5)
    assert item.status is OutcomeStatus.NOT_AVAILABLE
    assert "the trace has no report span" in (item.result.reason_if_none or "")


def test_a_value_outside_the_expected_range_is_refused_not_scored(tmp_path: Path) -> None:
    engines = {MetricID.FA_1: engine_returning(1.7), MetricID.AB_5: engine_returning(-3)}
    report = evaluate_run(make_run(tmp_path), engines=engines, challenge=1, clock=Clock())
    for metric in (MetricID.FA_1, MetricID.AB_5):
        item = report.outcome(metric)
        assert item.status is OutcomeStatus.NOT_AVAILABLE
        assert "outside the expected range" in (item.result.reason_if_none or "")
    assert report.score is not None
    assert not report.score.dimension("accuracy").used


def test_an_engine_that_answers_for_another_metric_is_refused(tmp_path: Path) -> None:
    def wrong(spec: MetricSpec, run: RunArtifacts) -> MetricResult:
        return result(MetricID.FA_2, 1.0)

    report = evaluate_run(make_run(tmp_path), engines={MetricID.FA_1: wrong}, clock=Clock())
    item = report.outcome(MetricID.FA_1)
    assert item.status is OutcomeStatus.NOT_AVAILABLE
    assert "returned FA-2, not FA-1" in (item.result.reason_if_none or "")


# ------------------------------------------------------------------ outputs
def test_the_run_facts_identify_what_was_evaluated(tmp_path: Path) -> None:
    run = evaluate_run(make_run(tmp_path), clock=Clock()).run
    assert (run.session_id, run.mode, run.template) == (
        "ses_test",
        "offline_replay",
        "company_profile",
    )
    assert (run.claims, run.evidence, run.tool_calls, run.spans) == (2, 1, 0, 1)


def test_results_are_written_as_json_and_markdown(tmp_path: Path) -> None:
    engines = {MetricID.FA_1: engine_returning(0.99)}
    report = evaluate_run(make_run(tmp_path / "run"), engines=engines, challenge=1, clock=Clock())
    json_path, md_path = write_report(report, tmp_path / "out")
    document = json.loads(json_path.read_text("utf-8"))
    assert len(document["outcomes"]) == 22
    assert document["generated_at"].startswith("2026-10-16T12:00:00")
    md = md_path.read_text("utf-8")
    assert "Recorded data: nothing below measures a live system." in md
    assert "| FA-1 | Numerical Accuracy Rate | auto | >98% | 0.99 ratio (met) |" in md
    assert "PENDING: pending P40" in md
    assert "PROVISIONAL" in md
    assert "## Notes" in md


def test_the_command_line_writes_both_files_and_reports_the_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    run = make_run(tmp_path / "run")
    assert main([str(run), "--challenge", "1", "--out", str(tmp_path / "out")]) == 0
    captured = capsys.readouterr()
    assert (tmp_path / "out" / "metrics.json").is_file()
    assert (tmp_path / "out" / "metrics.md").is_file()
    assert "4 pending" in captured.err  # the judge metrics; the rest have engines (P39)


def test_the_command_line_fails_cleanly_on_a_directory_that_is_not_a_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([str(tmp_path)]) == 1
    assert "not a finished run" in capsys.readouterr().err


def test_a_run_whose_state_is_not_the_shape_an_engine_reads_is_a_gap_not_a_crash(
    tmp_path: Path,
) -> None:
    from evaluation.metrics import automated_engines

    run = make_run(tmp_path)
    state = json.loads((run / "state.json").read_text("utf-8"))
    state["plan_context"] = {"template": {"id": "broken"}}  # no sections, min_pages or max_pages
    (run / "state.json").write_text(json.dumps(state), encoding="utf-8")
    report = evaluate_run(run, engines=automated_engines(), clock=Clock())
    item = report.outcome(MetricID.CS_4)
    assert item.status is OutcomeStatus.NOT_AVAILABLE
    assert "could not be read" in (item.result.reason_if_none or "")
