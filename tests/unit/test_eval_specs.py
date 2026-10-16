"""The 22 metric specifications: complete, faithful to PRD §62, and guarded against E1 (P38)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import MetricID
from evaluation.specs import AB4_FORMULA, load_specs

SPEC_FILE = project_root() / "evaluation" / "metric_specs.yaml"

#: PRD §62's table: id -> (kind, comparator, target), written out independently of the file.
PRD: dict[str, tuple[str, str, float | None]] = {
    "FA-1": ("auto", "gt", 0.98),
    "FA-2": ("auto", "eq", 1.0),
    "FA-3": ("auto+judge", "eq", 1.0),
    "FA-4": ("auto", "eq", 1.0),
    "FA-5": ("auto", "eq", 0),
    "CO-1": ("auto", "eq", 1.0),
    "CO-2": ("auto", "gte", 4),
    "CO-3": ("auto", "gte", 3),
    "CO-4": ("auto+judge", "gte", 0.8),
    "AD-1": ("judge", "gte", 3),
    "AD-2": ("auto", "gte", 5),
    "AD-3": ("auto", "gte", 10),
    "AD-4": ("auto+judge", "gte", 2),
    "CS-1": ("judge", "rubric", None),
    "CS-2": ("auto+judge", "eq", 0),
    "CS-3": ("judge", "rubric", None),
    "CS-4": ("auto+judge", "eq", 1.0),
    "AB-1": ("auto", "gte", 0.7),
    "AB-2": ("auto", "gte", 0.9),
    "AB-3": ("judge", "rubric", None),
    "AB-4": ("auto", "gte", 0.3),
    "AB-5": ("auto", "lt", 300),
}


def raw() -> dict[str, Any]:
    return yaml.safe_load(SPEC_FILE.read_text("utf-8"))  # type: ignore[no-any-return]


def write(tmp_path: Path, document: dict[str, Any]) -> Path:
    path = tmp_path / "metric_specs.yaml"
    path.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


def entry(document: dict[str, Any], metric: str) -> dict[str, Any]:
    return next(m for m in document["metrics"] if m["id"] == metric)


def test_all_twenty_two_metrics_are_present_with_every_field() -> None:
    specs = load_specs()
    assert [m.id for m in specs.metrics] == list(MetricID)
    assert len(specs.metrics) == 22
    for spec in specs.metrics:
        for text in (spec.name, spec.definition, spec.formula, spec.calculation, spec.limitations):
            assert text.strip()
        assert spec.inputs
        assert spec.edge_cases
        assert spec.implementation.module
        assert spec.test_strategy
        assert spec.source


def test_each_kind_and_target_is_the_one_prd_62_states() -> None:
    specs = load_specs().by_id()
    assert {m.value for m in specs} == set(PRD)
    for metric, (kind, comparator, value) in PRD.items():
        spec = specs[MetricID(metric)]
        assert (spec.kind, spec.target.comparator, spec.target.value) == (kind, comparator, value)


def test_the_judge_and_automated_parts_land_in_the_prompts_that_build_them() -> None:
    for spec in load_specs().metrics:
        if spec.kind == "judge":
            assert spec.implementation.prompt == "P40"
        else:
            assert spec.implementation.prompt == "P39"
        assert (spec.implementation.judge_prompt == "P40") is (spec.kind == "auto+judge")


def test_the_target_comparison_follows_the_source_wording() -> None:
    specs = load_specs()
    fa1 = specs.get(MetricID.FA_1).target
    assert fa1.met(0.99) is True
    assert fa1.met(0.98) is False
    assert specs.get(MetricID.CO_2).target.met(4) is True  # ">=4"
    assert specs.get(MetricID.AB_5).target.met(299.9) is True
    assert specs.get(MetricID.AB_5).target.met(300) is False  # "<5 minutes"
    assert specs.get(MetricID.FA_5).target.met(0) is True
    assert specs.get(MetricID.FA_5).target.met(1) is False
    assert specs.get(MetricID.CS_1).target.met(5) is None  # the source gives no threshold


# ------------------------------------------------------------------ Error Audit E1
def test_e1_memory_utilisation_is_a_ratio_not_a_product() -> None:
    spec = load_specs().get(MetricID.AB_4)
    assert spec.formula == AB4_FORMULA == "memory_hits / total_external_api_calls"
    assert spec.correction is not None
    assert spec.correction.error == "E1"
    assert "*" in spec.correction.rejected_expression  # the product is recorded as rejected


def test_the_spec_formula_is_the_one_the_audit_registry_records() -> None:
    registry = yaml.safe_load(
        (project_root() / "config" / "error_audit_corrections.yaml").read_text("utf-8")
    )
    e1 = next(c for c in registry["corrections"] if c["id"] == "E1")
    assert load_specs().get(MetricID.AB_4).formula == e1["correct_expression"]
    assert load_specs().get(MetricID.AB_4).correction.rejected_expression == e1["wrong_expression"]  # type: ignore[union-attr]


def test_a_specification_that_adopts_the_product_form_is_refused(tmp_path: Path) -> None:
    document = raw()
    entry(document, "AB-4")["formula"] = "memory_hits * total_api_calls"
    with pytest.raises(ConfigError, match="E1"):
        load_specs(write(tmp_path, document))


def test_the_counterexample_that_settles_e1() -> None:
    hits, calls = 1, 100
    assert hits / calls == 0.01  # a ratio: correctly poor
    assert hits * calls == 100  # the product: wrongly excellent


# ------------------------------------------------------------------ validation
@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d["metrics"].pop(), "missing"),
        (lambda d: d["metrics"].append(dict(d["metrics"][0])), "repeated"),
        (lambda d: entry(d, "FA-1").pop("limitations"), "limitations"),
        (lambda d: entry(d, "FA-1").update(expected_range=[1.0, 0.0]), "reversed"),
        (lambda d: entry(d, "FA-1").update(kind="manual"), "kind"),
        (lambda d: entry(d, "FA-1").update(attainment={"kind": "vibes"}), "attainment"),
        (lambda d: entry(d, "FA-1")["target"].update(value=None), "needs a value"),
        (lambda d: entry(d, "CS-1")["implementation"].update(prompt="P39"), "judge metric"),
        (lambda d: entry(d, "FA-3")["implementation"].update(judge_prompt=None), "judge prompt"),
        (lambda d: entry(d, "AB-4").pop("correction"), "E1"),
    ],
)
def test_an_invalid_specification_is_refused_naming_the_problem(
    tmp_path: Path, mutate: Any, message: str
) -> None:
    document = raw()
    mutate(document)
    with pytest.raises(ConfigError, match=message):
        load_specs(write(tmp_path, document))


def test_a_missing_or_unreadable_file_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_specs(tmp_path / "absent.yaml")
    (tmp_path / "bad.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_specs(tmp_path / "bad.yaml")
