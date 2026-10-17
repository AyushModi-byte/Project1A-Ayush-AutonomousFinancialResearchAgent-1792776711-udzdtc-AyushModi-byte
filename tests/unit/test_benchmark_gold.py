"""Gold summary validation (P41): uncited facts are refused and stubs stay empty."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import EvaluationError
from evaluation.benchmarks.loader import GOLD_DIR, load_gold, validate_file
from evaluation.benchmarks.models import (
    RULES_FILE,
    GoldStatus,
    GoldSummary,
    load_rules,
)

RULES = load_rules()
ACCESSION = "0000000001-26-000001"
TEMPLATE = Path(RULES_FILE).parent / "templates" / "gold_template.yaml"


def fact(fact_id: str = "f1", **over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "fact_id": fact_id,
        "metric": "Revenue",
        "period": "FY2025",
        "value": "1000",
        "unit": "currency",
        "scale": "millions",
        "citation": {"accession": ACCESSION, "section": "Item 8"},
    }
    base.update(over)
    return base


def authored(**over: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "version": 1,
        "company": "Acme Corp",
        "ticker": "ACME",
        "status": "AUTHORED",
        "fiscal_year": "FY2025",
        "authored_by": "A. Person",
        "authored_on": "2026-10-17",
        "key_facts": [fact(f"f{i}") for i in range(5)],
        "required_themes": [
            {"theme_id": f"t{i}", "name": f"Theme {i}", "terms": [f"term{i}"]} for i in range(3)
        ],
        "risk_factors": {"accession": ACCESSION, "items": ["Risk one", "Risk two", "Risk three"]},
    }
    base.update(over)
    return base


def problems(raw: dict[str, Any]) -> list[str]:
    return GoldSummary.model_validate(raw).problems(RULES)


def test_a_complete_authored_summary_is_valid() -> None:
    assert problems(authored()) == []


def test_the_packaged_summaries_are_flagged_stubs_with_no_content() -> None:
    gold = load_gold(GOLD_DIR)
    assert set(gold.summaries) == {"MSFT", "AAPL", "TSLA"}
    for summary in gold.summaries.values():
        assert summary.status is GoldStatus.NOT_AUTHORED
        assert not summary.key_facts
        assert not summary.required_themes
        assert not summary.risk_factors.items
    assert gold.authored() == ()


def test_a_stub_with_content_is_refused() -> None:
    raw = authored(status="NOT_AUTHORED")
    with pytest.raises(ValueError, match="must carry no content"):
        GoldSummary.model_validate(raw)


def test_a_fact_without_an_sec_accession_number_is_refused() -> None:
    raw = authored(
        key_facts=[fact(f"f{i}") for i in range(4)] + [fact("f4", citation={"accession": "n/a"})]
    )
    found = problems(raw)
    assert any("f4" in p and "not an SEC accession number" in p for p in found)


def test_a_fact_with_no_citation_cannot_be_built() -> None:
    bad = fact("f9")
    del bad["citation"]
    with pytest.raises(ValueError, match="citation"):
        GoldSummary.model_validate(authored(key_facts=[bad]))


def test_a_value_that_is_not_a_number_cannot_be_built() -> None:
    with pytest.raises(ValueError, match="not a number"):
        GoldSummary.model_validate(authored(key_facts=[fact("f9", value="a lot")]))


@pytest.mark.parametrize(
    ("over", "fragment"),
    [
        ({"key_facts": [fact(f"f{i}") for i in range(4)]}, "4 key facts, at least 5"),
        ({"required_themes": []}, "0 themes, at least 3"),
        ({"risk_factors": {"accession": ACCESSION, "items": ["one"]}}, "risk-factor reference"),
        ({"risk_factors": {"accession": None, "items": ["a", "b", "c"]}}, "risk-factor reference"),
        ({"authored_by": None}, "authored_by and authored_on"),
        ({"authored_on": None}, "authored_by and authored_on"),
        ({"fiscal_year": None}, "fiscal_year"),
        ({"key_facts": [fact(f"f{i}", unit="widgets") for i in range(5)]}, "unit 'widgets'"),
        ({"key_facts": [fact(f"f{i}", scale="trillions") for i in range(5)]}, "scale 'trillions'"),
        ({"key_facts": [fact("same") for _ in range(5)]}, "fact id same is used twice"),
        (
            {"risk_factors": {"accession": "bad", "items": ["a", "b", "c"]}},
            "risk-factor accession is not an SEC",
        ),
    ],
)
def test_each_rule_is_enforced(over: dict[str, Any], fragment: str) -> None:
    assert any(fragment in p for p in problems(authored(**over))), problems(authored(**over))


def test_the_template_is_not_a_valid_summary() -> None:
    with pytest.raises(EvaluationError):
        validate_file(TEMPLATE)


def test_the_loader_lists_every_problem_and_loads_nothing_in_part(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(yaml.safe_dump(authored(authored_by=None)), encoding="utf-8")
    bad = authored(ticker="BAD", key_facts=[fact("x", citation={"accession": "no"})])
    (tmp_path / "b.yaml").write_text(yaml.safe_dump(bad), encoding="utf-8")
    with pytest.raises(EvaluationError) as raised:
        load_gold(tmp_path)
    message = raised.value.message
    assert "a.yaml: an AUTHORED summary needs authored_by" in message
    assert "b.yaml" in message
    assert "not an SEC accession number" in message


def test_two_files_for_one_company_are_refused(tmp_path: Path) -> None:
    for name in ("a.yaml", "b.yaml"):
        (tmp_path / name).write_text(yaml.safe_dump(authored()), encoding="utf-8")
    with pytest.raises(EvaluationError, match="already defined"):
        load_gold(tmp_path)


def test_a_valid_authored_file_loads_and_is_found_by_a_runs_entity(tmp_path: Path) -> None:
    (tmp_path / "acme.yaml").write_text(yaml.safe_dump(authored()), encoding="utf-8")
    gold = load_gold(tmp_path)
    assert gold.authored()[0].ticker == "ACME"
    assert gold.for_entities([{"ticker": "acme"}]) is not None
    assert gold.for_entities([{"ticker": "ZZZ"}]) is None
    assert gold.for_entities([{"name": "no ticker"}]) is None
