"""Rubric schema tests (P40): every judged metric has a rubric, a malformed one is refused."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.models.enums import MetricID
from evaluation.judge_engines import JUDGE_METRICS, REVIEWED_METRICS
from evaluation.rubric import RUBRIC_DIR, load_rubrics
from evaluation.specs import load_specs


def test_every_judged_metric_has_a_rubric() -> None:
    rubrics = load_rubrics()
    for metric in JUDGE_METRICS:
        assert rubrics.get(metric).kind in {"score", "count"}
    for metric in REVIEWED_METRICS:
        assert rubrics.get(metric, review=True).kind == "review"


def test_rubrics_cover_exactly_the_metrics_the_specs_say_the_judge_serves() -> None:
    specs = load_specs()
    judged = {s.id for s in specs.metrics if s.kind == "judge"}
    judge_part = {s.id for s in specs.metrics if s.kind == "auto+judge"}
    assert judged == set(JUDGE_METRICS)
    assert judge_part == set(REVIEWED_METRICS)


def test_the_protocol_is_three_samples_median() -> None:
    settings = load_rubrics().settings
    assert settings.samples == 3
    assert settings.min_valid_samples == 2


def test_scored_rubrics_have_five_anchors_and_count_has_none() -> None:
    rubrics = load_rubrics()
    for rubric in rubrics.rubrics:
        if rubric.kind == "count":
            assert not rubric.anchors
        else:
            assert sorted(rubric.anchors) == [1, 2, 3, 4, 5]
    assert rubrics.get(MetricID.AD_1).kind == "count"


def _copy(tmp_path: Path) -> Path:
    target = tmp_path / "rubrics"
    shutil.copytree(RUBRIC_DIR, target)
    return target


def test_a_missing_anchor_is_refused(tmp_path: Path) -> None:
    folder = _copy(tmp_path)
    path = folder / "cs_1.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(
        "\n".join(line for line in text.splitlines() if not line.startswith("  3:")),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="anchors 1 to 5"):
        load_rubrics(folder)


def test_a_duplicate_rubric_is_refused(tmp_path: Path) -> None:
    folder = _copy(tmp_path)
    shutil.copy(folder / "cs_1.yaml", folder / "cs_1_again.yaml")
    with pytest.raises(ConfigError, match="share a metric"):
        load_rubrics(folder)


def test_more_required_samples_than_samples_is_refused(tmp_path: Path) -> None:
    folder = _copy(tmp_path)
    path = folder / "_common.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace("min_valid_samples: 2", "min_valid_samples: 4"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="min_valid_samples"):
        load_rubrics(folder)


def test_a_bad_injection_pattern_is_refused(tmp_path: Path) -> None:
    folder = _copy(tmp_path)
    path = folder / "_common.yaml"
    path.write_text(
        path.read_text(encoding="utf-8").replace('"rate this', '"(rate this'), encoding="utf-8"
    )
    with pytest.raises(ConfigError):
        load_rubrics(folder)


def test_a_missing_metric_has_no_rubric() -> None:
    with pytest.raises(ConfigError, match="no rubric"):
        load_rubrics().get(MetricID.FA_1)
