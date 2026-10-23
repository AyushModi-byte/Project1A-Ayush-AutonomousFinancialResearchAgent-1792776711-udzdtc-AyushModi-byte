"""Executor prompts, observation summaries and configuration (P24)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.exec_config import load_executor_config
from agent.exec_prompt import build_step_prompt, build_system_prompt, render_tools, summarize_result
from agent.prompts import (
    EXECUTOR_REPAIR,
    EXECUTOR_STEP,
    EXECUTOR_SYSTEM,
    EXECUTOR_VERSION,
    fingerprint,
    render_executor_repair,
)
from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import ToolStatus
from ara.models.evidence import ToolResult
from tests.unit.exec_support import CFG, make_registry
from tests.unit.plan_support import step

#: Fingerprint of executor/v1. Editing an executor prompt changes it: bump EXECUTOR_VERSION, re-pin.
PINNED = {"executor/v1": "a23ec35bb03c9f9a"}


def test_the_executor_prompt_is_pinned_to_its_version() -> None:
    current = fingerprint(EXECUTOR_SYSTEM, EXECUTOR_STEP, EXECUTOR_REPAIR)
    assert PINNED[EXECUTOR_VERSION] == current, (
        f"executor prompt changed: bump the version, pin {current!r}"
    )


def test_the_system_prompt_follows_the_a71_structure() -> None:
    order = ["ROLE:", "CAPABILITIES:", "CONSTRAINTS:", "OUTPUT FORMAT:"]
    positions = [EXECUTOR_SYSTEM.index(p) for p in order]
    assert positions == sorted(positions)
    for rule in (
        "Never fabricate",
        "cite",
        "at least two sources",
        "report both values",
        "Do not make investment recommendations",
    ):
        assert rule.lower() in EXECUTOR_SYSTEM.lower()


# ---------------------------------------------------------------------------- registry injection
def test_only_callable_tools_are_listed_with_required_arguments_marked() -> None:
    text = render_tools(
        make_registry(
            disabled=("fact_checker",), names=("web_search", "fact_checker", "company_profile")
        )
    )
    lines = text.splitlines()
    assert [ln.split("(")[0] for ln in lines] == [
        "- company_profile",
        "- web_search",
    ]  # sorted, enabled only
    assert "message*: string" in text
    assert "repeat: integer" in text
    assert "Return the message it was given" in text  # the description is injected


def test_a_step_prompt_lists_only_the_steps_candidate_tools() -> None:
    reg = make_registry(names=("web_search", "fact_checker", "company_profile"))
    only = render_tools(reg, ("web_search",))
    assert [ln.split("(")[0] for ln in only.splitlines()] == ["- web_search"]
    assert "fact_checker" not in build_system_prompt(
        reg, calls_left=5, max_iterations=3, only=("web_search", "company_profile")
    )
    assert render_tools(reg, ("not_a_tool",)) == "(no tools are available)"
    assert render_tools(reg, None) == render_tools(reg)


def test_an_empty_registry_says_so() -> None:
    assert render_tools(make_registry(names=())) == "(no tools are available)"


def test_the_budget_line_states_the_remaining_calls_or_their_absence() -> None:
    reg = make_registry()
    assert "at most 12 logical tool calls remain" in build_system_prompt(
        reg, calls_left=12, max_iterations=3
    )
    assert "no call budget is enforced" in build_system_prompt(
        reg, calls_left=None, max_iterations=3
    )
    assert "at most 3 iterations" in build_system_prompt(reg, calls_left=1, max_iterations=3)


# ---------------------------------------------------------------------------- step prompt
def prompt(**kw: Any) -> str:
    base: dict[str, Any] = {
        "today": "2026-10-09",
        "iteration": 1,
        "config": CFG,
        "observations": [],
    }
    base.update(kw)
    return build_step_prompt(
        step(
            "s1",
            ("web_search", "financial_data_api"),
            subject_tickers=("MSFT", "AAPL"),
            priority=2,
        ),
        **base,
    )


def test_the_step_prompt_states_the_step_the_candidates_and_the_subjects() -> None:
    text = prompt()
    assert "STEP s1 (priority 2, iteration 1 of 3)" in text
    assert "Candidate tools in order of preference: web_search, financial_data_api" in text
    assert "Companies: MSFT, AAPL" in text
    assert "(none yet)" in text
    assert "2026-10-09" in text


def test_memory_and_tool_notes_and_feedback_are_included_when_present() -> None:
    s = step(
        "s1",
        ("sec_filing_search", "web_search"),
        satisfiable_from_memory=True,
        memory_rationale="memory holds rec-1",
        tool_rationale="filings are audited",
    )
    text = build_step_prompt(
        s,
        today="2026-10-09",
        iteration=2,
        config=CFG,
        observations=["o1"],
        feedback=["Your last call repeated an earlier one."],
    )
    assert "Memory note: memory holds rec-1" in text
    assert "Tool note: filings are audited" in text
    assert "Feedback on your last turn:\n- Your last call repeated an earlier one." in text


def test_a_step_with_no_notes_has_none() -> None:
    assert "Memory note" not in prompt()
    assert "Feedback" not in prompt()


def test_only_the_most_recent_observations_are_replayed() -> None:
    text = prompt(observations=[f"obs-{i}" for i in range(6)])
    block = text.split("<observations>")[1]
    assert "obs-5" in block
    assert "obs-3" in block
    assert "obs-2" not in block


def test_the_repair_addendum_lists_the_problems() -> None:
    assert "- tool x is not a candidate" in render_executor_repair(
        problems="- tool x is not a candidate"
    )


# ---------------------------------------------------------------------------- observation summaries
def result(status: ToolStatus = ToolStatus.OK, **kw: Any) -> ToolResult:
    base: dict[str, Any] = {"tool": "web_search", "status": status, "data": {"answer": "x" * 50}}
    base.update(kw)
    return ToolResult(**base)


def test_a_success_summary_has_a_status_line_and_the_payload() -> None:
    text = summarize_result(result(), 500)
    assert text.startswith("[web_search] status=ok\n")
    assert "answer" in text


def test_a_long_payload_is_truncated_and_says_how_long_it_was() -> None:
    text = summarize_result(result(data={"answer": "y" * 3000}), 300)
    assert "[truncated," in text
    assert len(text) < 450


def test_a_failure_is_stated_plainly_with_its_message() -> None:
    text = summarize_result(result(ToolStatus.ERROR, data={}, error="HTTP 503"), 300)
    assert text == "[web_search] status=error error: HTTP 503"


def test_a_cached_or_fallback_result_is_labelled() -> None:
    cached = summarize_result(result(cache_hit=True), 300)
    fallback = summarize_result(
        result(ToolStatus.FALLBACK, served_by="news_sentiment", confidence_penalty=0.1), 300
    )
    assert "(cached)" in cached
    assert "served_by=news_sentiment" in fallback


# ---------------------------------------------------------------------------- configuration
def test_the_shipped_executor_config_has_the_prd_iteration_bound() -> None:
    cfg = load_executor_config()
    assert cfg.loop.max_iterations == 3  # PRD §17
    assert cfg.guards.duplicate_replan_after == 2  # PRD §56
    assert cfg.report_tool == "report_generator"


RAW = yaml.safe_load((project_root() / "config" / "executor.yaml").read_text("utf-8"))


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r["loop"].update(max_iterations=0), "max_iterations"),
        (lambda r: r["loop"].update(max_iterations=11), "max_iterations"),
        (lambda r: r["loop"].update(observation_max_chars=10), "observation_max_chars"),
        (lambda r: r["guards"].update(duplicate_replan_after=0), "duplicate_replan_after"),
        (lambda r: r.pop("report_tool"), "report_tool"),
        (lambda r: r.update(surprise=1), "surprise"),
    ],
)
def test_an_invalid_executor_config_is_a_configuration_error(
    tmp_path: Path, mutate: Callable[[dict[str, Any]], object], message: str
) -> None:
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    mutate(raw)
    (tmp_path / "executor.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_executor_config(tmp_path)


def test_a_missing_executor_config_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_executor_config(tmp_path)


def test_fixed_choices_are_listed_so_the_model_does_not_invent_values() -> None:
    from agent.exec_prompt import _type_of

    assert _type_of({"type": "string", "enum": ["a", "b"]}) == "one of a|b"
    assert _type_of({"type": "array", "items": {"type": "string", "enum": ["x", "y"]}}) == "[x|y]"
    assert _type_of({"type": "integer"}) == "integer"


def test_the_choices_of_nested_enums_are_listed_with_the_tool() -> None:
    from agent.exec_prompt import _nested_choices
    from ara.schema import json_schema
    from tools.calc_models import CalculationArgs

    text = _nested_choices(json_schema(CalculationArgs))
    assert text.startswith(" Allowed values:")
    assert "Unit is one of currency|percent" in text
    assert _nested_choices({"properties": {}}) == ""


def test_a_step_naming_no_company_is_shown_the_companies_the_run_is_about() -> None:
    def prompt(scope: tuple[str, ...]) -> str:
        return build_step_prompt(
            step("s3", ("calculation_engine",)),
            today="2026-10-09",
            iteration=1,
            config=CFG,
            observations=[],
            scope=scope,
        )

    assert "MSFT" in prompt(("MSFT",))
    assert "Companies: none named" in prompt(("MSFT",))
    assert "research is about" not in prompt(())
