"""``config/fallbacks.yaml`` tool chains: every tool has one, checked against the code (P34)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from agent.fallback_chains import _variant_args
from ara.config import project_root
from ara.error_policy import RecoveryAction
from ara.fallbacks import StepKind, ToolChain, ToolFallbackStep, load_fallbacks
from tests.unit.fallback_support import MODELS, registry
from tools.manifest import load_manifest

CONFIG = load_fallbacks()
MANIFEST_TOOLS = set(load_manifest().tools)
NON_PURE = {n: c for n, c in CONFIG.tool_chains.items() if not c.pure_local}

SAMPLES: dict[str, dict[str, Any]] = {
    "financial_data_api": {
        "ticker": "MSFT",
        "statement_type": "income",
        "period": "annual",
        "years": 3,
        "providers": ["fmp"],
    },
    "web_search": {"query": "msft", "providers": ["tavily"]},
    "earnings_transcript": {"ticker": "MSFT", "quarter": "Q4", "year": 2026, "sources": ["fmp"]},
    "sec_filing_search": {
        "ticker": "MSFT",
        "filing_type": "10-K",
        "section": "mdna",
        "concepts": ["Revenues"],
    },
}


# ---------------------------------------------------------------------------- coverage (ERR-002)
def test_every_manifest_tool_has_a_chain_and_no_chain_is_for_an_unknown_tool() -> None:
    assert set(CONFIG.tool_chains) == MANIFEST_TOOLS
    assert len(MANIFEST_TOOLS) == 12


@pytest.mark.parametrize("tool", sorted(NON_PURE))
def test_each_tool_has_at_least_two_fallbacks_that_exist(tool: str) -> None:
    real = [s for s in NON_PURE[tool].steps if s.kind is not StepKind.UNIMPLEMENTED]
    assert len(real) >= 2, f"{tool} has only {[s.id for s in real]}"


def test_the_only_tool_without_a_chain_is_the_pure_local_one_and_it_says_why() -> None:
    pure = {n: c for n, c in CONFIG.tool_chains.items() if c.pure_local}
    assert set(pure) == {"calculation_engine"}
    assert "second implementation" in (pure["calculation_engine"].justification or "")


def test_every_unimplemented_step_names_a_debt_entry_that_exists() -> None:
    ledger = (project_root() / "docs" / "TECHNICAL_DEBT.md").read_text(encoding="utf-8")
    ids = set(re.findall(r"^\| (TD-\d+) \|", ledger, flags=re.MULTILINE))
    steps = [s for c in CONFIG.tool_chains.values() for s in c.steps]
    unbuilt = [s for s in steps if s.kind is StepKind.UNIMPLEMENTED]
    assert unbuilt
    assert {s.debt for s in unbuilt} <= ids


def test_a_chain_lists_memory_last_among_the_executable_kinds() -> None:
    for tool, chain in NON_PURE.items():
        kinds = [s.kind for s in chain.steps if s.kind in {StepKind.VARIANT, StepKind.MEMORY}]
        if StepKind.MEMORY in kinds:
            assert kinds.index(StepKind.MEMORY) == len(kinds) - 1, tool


# ---------------------------------------------------------------------------- against the code
def test_every_variant_argument_is_a_field_of_the_tools_own_input_model() -> None:
    for tool in CONFIG.tool_chains:
        for step in CONFIG.wired_steps(tool):
            fields = set(MODELS[tool].model_fields)
            named = set(step.override) | set(step.requires) | set(step.minus_tried)
            assert named <= fields, f"{tool}.{step.id} names {named - fields}"


def test_every_variant_is_a_valid_call_of_the_tool_it_varies() -> None:
    shim = registry()
    for tool in CONFIG.tool_chains:
        for step in CONFIG.wired_steps(tool):
            base = shim.validate_args(tool, SAMPLES[tool])
            variant, why = _variant_args(base, step, {})
            assert variant is not None, f"{tool}.{step.id} does not apply to its sample: {why}"
            shim.validate_args(tool, variant)


def test_the_tools_that_walk_a_chain_are_exactly_those_with_a_variant() -> None:
    walking = {t for t in CONFIG.tool_chains if CONFIG.wired_steps(t)}
    assert walking == set(SAMPLES)


# ---------------------------------------------------------------------------- the two tables
def test_a_step_listed_in_both_tables_costs_the_same_in_each() -> None:
    for tool, steps in CONFIG.chains.items():
        chain = CONFIG.tool_chains.get(tool)
        if chain is None:
            continue
        for step in chain.steps:
            if step.id in steps and step.kind is StepKind.INTERNAL:
                assert step.penalty == steps[step.id].penalty, f"{tool}.{step.id}"


def test_the_walk_policy_names_real_recovery_actions() -> None:
    actions = {a.value for a in RecoveryAction}
    assert set(CONFIG.walk.skip_actions) <= actions


# ---------------------------------------------------------------------------- the model refuses
def _step(**kw: Any) -> ToolFallbackStep:
    base: dict[str, Any] = {"id": "a_step", "kind": "variant", "penalty": 0.1, "note": "n"}
    return ToolFallbackStep.model_validate({**base, **kw})


def test_a_variant_that_changes_nothing_is_refused() -> None:
    with pytest.raises(ValidationError, match="changes nothing"):
        _step()


def test_a_variant_must_cost_confidence() -> None:
    with pytest.raises(ValidationError, match="must cost confidence"):
        _step(override={"a": 1}, penalty=0.0)


def test_an_unimplemented_step_must_name_its_debt() -> None:
    with pytest.raises(ValidationError, match="technical-debt"):
        _step(kind="unimplemented")


def test_only_a_variant_carries_arguments() -> None:
    with pytest.raises(ValidationError, match="only a variant"):
        _step(kind="memory", override={"a": 1})


def test_a_chain_needs_steps_or_a_reason() -> None:
    with pytest.raises(ValidationError, match="pure_local"):
        ToolChain()
    with pytest.raises(ValidationError, match="must say why"):
        ToolChain(pure_local=True)
    with pytest.raises(ValidationError, match="repeats a step id"):
        ToolChain(steps=(_step(override={"a": 1}), _step(override={"a": 2})))


def test_a_missing_file_is_a_config_error(tmp_path: Path) -> None:
    from ara.errors import ConfigError

    with pytest.raises(ConfigError):
        load_fallbacks(tmp_path / "absent.yaml")
