"""The calibration harness (P40): agreement with labels on invented fixtures, with its limits."""

from __future__ import annotations

from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.models.enums import MetricID
from evaluation.calibration import (
    MIN_RELIABLE_CASES,
    calibrate,
    load_cases,
    rank_correlation,
)
from evaluation.judge import Judge
from evaluation.judge_models import JudgeReply
from evaluation.rubric import load_rubrics
from tests.unit.judge_support import ScriptedModel, reply

FIXTURE = Path(__file__).parent.parent / "fixtures" / "judge_calibration" / "cases.yaml"
# What the scripted judge says for each case (the fixture's MARK-x is in the prompt text).
SAYS = {"MARK-A": 5, "MARK-B": 4, "MARK-C": 1, "MARK-D": 2}


def scripted(prompt: str, sample: int) -> JudgeReply:
    for mark, score in SAYS.items():
        if mark in prompt:
            return reply(score)
    quote = "This suggests costs grew faster than sales."
    return reply(0, quote, "Revenue rose.")


def test_the_fixture_loads() -> None:
    cases = load_cases(FIXTURE)
    assert len(cases) == 5
    assert {c.metric for c in cases} == {MetricID.CS_1, MetricID.AD_1}


def test_agreement_against_known_labels() -> None:
    judge = Judge(ScriptedModel(scripted), load_rubrics())
    report = calibrate(judge, load_cases(FIXTURE))
    cs1 = next(a for a in report.agreements if a.metric is MetricID.CS_1)
    # judge 5,4,1,2 against people 5,3,1,4: errors 0,+1,0,-2
    assert cs1.cases == cs1.scored == 4
    assert cs1.exact == 0.5
    assert cs1.within_one == 0.75
    assert cs1.mean_abs_error == pytest.approx(0.75)
    assert cs1.bias == pytest.approx(-0.25)
    assert cs1.rank_correlation == pytest.approx(0.8)
    ad1 = next(a for a in report.agreements if a.metric is MetricID.AD_1)
    assert ad1.exact == 0.0  # the judge also counted "Revenue rose." once the text held it
    assert ad1.mean_abs_error == 1.0


def test_few_cases_are_labelled_indicative_and_the_limits_are_stated() -> None:
    report = calibrate(Judge(ScriptedModel(scripted), load_rubrics()), load_cases(FIXTURE))
    assert all(a.indicative_only for a in report.agreements)
    notes = " ".join(report.notes)
    assert f"fewer than {MIN_RELIABLE_CASES}" in notes
    assert "self-preference" in notes
    assert "positive means the judge is more generous" in notes


def test_a_case_the_judge_cannot_score_is_counted_but_not_averaged() -> None:
    from ara.errors import AraError

    model = ScriptedModel([AraError("down")])
    report = calibrate(Judge(model, load_rubrics()), load_cases(FIXTURE)[:1])
    only = report.agreements[0]
    assert (only.cases, only.scored) == (1, 0)
    assert only.exact is None
    assert only.bias is None


def test_rank_correlation_known_values() -> None:
    assert rank_correlation([1, 2, 3, 4], [1, 2, 3, 4]) == pytest.approx(1.0)
    assert rank_correlation([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert rank_correlation([1, 2], [1, 2]) is None
    assert rank_correlation([1, 1, 1], [1, 2, 3]) is None
    assert rank_correlation([1, 2, 2, 4], [1, 3, 3, 4]) == pytest.approx(1.0)


def test_a_bad_case_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("cases:\n  - case_id: x\n    metric: CS-1\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_cases(path)
