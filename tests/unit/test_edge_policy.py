"""Edge-case policy handlers (P22; PRD §15, FR-009, FR-010)."""

from __future__ import annotations

from datetime import date
from typing import Literal

import pytest

from agent.disambig_config import load_disambiguation_config
from agent.edge_models import CompanyHistory, DataGap, PolicyKind, PolicyNote
from agent.edge_policy import apply_edge_policies, combined_confidence_cap
from agent.query_models import AnalysisResult
from ara.models.planning import Request
from tests.unit.disambig_support import analysed, company, config_with, disambiguator, draft
from tests.unit.query_support import ScriptedLLM

CFG = load_disambiguation_config()


async def private_analysis(
    hint: str = "private", name: str = "SpaceX"
) -> tuple[Request, AnalysisResult]:
    llm = ScriptedLLM(draft(query_type="risk", complexity=2, entities=[company(name, None, hint)]))
    return await analysed(f"Risk assessment of {name}", llm)


# ---------------------------------------------------------------------------- private company
async def test_a_private_company_drops_the_sec_tools_and_never_cites_a_filing() -> None:
    _, analysis = await private_analysis()
    [note] = apply_edge_policies(analysis, CFG)
    assert note.kind is PolicyKind.PRIVATE_COMPANY
    assert note.subject == "SpaceX"
    assert set(note.effects.exclude_tools) == {"sec_filing_search", "company_profile"}
    assert set(note.effects.prefer_tools) == {"web_search", "news_sentiment"}
    assert note.effects.confidence_cap == 0.5
    assert "no SEC filings to cite" in note.disclosure
    assert "no 10-K, 10-Q or 8-K was or will be presented" in note.disclosure
    assert any("cite an SEC filing for SpaceX" in f for f in note.forbidden)


async def test_the_private_policy_only_removes_tools_it_never_adds_a_source() -> None:
    _, analysis = await private_analysis()
    [note] = apply_edge_policies(analysis, CFG)
    assert not set(note.effects.prefer_tools) & set(note.effects.exclude_tools)
    assert note.effects.prefer_forms == ()
    assert note.effects.exempt_metrics == ()


@pytest.mark.parametrize(
    ("hint", "phrase"),
    [
        ("private", "privately held (the model's unverified reading)"),
        ("foreign", "listed outside the US (the model's unverified reading)"),
        ("public_us", "described as US-listed by the model, but is not in the SEC table"),
        ("unknown", "not an SEC registrant in the company-tickers table"),
    ],
)
async def test_the_disclosure_says_what_is_known_and_what_is_only_the_models_claim(
    hint: str, phrase: str
) -> None:
    _, analysis = await private_analysis(hint)
    [note] = apply_edge_policies(analysis, CFG)
    assert phrase in note.disclosure


async def test_the_private_policy_records_an_assumption_with_its_alternatives() -> None:
    _, analysis = await private_analysis()
    [note] = apply_edge_policies(analysis, CFG)
    assumption = note.assumption
    assert assumption is not None
    assert assumption.dimension == "entity_identifier"
    assert "ask for a ticker or CIK" in assumption.alternatives


async def test_two_private_companies_get_two_notes_with_distinct_assumption_ids() -> None:
    llm = ScriptedLLM(
        draft(
            query_type="comparison",
            complexity=3,
            entities=[company("SpaceX", None, "private"), company("Stripe", None, "private")],
        )
    )
    _, analysis = await analysed("Compare SpaceX and Stripe", llm)
    notes = apply_edge_policies(analysis, CFG)
    ids = [n.assumption.assumption_id for n in notes if n.assumption]
    assert len(notes) == 2
    assert len(set(ids)) == 2


async def test_an_ambiguous_name_is_not_called_private() -> None:
    llm = ScriptedLLM(draft(query_type="company_profile", entities=[company("Target")]))
    _, analysis = await analysed("Tell me about Target", llm)
    assert analysis.resolutions[0].resolution == "ambiguous"
    assert apply_edge_policies(analysis, CFG) == ()


async def test_an_identified_company_triggers_no_private_note() -> None:
    _, analysis = await analysed("Describe Coca-Cola's business model.")
    assert apply_edge_policies(analysis, CFG) == ()


async def test_the_private_path_flows_through_the_disambiguator_without_crashing() -> None:
    req, analysis = await private_analysis()
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "assume"
    assert [n.kind for n in record.policy_notes] == [PolicyKind.PRIVATE_COMPANY]
    assert record.confidence_cap == 0.5
    assert any(a.dimension == "entity_identifier" for a in record.assumptions)


# ---------------------------------------------------------------- recent IPO / short history
def history(
    status: Literal["established", "recent_ipo"] = "established",
    months: float | None = 60,
    annual: bool | None = True,
) -> CompanyHistory:
    return CompanyHistory(
        name="Newco", status=status, months_since_first_filing=months, has_annual_report=annual
    )


async def notes_for(*histories: CompanyHistory) -> tuple[PolicyNote, ...]:
    _, analysis = await analysed("Describe Coca-Cola's business model.")
    return apply_edge_policies(analysis, CFG, histories=histories)


