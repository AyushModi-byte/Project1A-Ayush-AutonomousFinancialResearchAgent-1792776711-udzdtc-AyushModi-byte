"""Rendering of assumptions and the Challenge 6 document (P22)."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from agent.disambig_assumptions import (
    build_question,
    parse_answer,
    render_scope_and_assumptions,
)
from agent.disambig_config import load_disambiguation_config
from agent.disambig_doc import render_disambiguation_doc
from agent.disambig_models import DecisionRecord
from ara.config import project_root
from ara.models.planning import Interpretation
from tests.unit.disambig_support import AMAZON, BANKS, MARKETS, analysed, config_with, disambiguator
from tests.unit.query_support import ScriptedLLM, company, draft

SCRIPT = project_root() / "scripts" / "generate_challenge6_doc.py"
DOC = project_root() / "docs" / "challenges" / "challenge_6_disambiguation_logic.md"


async def record(query: str, **kwargs: Any) -> DecisionRecord:
    req, analysis = await analysed(query, **kwargs)
    return disambiguator().decide(req, analysis)


# ---------------------------------------------------------------------------- scope section
async def test_the_scope_section_lists_each_assumption_with_what_was_not_chosen() -> None:
    text = render_scope_and_assumptions(await record(BANKS))
    assert text.startswith("**Assumptions.**")
    assert "- **Entity set:** six US large-cap banks" in text
    assert "_Not chosen:_ US regional banks; global banks" in text
    assert "_Why:_" in text
    assert "_(confidence 55%)_" in text


async def test_the_scope_section_carries_the_edge_case_disclosure_and_the_ceiling() -> None:
    text = render_scope_and_assumptions(await record(BANKS))
    assert "**Rapid change:**" in text
    assert "2026-10-09" in text
    assert "**Confidence ceiling:** 80%" in text


async def test_an_unambiguous_request_says_no_assumptions_were_needed() -> None:
    text = render_scope_and_assumptions(await record("Describe Coca-Cola's business model."))
    assert text == "The request was specific; no scope assumptions were needed."


async def test_a_suppressed_question_is_disclosed() -> None:
    text = render_scope_and_assumptions(await record(MARKETS, interactive=False))
    assert "**Clarification not asked.**" in text


async def test_an_answered_question_is_quoted() -> None:
    d = disambiguator()
    req, analysis = await analysed(MARKETS)
    done = d.apply_answer(d.decide(req, analysis), req, analysis, "2")
    assert "Asked once; the answer was: '2'." in render_scope_and_assumptions(done)


async def test_a_private_company_is_disclosed_in_the_scope_section() -> None:
    llm = ScriptedLLM(draft(query_type="risk", entities=[company("SpaceX", None, "private")]))
    text = render_scope_and_assumptions(await record("Risk assessment of SpaceX", llm=llm))
    assert "**Private company:**" in text
    assert "no SEC filings to cite" in text
    assert "**Confidence ceiling:** 50%" in text


async def test_verified_history_and_its_absence_are_both_rendered() -> None:
    known = render_scope_and_assumptions(
        await record("What happened in the 2009 bank stress tests?")
    )
    assert "**Historical context (verified facts only):**" in known
    assert "7 May 2009" in known
    unknown = render_scope_and_assumptions(
        await record("What happened in the 2007 bank stress tests?")
    )
    assert "**Historical context not verified:** No verified fact covers 2007" in unknown


# ---------------------------------------------------------------------------- question and answers
def readings(*labels: str) -> list[Interpretation]:
    return [
        Interpretation(label=label, probability=p)
        for label, p in zip(labels, (0.4, 0.3, 0.2, 0.1, 0.05), strict=False)
    ]


def test_the_question_offers_at_most_max_options_likeliest_first() -> None:
    question, options = build_question(readings("a", "b", "c", "d", "e"), 3)
    assert options == ("a", "b", "c")
    assert question.count("\n  ") == 3
    assert "option 1 (a)" in question


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("1", 0),
        ("Option 2", 1),
        ("#3", 2),
        ("3.", 2),
        ("I meant Bravo please", 1),
        ("0", None),
        ("4", None),
        ("alpha or bravo", None),
        ("", None),
    ],
)
def test_answers_are_parsed_to_an_option_or_none(answer: str, expected: int | None) -> None:
    assert parse_answer(answer, ("Alpha", "Bravo", "Charlie")) == expected


# ---------------------------------------------------------------- the generated document
def load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("generate_challenge6_doc", SCRIPT)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_the_committed_challenge_6_document_is_current() -> None:
    """The document is generated; a code or config change that alters it must regenerate it."""
    assert DOC.read_text(encoding="utf-8") == asyncio.run(load_script().build())


def test_the_document_states_the_rule_the_decision_and_the_alternatives() -> None:
    text = DOC.read_text(encoding="utf-8")
    assert "# Challenge 6 - Disambiguation logic" in text
    assert "### `What's happening with the banks?`" in text
    assert "**ASSUME**" in text
    for reading in (
        "US regional banks",
        "Global banks",
        "Bank failures, runs and crypto-bank stress",
    ):
        assert reading in text
    assert "At most one question" in text
    assert "not the record of a live run" in text


async def test_the_documents_numbers_come_from_the_config_in_force() -> None:
    req, analysis = await analysed(BANKS)
    cfg = config_with(lambda r: r["decision"].update(ask_ambiguity=0.9, dominance=0.6))
    rec = disambiguator(cfg).decide(req, analysis)
    text = render_disambiguation_doc([rec], cfg, provenance="test")
    assert "ambiguity >= **0.90**" in text
    assert "below **0.60**" in text
    assert "**Provenance.** test" in text
    default = render_disambiguation_doc([rec], load_disambiguation_config(), provenance="test")
    assert "ambiguity >= **0.75**" in default


async def test_an_asking_record_includes_the_question_in_the_document() -> None:
    req, analysis = await analysed(MARKETS)
    rec = disambiguator().decide(req, analysis)
    text = render_disambiguation_doc([rec], load_disambiguation_config(), provenance="x")
    assert "The single question that would be put to the user:" in text
    assert "Which did you mean?" in text


async def test_contrasting_records_get_their_own_section() -> None:
    req, a1 = await analysed(BANKS)
    _, a2 = await analysed(AMAZON)
    d = disambiguator()
    text = render_disambiguation_doc(
        [d.decide(req, a1), d.decide(req, a2)], load_disambiguation_config(), provenance="x"
    )
    assert "## 3. Contrast: requests decided differently" in text


def test_the_script_check_flag_passes_on_the_committed_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = load_script()
    monkeypatch.setattr(sys, "argv", ["generate_challenge6_doc.py", "--check"])
    assert module.main() == 0
