"""The 700-point matrix, the board's weights and the attainment arithmetic (P38)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import MetricID
from evaluation.scoring import attainment_of, score_challenge
from evaluation.scoring_config import DIMENSIONS, ScoringConfig, load_scoring_config
from tests.unit.eval_support import CONFIG, FULL, SPECS, results, score

RAW = project_root() / "evaluation" / "scoring.yaml"


def document() -> dict[str, Any]:
    return yaml.safe_load(RAW.read_text("utf-8"))  # type: ignore[no-any-return]


def load(tmp_path: Path, doc: dict[str, Any]) -> ScoringConfig:
    (tmp_path / "scoring.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    return load_scoring_config(tmp_path / "scoring.yaml")


# ------------------------------------------------------------------ the matrix (source B3.1)
def test_the_matrix_sums_to_the_totals_the_source_prints() -> None:
    rows = {n: p.total for n, p in CONFIG.matrix.items()}
    assert rows == {1: 50, 2: 70, 3: 75, 4: 100, 5: 100, 6: 85, 7: 110, 8: 110}
    columns = {d: sum(p.points(d) for p in CONFIG.matrix.values()) for d in DIMENSIONS}
    assert columns == {"accuracy": 205, "completeness": 165, "insight": 190, "architecture": 140}
    assert sum(rows.values()) == sum(columns.values()) == 700


def test_a_cell_that_breaks_a_total_is_refused(tmp_path: Path) -> None:
    doc = document()
    doc["matrix"][1]["accuracy"] = 21
    with pytest.raises(ConfigError, match="challenge 1 adds to 51"):
        load(tmp_path, doc)
    doc = document()
    doc["stated_totals"]["grand"] = 699
    with pytest.raises(ConfigError, match="adds to 700"):
        load(tmp_path, doc)
    doc = document()
    doc["stated_totals"]["columns"]["insight"] = 191
    with pytest.raises(ConfigError, match="insight adds to 190"):
        load(tmp_path, doc)


def test_a_perfect_run_of_every_challenge_earns_exactly_700() -> None:
    scores = [score(n) for n in range(1, 9)]
    assert all(s.complete and not s.quality_provisional for s in scores)
    assert sum(s.points for s in scores if s.points is not None) == pytest.approx(700)
    assert {s.challenge: s.points for s in scores}[7] == pytest.approx(110)


# ------------------------------------------------------------------ the board (source B1.2)
def test_the_board_weights_are_40_35_25_and_cover_every_dimension_once() -> None:
    assert {n: p.weight for n, p in CONFIG.rqb.items()} == {
        "accuracy_hawk": 40,
        "insight_hunter": 35,
        "systems_thinker": 25,
    }
    read = sorted(d for p in CONFIG.rqb.values() for d in p.dimensions)
    assert read == sorted(DIMENSIONS)


def test_weights_off_100_or_an_unread_dimension_are_refused(tmp_path: Path) -> None:
    doc = document()
    doc["rqb"]["accuracy_hawk"]["weight"] = 41
    with pytest.raises(ConfigError, match="sum to 100"):
        load(tmp_path, doc)
    doc = document()
    doc["rqb"]["insight_hunter"]["dimensions"] = ["insight"]
    with pytest.raises(ConfigError, match="exactly one board member"):
        load(tmp_path, doc)


def test_quality_is_the_weighted_mean_of_the_three_panels() -> None:
    values = dict(FULL)
    values["FA-1"] = 0.49  # half credit on one accuracy metric of six
    s = score(1, values)
    accuracy = (0.5 + 5) / 6
    assert s.panels["accuracy_hawk"] == pytest.approx(accuracy)
    assert s.panels["insight_hunter"] == pytest.approx(1.0)
    assert s.quality == pytest.approx(0.40 * accuracy + 0.35 + 0.25)


# ------------------------------------------------------------------ the mapping
def test_every_metric_feeds_exactly_one_dimension() -> None:
    assert set(CONFIG.metric_dimension) == set(MetricID)
    fed = [m for d in DIMENSIONS for m in CONFIG.metrics_of(d)]
    assert sorted(m.value for m in fed) == sorted(m.value for m in MetricID)
    assert CONFIG.metrics_of("architecture")[0] is MetricID.AB_1


def test_a_metric_left_out_or_mapped_to_nothing_is_refused(tmp_path: Path) -> None:
    doc = document()
    doc["metric_dimension"].pop("AB-5")
    with pytest.raises(ConfigError, match="no dimension"):
        load(tmp_path, doc)
    doc = document()
    doc["metric_dimension"]["AB-5"] = "style"
    with pytest.raises(ConfigError, match="unknown dimensions"):
        load(tmp_path, doc)


# ------------------------------------------------------------------ attainment arithmetic
@pytest.mark.parametrize(
    ("metric", "value", "credit"),
    [
        ("FA-1", 0.98, 1.0),
        ("FA-1", 0.49, 0.5),
        ("FA-1", 0.0, 0.0),
        ("CO-2", 2, 0.5),
        ("CO-2", 9, 1.0),
        ("FA-5", 0, 1.0),
        ("FA-5", 1, 0.8),
        ("FA-5", 5, 0.0),
        ("FA-5", 50, 0.0),
        ("AB-5", 299, 1.0),
        ("AB-5", 600, 0.5),
        ("CS-1", 1, 0.0),
        ("CS-1", 3, 0.5),
        ("CS-1", 5, 1.0),
    ],
)
def test_attainment_known_answers(metric: str, value: float, credit: float) -> None:
    assert attainment_of(SPECS.get(MetricID(metric)), value) == pytest.approx(credit)


def test_attainment_never_leaves_zero_to_one() -> None:
    for spec in SPECS.metrics:
        for value in (-5, 0, 0.001, 1, 7, 1e6):
            assert 0.0 <= attainment_of(spec, value) <= 1.0, (spec.id, value)


def test_dimension_points_are_credit_times_the_challenges_points() -> None:
    values = dict(FULL)
    values["CO-2"] = 2  # half credit; the other four completeness metrics are full
    s = score(1, values)
    completeness = s.dimension("completeness")
    assert completeness.attainment == pytest.approx((0.5 + 4) / 5)
    assert completeness.points == pytest.approx(15 * 0.9)
    assert s.points == pytest.approx(20 + 15 * 0.9 + 10 + 5)


def test_a_configured_weight_changes_the_average() -> None:
    values = dict(FULL)
    values["CO-2"] = 2
    weighted = CONFIG.model_copy(update={"metric_weights": {MetricID.CO_2: 4.0}})
    s = score_challenge(weighted, SPECS, 1, results(values))
    assert s.dimension("completeness").attainment == pytest.approx((0.5 * 4 + 4) / 8)


# ------------------------------------------------------------------ no silent zero
def test_a_missing_metric_is_left_out_named_and_makes_the_score_provisional() -> None:
    values: dict[str, float | None] = dict(FULL)
    values["AB-3"] = None
    s = score(1, values)
    arch = s.dimension("architecture")
    assert arch.provisional
    assert arch.missing == {MetricID.AB_3: "not measured"}
    assert arch.points == pytest.approx(5.0)  # the four measured metrics were all full
    assert not s.complete
    assert s.quality_provisional


def test_a_dimension_with_no_value_has_no_score_not_zero_points() -> None:
    s = score(2, {k: v for k, v in FULL.items() if not k.startswith("AB")})
    arch = s.dimension("architecture")
    assert arch.points is None
    assert arch.attainment is None
    assert set(arch.missing) == set(CONFIG.metrics_of("architecture"))
    assert s.points == pytest.approx(25 + 20 + 15)
    assert s.panels["systems_thinker"] is None
    assert s.quality == pytest.approx(1.0)  # renormalised over the panels that have data
    assert s.quality_provisional


def test_with_nothing_measured_there_is_no_points_no_quality_and_every_reason() -> None:
    s = score(3, {})
    assert s.points is None
    assert s.quality is None
    assert not s.complete
    assert all(d.points is None and d.missing for d in s.dimensions)
    assert next(iter(s.dimension("accuracy").missing.values())).startswith("no result")


def test_a_genuine_zero_is_a_zero_not_a_missing_value() -> None:
    values = dict(FULL)
    values["FA-1"] = 0.0
    s = score(1, values)
    assert MetricID.FA_1 in s.dimension("accuracy").used
    assert not s.dimension("accuracy").missing