async def test_a_recent_ipo_prefers_registration_forms_and_exempts_co3_with_disclosure() -> None:
    [note] = await notes_for(history("recent_ipo", 3.2, annual=False))
    assert note.kind is PolicyKind.RECENT_IPO
    assert note.effects.prefer_forms == ("S-1", "424B4", "8-K")
    assert note.effects.exempt_metrics == ("CO-3",)
    assert note.effects.confidence_cap == 0.7
    assert note.effects.max_trend_years == pytest.approx(3.2 / 12)
    assert "CO-3" in note.disclosure
    assert "exempt" in note.disclosure
    assert "not failed" in note.disclosure
    assert "no annual report yet" in note.disclosure
    assert "about 3 months" in note.disclosure
    assert any("multi-year growth trend" in f for f in note.forbidden)


async def test_the_months_threshold_is_exclusive_and_the_tools_label_wins() -> None:
    [at_limit] = await notes_for(history("established", 12.0))  # exactly the limit: not "recent"
    assert at_limit.kind is PolicyKind.INSUFFICIENT_HISTORY  # but a year is under the 3 required
    [recent] = await notes_for(history("established", 11.9))
    assert recent.kind is PolicyKind.RECENT_IPO
    [labelled] = await notes_for(history("recent_ipo", 40.0))  # the profile tool's label wins
    assert labelled.kind is PolicyKind.RECENT_IPO


async def test_a_company_with_less_than_the_minimum_history_gets_a_short_history_note() -> None:
    [note] = await notes_for(history("established", 24.0))
    assert note.kind is PolicyKind.INSUFFICIENT_HISTORY
    assert note.effects.max_trend_years == pytest.approx(2.0)
    assert note.effects.exempt_metrics == ("CO-3",)
    assert "about 2.0 years" in note.disclosure
    assert "3 years" in note.disclosure


async def test_the_history_threshold_is_exclusive() -> None:
    assert await notes_for(history("established", 36.0)) == ()
    [note] = await notes_for(history("established", 35.9))
    assert note.kind is PolicyKind.INSUFFICIENT_HISTORY


async def test_unknown_history_triggers_nothing_but_an_ipo_label_still_does() -> None:
    assert await notes_for(history("established", None)) == ()
    [note] = await notes_for(history("recent_ipo", None, annual=None))
    assert note.effects.max_trend_years == 0.5
    assert "very little filed history" in note.disclosure


async def test_a_custom_threshold_changes_what_counts_as_recent() -> None:
    strict = config_with(lambda r: r["edge_cases"].update(recent_ipo_months=24))
    _, analysis = await analysed("Describe Coca-Cola's business model.")
    notes = apply_edge_policies(analysis, strict, histories=[history("established", 18.0)])
    assert notes[0].kind is PolicyKind.RECENT_IPO


# ---------------------------------------------------------------------------- rapid change
async def test_a_fast_moving_request_requires_as_of_stamps_and_a_recheck() -> None:
    _, analysis = await analysed("What's happening with the banks?")
    [note] = apply_edge_policies(analysis, CFG)
    assert note.kind is PolicyKind.RAPID_CHANGE
    assert note.effects.require_as_of
    assert note.effects.as_of_date == date(2026, 10, 9)
    assert note.effects.recheck_tools == ("web_search", "news_sentiment")
    assert "2026-10-09" in note.disclosure
    assert "repeated just before it is finalised" in note.disclosure


async def test_a_slow_request_has_no_rapid_change_note() -> None:
    _, analysis = await analysed("Describe Coca-Cola's business model.")
    assert apply_edge_policies(analysis, CFG) == ()


# ---------------------------------------------------------------------------- incomplete data
async def test_each_incomplete_result_is_named_and_forbids_stating_the_missing_value() -> None:
    _, analysis = await analysed("Describe Coca-Cola's business model.")
    gaps = [
        DataGap(
            tool="financial_data_api",
            subject="Coca-Cola",
            missing=("free_cash_flow", "roic"),
            reason="HTTP 402",
        ),
        DataGap(
            tool="earnings_transcript",
            subject="Coca-Cola",
            missing=("Q2 call",),
            reason="not on the free plan",
        ),
    ]
    notes = apply_edge_policies(analysis, CFG, gaps=gaps)
    assert [n.kind for n in notes] == [PolicyKind.INCOMPLETE_DATA] * 2
    assert "missing free_cash_flow, roic (HTTP 402)" in notes[0].disclosure
    assert "unavailable, not estimated" in notes[0].disclosure
    assert len(notes[0].forbidden) == 2
    assert notes[0].effects.confidence_cap == 0.8


# ---------------------------------------------------------------------------- combination
async def test_the_lowest_confidence_cap_wins() -> None:
    _, analysis = await private_analysis()
    notes = apply_edge_policies(
        analysis,
        CFG,
        histories=[history("recent_ipo", 3.0)],
        gaps=[DataGap(tool="t", subject="s", missing=("x",), reason="r")],
    )
    assert {n.effects.confidence_cap for n in notes} == {0.5, 0.7, 0.8}
    assert combined_confidence_cap(notes) == 0.5
    assert combined_confidence_cap(()) is None
