"""The self-reflection pass: model proposes, rules dispose (P26; PRD §57, source A7.2)."""

from __future__ import annotations

from typing import Any

import pytest

from ara.errors import LLMResponseError
from graph.gap_prompts import REFLECTION_VERSION, reflection_fingerprint
from graph.gap_reflect import ReflectionInput, reflect
from tests.unit.gap_support import CFG, ScriptedReflector
from tests.unit.plan_support import catalog

REFL = CFG.reflection
PRODUCERS = {
    "company_overview": ("company_profile", "web_search"),
    "financial_analysis": ("financial_data_api", "sec_filing_search"),
    "key_developments": ("news_sentiment", "web_search"),
}
SECTIONS = list(PRODUCERS)
#: The v1 prompt text. Changing it changes this: bump REFLECTION_VERSION and re-pin.
PINNED = {"gap_reflection/v1": "145ce809e5828352"}


def inp(**kw: Any) -> ReflectionInput:
    base: dict[str, Any] = {
        "question": "Profile Microsoft",
        "today": "2026-10-09",
        "researchable": SECTIONS,
        "coverage": dict.fromkeys(SECTIONS, "complete"),
        "weak": {},
        "producers": PRODUCERS,
        "catalog": catalog(),
        "used": {
            "company_overview": frozenset({"company_profile"}),
            "financial_analysis": frozenset({"financial_data_api"}),
            "key_developments": frozenset({"news_sentiment"}),
        },
        "calls_left": 20,
        "steps_left": 10,
        "tickers": ("MSFT",),
    }
    base.update(kw)
    return ReflectionInput(**base)


def proposal(section: str, tool: str, **kw: Any) -> dict[str, Any]:
    return {"section": section, "tool": tool, "objective": f"Look again at {section}", **kw}


# ---------------------------------------------------------------------------- skipped
@pytest.mark.parametrize(
    ("cfg_update", "kw", "why"),
    [
        ({"enabled": False}, {}, "disabled"),
        ({"max_extra_steps": 0}, {}, "no extra steps"),
        ({}, {"calls_left": 1}, "logical calls"),
        ({}, {"steps_left": 1}, "steps remain"),
    ],
)
async def test_the_pass_is_skipped_with_a_reason(
    cfg_update: dict[str, Any], kw: dict[str, Any], why: str
) -> None:
    llm = ScriptedReflector()
    out = await reflect(inp(**kw), REFL.model_copy(update=cfg_update), llm)
    assert out.method == "skipped"
    assert why in (out.skipped_because or "")
    assert llm.prompts == []


# ---------------------------------------------------------------------------- model path
async def test_the_model_proposes_and_a_valid_step_is_built() -> None:
    llm = ScriptedReflector(
        {
            "gaps": [{"section": "key_developments", "issue": "only one dated item"}],
            "extra_steps": [proposal("key_developments", "web_search", rationale="find more")],
        }
    )
    out = await reflect(inp(), REFL, llm)
    assert out.method == "llm"
    assert out.tokens_used == 30
    assert out.gaps == {"key_developments": "only one dated item"}
    (step,) = out.steps
    assert step.step_id == "refl1_key_developments"
    assert step.tool_candidates == ("web_search",)
    assert step.target_sections == ("key_developments",)
    assert step.subject_tickers == ("MSFT",)
    assert "AVAILABLE TOOLS" in llm.prompts[0]
    assert "Profile Microsoft" in llm.prompts[0]


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        (proposal("executive_summary", "web_search"), "not a section a research step can produce"),
        (proposal("key_developments", "fact_checker"), "not an available producer"),
        (proposal("key_developments", "news_sentiment"), "not an available producer"),
        (proposal("not_a_section", "web_search"), "not a section"),
    ],
)
async def test_rules_reject_what_the_model_may_not_do_and_say_why(
    bad: dict[str, Any], reason: str
) -> None:
    out = await reflect(inp(), REFL, ScriptedReflector({"extra_steps": [bad]}))
    assert out.steps == ()
    assert len(out.rejected) == 1
    assert reason in out.rejected[0]


async def test_an_open_circuit_or_unavailable_tool_is_not_proposable() -> None:
    cat = catalog(open_circuits=("web_search",), unavailable=("company_profile",))
    reply = {"extra_steps": [proposal("key_developments", "web_search")]}
    out = await reflect(inp(catalog=cat), REFL, ScriptedReflector(reply))
    assert out.steps == ()
    assert "web_search" in out.rejected[0]


async def test_the_extra_step_cap_bounds_an_ambitious_model() -> None:
    many = [proposal(s, t) for s, tools in PRODUCERS.items() for t in tools]
    cfg = REFL.model_copy(update={"max_extra_steps": 2})
    out = await reflect(inp(used={}), cfg, ScriptedReflector({"extra_steps": many[:6]}))
    assert len(out.steps) == 2
    assert any("cap (2)" in r for r in out.rejected)


async def test_the_cap_never_exceeds_the_remaining_budget() -> None:
    reply = {
        "extra_steps": [
            proposal("key_developments", "web_search"),
            proposal("company_overview", "web_search"),
        ]
    }
    cfg = REFL.model_copy(update={"min_calls_remaining": 1, "min_steps_remaining": 1})
    out = await reflect(inp(calls_left=1, used={}), cfg, ScriptedReflector(reply))
    assert len(out.steps) == 1


async def test_a_duplicate_proposal_is_dropped() -> None:
    twice = proposal("key_developments", "web_search")
    out = await reflect(inp(), REFL, ScriptedReflector({"extra_steps": [twice, twice]}))
    assert len(out.steps) == 1
    assert "already proposed" in out.rejected[0]


async def test_a_gap_about_an_unknown_section_is_ignored() -> None:
    reply = {
        "gaps": [
            {"section": "sources", "issue": "x"},
            {"section": "company_overview", "issue": "thin"},
        ]
    }
    out = await reflect(inp(), REFL, ScriptedReflector(reply))
    assert out.gaps == {"company_overview": "thin"}


# ---------------------------------------------------------------------------- rules path
async def test_without_a_model_the_rules_propose_for_weak_and_uncovered_sections() -> None:
    state = inp(
        coverage={
            "company_overview": "complete",
            "financial_analysis": "missing",
            "key_developments": "complete",
        },
        weak={"company_overview": "answered by a fallback"},
    )
    out = await reflect(state, REFL, None)
    assert out.method == "rules"
    assert set(out.gaps) == {"company_overview", "financial_analysis"}
    by_section = {s.target_sections[0]: s for s in out.steps}
    assert set(by_section) == {"company_overview", "financial_analysis"}
    assert by_section["company_overview"].tool_candidates[0] == "web_search"


async def test_a_clean_covered_run_gets_no_extra_steps_from_the_rules() -> None:
    out = await reflect(inp(), REFL, None)
    assert (out.method, out.gaps, out.steps) == ("rules", {}, ())


async def test_a_failing_model_falls_back_to_the_rules_and_says_so() -> None:
    state = inp(coverage=dict.fromkeys(SECTIONS, "missing"))
    llm = ScriptedReflector(LLMResponseError("bad json", provider="x"))
    out = await reflect(state, REFL, llm)
    assert out.method == "rules"
    assert out.steps
    assert any("reflection model failed" in n for n in out.notes)


def test_the_prompt_version_is_pinned_to_its_text() -> None:
    assert REFLECTION_VERSION in PINNED, "a new prompt version needs a new pin"
    assert PINNED[REFLECTION_VERSION] == reflection_fingerprint(), (
        f"the reflection prompt changed: bump REFLECTION_VERSION and pin "
        f"{reflection_fingerprint()!r}"
    )
