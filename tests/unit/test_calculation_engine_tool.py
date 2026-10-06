"""The ``calculation_engine`` tool: contract, registry, executor, formula docs, adapter (P14)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import CalcError, ConfigError
from ara.models.enums import CalcType, DocType, ToolStatus
from tests.unit.calc_helpers import money, prepare
from tools.base import RunMode
from tools.calc_registry import FORMULAS, FORMULAS_YAML, load_formula_docs
from tools.calculation_engine import CalculationEngineTool, DecimalCalculator
from tools.executor import ToolExecutor
from tools.tool_registry import ToolRegistry

D = Decimal
NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)


class FixedClock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def tool() -> CalculationEngineTool:
    return CalculationEngineTool(clock=FixedClock())


# ------------------------------------------------------------------------------- the tool
async def test_run_returns_the_record_with_a_calculation_provenance_entry() -> None:
    args = prepare(
        CalcType.MARGIN,
        {
            "net_income": money("5", ev="E7", tier=2),
            "revenue": money("50", ev="E9", tier=4),
        },
        kind="net",
    )
    result = await tool().run(args)
    assert result.status is ToolStatus.OK
    assert result.data["record"]["result"]["value"] == "0.1"
    assert result.data["statement_tag"] == "CALCULATION"
    (prov,) = result.provenance
    assert prov.doc_type is DocType.CALCULATION
    assert prov.tier == 4  # the weakest input tier, not an invented one
    assert prov.retrieved_at == NOW


async def test_ids_increase_across_calls_on_one_tool() -> None:
    engine = tool()
    args = prepare(CalcType.RATIO, {"numerator": "1", "denominator": "4"})
    first = await engine.run(args)
    second = await engine.run(args)
    assert [first.data["record"]["calc_id"], second.data["record"]["calc_id"]] == ["C1", "C2"]


async def test_a_dcf_is_tagged_interpretation() -> None:
    args = prepare(
        CalcType.DCF,
        {"base_fcf": "100"},
        wacc=D("0.1"),
        terminal_growth=D(0),
        growth_rates=(D(0),),
    )
    assert (await tool().run(args)).data["statement_tag"] == "INTERPRETATION"


def test_the_tool_is_local_uncached_and_free() -> None:
    assert CalculationEngineTool.provider is None
    assert CalculationEngineTool.cache_class is None
    assert CalculationEngineTool.cost_requests == 0
    assert "NEVER compute a number yourself" in CalculationEngineTool.description


def test_the_published_schema_is_a_valid_strict_function_schema() -> None:
    schema = CalculationEngineTool.published_schema()
    assert set(schema["properties"]) == {"calculation_type", "inputs", "params", "entity_id"}
    assert schema["additionalProperties"] is False
    members = schema["$defs"]["CalcType"]["enum"]
    assert {"ratio", "dcf", "cagr", "peer_ranking"} <= set(members)


# ------------------------------------------------------------------------------- registry
def test_registry_resolves_it_as_a_local_tool_unlocked_after_challenge_six() -> None:
    registry = ToolRegistry()
    spec = registry.register(tool())
    assert spec.is_local
    assert spec.unlock_after_challenge == 6
    assert registry.available("calculation_engine")  # ALL_ENABLED default (ADR-012, E7)
    progression = ToolRegistry(run_mode=RunMode.PROGRESSION, challenges_completed=4)
    progression.register(tool())
    assert not progression.available("calculation_engine")  # needed in C4, unlocked after C6


async def test_executor_path_validates_arguments_and_returns_the_record() -> None:
    registry = ToolRegistry()
    registry.register(tool())
    executor = ToolExecutor(registry)
    payload: dict[str, Any] = {
        "calculation_type": "growth_yoy",
        "inputs": {
            "current": {"value": "120", "unit": "currency", "currency": "USD", "evidence_id": "E1"},
            "prior": {"value": "100", "unit": "currency", "currency": "USD", "evidence_id": "E2"},
        },
    }
    result = await executor.execute("calculation_engine", payload)
    assert result.status is ToolStatus.OK
    assert result.cache_hit is False
    assert result.data["record"]["input_evidence"] == {"current": "E1", "prior": "E2"}


async def test_executor_reports_a_calc_error_as_an_error_not_a_number() -> None:
    registry = ToolRegistry()
    registry.register(tool())
    executor = ToolExecutor(registry)
    payload: dict[str, Any] = {
        "calculation_type": "growth_yoy",
        "inputs": {
            "current": {"value": "1", "unit": "currency", "currency": "USD", "evidence_id": "E1"},
            "prior": {"value": "0", "unit": "currency", "currency": "USD", "evidence_id": "E2"},
        },
    }
    result = await executor.execute("calculation_engine", payload)
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "prior value is zero" in result.error
    assert not result.data
    assert len(result.attempts) == 1  # a CalcError is never retried


# ------------------------------------------------------------------------------- formula docs
def test_every_formula_is_documented_with_a_reference_and_a_verification_record() -> None:
    docs = load_formula_docs()
    assert set(docs) == set(FORMULAS)
    for formula_id, doc in docs.items():
        assert doc.references, formula_id
        assert doc.guards, formula_id
        assert doc.verification.method
        assert doc.verification.date == "2026-10-07"
        assert doc.formula
        assert doc.definition


def test_documentation_that_drifts_from_the_registry_fails_loudly(tmp_path: Path) -> None:
    raw = yaml.safe_load(FORMULAS_YAML.read_text(encoding="utf-8"))
    missing = {"formulas": [f for f in raw["formulas"] if f["id"] != "cagr"]}
    path = tmp_path / "missing.yaml"
    path.write_text(yaml.safe_dump(missing), encoding="utf-8")
    with pytest.raises(ConfigError, match=r"undocumented=.*cagr"):
        load_formula_docs(path)

    extra = {"formulas": [*raw["formulas"], {**raw["formulas"][0], "id": "phantom"}]}
    path = tmp_path / "extra.yaml"
    path.write_text(yaml.safe_dump(extra), encoding="utf-8")
    with pytest.raises(ConfigError, match=r"unregistered=.*phantom"):
        load_formula_docs(path)


def test_documentation_must_match_calculation_type_and_inputs(tmp_path: Path) -> None:
    raw = yaml.safe_load(FORMULAS_YAML.read_text(encoding="utf-8"))
    wrong_type = {"formulas": [dict(f) for f in raw["formulas"]]}
    next(f for f in wrong_type["formulas"] if f["id"] == "cagr")["calc_type"] = "roe"
    path = tmp_path / "type.yaml"
    path.write_text(yaml.safe_dump(wrong_type), encoding="utf-8")
    with pytest.raises(ConfigError, match="wrong calculation type"):
        load_formula_docs(path)

    wrong_inputs = {"formulas": [dict(f) for f in raw["formulas"]]}
    next(f for f in wrong_inputs["formulas"] if f["id"] == "cagr")["inputs"] = {"start": "x"}
    path = tmp_path / "inputs.yaml"
    path.write_text(yaml.safe_dump(wrong_inputs), encoding="utf-8")
    with pytest.raises(ConfigError, match="documents inputs"):
        load_formula_docs(path)


def test_an_unreadable_or_malformed_formula_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot load"):
        load_formula_docs(tmp_path / "absent.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("formulas: [{id: x}]", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot load"):
        load_formula_docs(bad)


def test_every_calculation_type_resolves_to_a_documented_formula() -> None:
    from tools.calc_models import CalcParams
    from tools.calc_registry import resolve_formula

    docs = load_formula_docs()
    variants = {
        CalcType.MARGIN: CalcParams(kind="net"),
        CalcType.LEVERAGE: CalcParams(kind="debt_to_equity"),
        CalcType.SUMMARY_STATISTICS: CalcParams(statistic="mean"),
    }
    for calc_type in CalcType:
        spec = resolve_formula(calc_type, variants.get(calc_type, CalcParams()))
        assert spec.formula_id in docs
        assert spec.calc_type is calc_type


# ------------------------------------------------------------------------------- adapter for T09
async def test_the_peer_adapter_runs_the_same_formulas() -> None:
    engine = DecimalCalculator()
    assert await engine.compute("growth", {"current": D("120"), "prior": D("100")}) == D("0.2")
    assert await engine.compute("ratio", {"numerator": D("25"), "denominator": D("100")}) == D(
        "0.25"
    )


async def test_the_peer_adapter_returns_none_where_the_tool_would_raise() -> None:
    engine = DecimalCalculator()
    assert await engine.compute("growth", {"current": D("1"), "prior": D("0")}) is None
    assert await engine.compute("growth", {"current": D("1"), "prior": D("-5")}) is None
    assert await engine.compute("ratio", {"numerator": D("1"), "denominator": D("0")}) is None
    assert await engine.compute("growth", {"current": D("1")}) is None


async def test_the_peer_adapter_rejects_an_unknown_operation() -> None:
    with pytest.raises(CalcError, match="not supported"):
        await DecimalCalculator().compute("irr", {"x": D(1)})
