"""The engines' figure reader, their configuration and their registry (P39)."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import MetricID
from evaluation.figures import canonical, extract_figures, matches
from evaluation.metric_config import load_metric_config
from evaluation.metrics import automated_engines
from tests.unit.eval_runs import CONFIG, SPECS, quantity


def one(text: str):  # type: ignore[no-untyped-def]
    [figure] = extract_figures(text)
    return figure


# ------------------------------------------------------------------ figures
@pytest.mark.parametrize(
    ("text", "family", "value"),
    [
        ("$281.72 billion", "money", Decimal("281720000000")),
        ("$1.50 million", "money", Decimal("1500000")),
        ("17.8%", "percent", Decimal("17.8")),
        ("+31.6%", "percent", Decimal("31.6")),
        ("$17.95 per share", "per_share", Decimal("17.95")),
        ("223,000 employees", None, Decimal("223000")),
        ("$12,345", "money", Decimal("12345")),
    ],
)
def test_a_written_figure_is_read_with_its_family_and_value(
    text: str, family: str | None, value: Decimal
) -> None:
    figure = one(text)
    assert (figure.family, figure.value) == (family, value)


@pytest.mark.parametrize(
    "text", ["in FY2025", "10-K filed", "see [E12] and [C3]", "in 2025", "3 segments", "Q3"]
)
def test_years_fiscal_labels_markers_and_small_integers_are_not_figures(text: str) -> None:
    assert extract_figures(text) == []


def test_a_figure_matches_a_quantity_to_the_precision_it_was_written_with() -> None:
    q = quantity("281724000000")
    assert matches(one("$281.72 billion"), q) is True
    assert matches(one("$281.73 billion"), q) is False
    assert matches(one("$282 billion"), q) is True  # written to the nearest billion
    assert matches(one("$281.72 million"), q) is False  # a scale slip
    ratio = quantity("0.177886867998", "ratio")
    assert matches(one("17.8%"), ratio) is True
    assert matches(one("17.9%"), ratio) is False
    assert matches(one("$17.8 billion"), ratio) is False  # a currency amount is not a percentage


def test_the_relative_slack_widens_the_match_only_as_configured() -> None:
    q = quantity("1000000")
    figure = one("$1.00 million")
    assert matches(one("$1.01 million"), q, slack=0.0) is False
    assert matches(one("$1.01 million"), q, slack=0.01) is True
    assert matches(figure, q) is True


def test_canonical_puts_ratios_in_percentage_points_and_scales_currency() -> None:
    assert canonical(quantity("0.25", "ratio")) == ("percent", Decimal("25.00"))
    assert canonical(quantity("5", "currency", "millions")) == ("money", Decimal("5000000"))
    assert canonical(quantity("12", "count")) == (None, Decimal("12"))


# ------------------------------------------------------------------ configuration
def raw() -> dict[str, Any]:
    text = (project_root() / "evaluation" / "metric_config.yaml").read_text("utf-8")
    return yaml.safe_load(text)  # type: ignore[no-any-return]


def test_the_shipped_configuration_maps_every_document_type_to_one_source_type() -> None:
    assert CONFIG.source_type_of("10-K") == "sec_filings"
    assert CONFIG.source_type_of("news_article") == "news"
    assert CONFIG.source_type_of("memory_record") == "other"
    assert CONFIG.words_per_page == 500
    assert CONFIG.headings["executive_summary"] == "Executive Summary"


def test_a_document_type_under_two_source_types_is_refused(tmp_path: Path) -> None:
    doc = raw()
    doc["source_types"]["news"].append("10-K")
    (tmp_path / "metric_config.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ConfigError, match="is under"):
        load_metric_config(tmp_path / "metric_config.yaml")


def test_an_invalid_or_missing_configuration_is_a_configuration_error(tmp_path: Path) -> None:
    doc = raw()
    doc["support_overlap"] = 0
    (tmp_path / "metric_config.yaml").write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ConfigError, match="invalid"):
        load_metric_config(tmp_path / "metric_config.yaml")
    with pytest.raises(ConfigError, match="cannot read"):
        load_metric_config(tmp_path / "absent.yaml")


def test_the_local_tools_are_tools_the_manifest_declares() -> None:
    manifest = yaml.safe_load((project_root() / "tools" / "manifest.yaml").read_text("utf-8"))
    assert set(CONFIG.local_tools) <= set(manifest["tools"])


# ------------------------------------------------------------------ registry
def test_every_metric_with_an_automated_part_has_an_engine_and_no_judge_only_metric_does() -> None:
    engines = automated_engines()
    expected = {s.id for s in SPECS.metrics if s.automated}
    assert set(engines) == expected
    assert len(engines) == 18
    assert {MetricID.AD_1, MetricID.CS_1, MetricID.CS_3, MetricID.AB_3}.isdisjoint(engines)


def test_ab4_in_the_spec_is_the_formula_the_engine_implements() -> None:
    assert SPECS.get(MetricID.AB_4).formula == "memory_hits / total_external_api_calls"
