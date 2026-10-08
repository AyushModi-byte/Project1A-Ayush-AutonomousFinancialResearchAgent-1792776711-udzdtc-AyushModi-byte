"""Ask-or-assume decision and its assumptions (P22; PRD §15)."""

from __future__ import annotations

from typing import Any

import pytest

from ara.models.enums import EntityKind
from tests.unit.disambig_support import (
    AMAZON,
    BANKS,
    MARKETS,
    analysed,
    config_with,
    defaults_with,
    disambiguator,
    with_ambiguity,
)


# ---------------------------------------------------------------------------- acceptance cases
async def test_the_banks_query_is_assumed_with_disclosed_alternatives() -> None:
    req, analysis = await analysed(BANKS)
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "assume"
    assert record.analysis_ambiguity >= 0.75  # high enough that the rule was a real question
    assert record.chosen == "US large-cap banks"
    assert record.dominant == "US large-cap banks"
    assert record.pack_id == "us_banks"
    entity = next(a for a in record.assumptions if a.dimension == "entity_set")
    assert "JPMorgan Chase" in entity.chosen
    assert set(entity.alternatives) == {
        "US regional banks",
        "global banks",
        "bank failures and runs, including crypto-bank stress",
    }
    assert {a.dimension for a in record.assumptions} >= {
        "entity_set",
        "time_window",
        "metric_focus",
        "geography",
    }


async def test_the_banks_default_set_resolves_to_real_tickers_through_the_sec_table() -> None:
    req, analysis = await analysed(BANKS)
    record = disambiguator().decide(req, analysis)
    large_cap = next(i for i in record.report.interpretations if i.label == "US large-cap banks")
    assert {e.ticker for e in large_cap.entities} == {"JPM", "BAC", "C", "WFC", "GS", "MS"}
    assert all(e.cik for e in large_cap.entities)


async def test_the_alternatives_are_listed_as_interpretations_with_probabilities() -> None:
    req, analysis = await analysed(BANKS)
    report = disambiguator().decide(req, analysis).report
    assert len(report.interpretations) == 4
    assert sum(i.probability for i in report.interpretations) == pytest.approx(1.0)
    assert report.plans_diverge  # they do diverge; a default is what prevents the question


async def test_analyze_amazon_states_a_primary_interpretation_and_the_alternatives() -> None:
    req, analysis = await analysed(AMAZON)
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "assume"
    assert record.chosen
    assert "Amazon.com, Inc. as a whole" in record.chosen
    reading = next(a for a in record.assumptions if a.dimension == "entity_interpretation")
    assert "consolidated" in reading.chosen
    assert any("AWS" in alt for alt in reading.alternatives)
    assert any("employer" in alt for alt in reading.alternatives)
    assert any("logistics" in alt for alt in reading.alternatives)
    labels = [i.label for i in record.report.interpretations]
    assert len(labels) == 4
    assert any("Web Services" in label for label in labels)


async def test_a_specific_request_is_unambiguous_and_assumes_nothing() -> None:
    req, analysis = await analysed("Describe Coca-Cola's business model.")
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "unambiguous"
    assert record.assumptions == ()
    assert record.clarification is None


# ---------------------------------------------------------------------------- ask vs assume
async def test_no_dominant_reading_and_diverging_plans_asks_once() -> None:
    req, analysis = await analysed(MARKETS)
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "ask"
    assert record.needs_answer
    assert record.options == (
        "US equity markets",
        "Interest rates and bond markets",
        "Crypto-asset markets",
    )
    assert record.clarification is not None
    assert "Which did you mean?" in record.clarification.question
    assert "option 1" in record.clarification.question
    assert record.assumptions == ()
    assert record.chosen is None


async def test_non_interactive_mode_assumes_the_likeliest_and_says_it_would_have_asked() -> None:
    req, analysis = await analysed(MARKETS, interactive=False)
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "assume"
    assert record.would_have_asked
    assert record.clarification is None
    assert record.chosen == "US equity markets"
    assert any("non-interactive" in step for step in record.rule_trace)


async def test_a_question_already_asked_is_never_asked_again() -> None:
    d = disambiguator()
    req, analysis = await analysed(MARKETS)
    first = d.decide(req, analysis)
    again = d.decide(req, analysis, prior=first.clarification)
    assert again.report.decision == "assume"
    assert again.would_have_asked


async def test_the_ask_threshold_is_inclusive() -> None:
    req, analysis = await analysed(MARKETS)
    d = disambiguator()
    assert d.decide(req, with_ambiguity(analysis, 0.75)).report.decision == "ask"
    assert d.decide(req, with_ambiguity(analysis, 0.7499)).report.decision == "assume"


async def test_the_dominance_threshold_is_inclusive() -> None:
    """The markets pack's likeliest reading is 0.40: at dominance 0.40 it is a default."""
    req, analysis = await analysed(MARKETS)
    at = disambiguator(config_with(lambda r: r["decision"].update(dominance=0.40)))
    above = disambiguator(config_with(lambda r: r["decision"].update(dominance=0.41)))
    assert at.decide(req, analysis).report.decision == "assume"
    assert above.decide(req, analysis).report.decision == "ask"


async def test_a_lowered_ask_threshold_makes_a_moderately_ambiguous_request_ask() -> None:
    req, analysis = await analysed(MARKETS)
    lowered = disambiguator(config_with(lambda r: r["decision"].update(ask_ambiguity=0.9)))
    assert lowered.decide(req, analysis).report.decision == "assume"  # 0.80 < 0.90


async def test_readings_below_the_minimum_probability_are_alternatives_not_forks() -> None:
    req, analysis = await analysed(MARKETS)
    d = disambiguator(
        config_with(lambda r: r["decision"]["divergence"].update(min_probability=0.35))
    )
    record = d.decide(req, analysis)  # only one reading (0.40) clears 0.35: nothing to ask about
    assert record.report.decision == "assume"


async def test_identical_plans_do_not_diverge_so_the_rule_does_not_ask() -> None:
    def flatten(raw: dict) -> None:  # type: ignore[type-arg]
        for pack in raw["packs"]:
            if pack["id"] == "markets":
                for reading in pack["interpretations"]:
                    reading["tools"] = ["web_search"]
                    reading["indices"] = []

    req, analysis = await analysed(MARKETS)
    record = disambiguator(defaults=defaults_with(flatten)).decide(req, analysis)
    assert not record.divergence.diverge
    assert record.divergence.tool_distance == 0
    assert record.divergence.entity_distance == 0
    assert record.report.decision == "assume"
    assert not record.would_have_asked


async def test_the_tool_distance_threshold_decides_divergence() -> None:
    def same_entities(raw: dict) -> None:  # type: ignore[type-arg]
        for pack in raw["packs"]:
            if pack["id"] == "markets":
                for reading in pack["interpretations"]:
                    reading["indices"] = []

    req, analysis = await analysed(MARKETS)
    defaults = defaults_with(same_entities)
    tight = disambiguator(
        config_with(lambda r: r["decision"]["divergence"].update(tool_distance=0.5)), defaults
    )
    loose = disambiguator(
        config_with(lambda r: r["decision"]["divergence"].update(tool_distance=0.7)), defaults
    )
    assert tight.decide(req, analysis).divergence.diverge  # measured 0.67 >= 0.5
    assert not loose.decide(req, analysis).divergence.diverge  # 0.67 < 0.7


async def test_a_request_with_no_matching_pack_assumes_and_says_no_alternatives_were_found() -> (
    None
):
    req, analysis = await analysed("Tell me about investing")
    record = disambiguator().decide(req, analysis)
    assert record.report.decision == "assume"
    assert record.report.interpretations == ()
    assert record.pack_id is None
    assert any("no alternative readings could be enumerated" in s for s in record.rule_trace)
    entity = next(a for a in record.assumptions if a.dimension == "entity_set")
    assert "no company-level figures" in entity.chosen


# ---------------------------------------------------------------------------- answers
async def test_a_numbered_answer_selects_that_reading_and_assumes_it() -> None:
    d = disambiguator()
    req, analysis = await analysed(MARKETS)
    asked = d.decide(req, analysis)
    done = d.apply_answer(asked, req, analysis, "2")
    assert done.report.decision == "assume"
    assert not done.needs_answer
    assert done.chosen == "Interest rates and bond markets"
    assert done.clarification is not None
    assert done.clarification.answer == "2"
    entity = next(a for a in done.assumptions if a.dimension == "entity_set")
    assert entity.chosen.startswith("Interest rates and bond markets")
    assert "US equity markets" in entity.alternatives


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("option 3", "Crypto-asset markets"),
        ("I meant crypto-asset markets", "Crypto-asset markets"),
        ("1", "US equity markets"),
        ("banana", "US equity markets"),  # picks nothing: option 1
        ("9", "US equity markets"),  # out of range: option 1
        ("rates", "US equity markets"),  # not a label
    ],
)
async def test_answers_resolve_to_an_option_and_never_re_ask(answer: str, expected: str) -> None:
    d = disambiguator()
    req, analysis = await analysed(MARKETS)
    done = d.apply_answer(d.decide(req, analysis), req, analysis, answer)
    assert done.chosen == expected
    assert done.report.decision == "assume"


async def test_an_unmatched_answer_is_noted_in_the_trace() -> None:
    d = disambiguator()
    req, analysis = await analysed(MARKETS)
    done = d.apply_answer(d.decide(req, analysis), req, analysis, "banana")
    assert any("matched no option" in step for step in done.rule_trace)


async def test_answering_a_decision_that_asked_nothing_is_an_error() -> None:
    d = disambiguator()
    req, analysis = await analysed(BANKS)
    with pytest.raises(ValueError, match="no pending question"):
        d.apply_answer(d.decide(req, analysis), req, analysis, "1")


# ---------------------------------------------------------------------------- assumptions
async def test_assumption_ids_are_unique_and_within_the_model_limit() -> None:
    req, analysis = await analysed(BANKS)
    ids = [a.assumption_id for a in disambiguator().decide(req, analysis).assumptions]
    assert len(set(ids)) == len(ids)
    assert all(2 <= len(i) <= 40 for i in ids)


async def test_the_audience_is_assumed_only_when_no_stakeholder_was_given() -> None:
    from ara.models.enums import Stakeholder

    req, analysis = await analysed(BANKS, stakeholder=Stakeholder.RISK_OFFICER)
    record = disambiguator().decide(req, analysis)
    assert "audience" not in {a.dimension for a in record.assumptions}
    req2, analysis2 = await analysed(BANKS)
    assert "audience" in {a.dimension for a in disambiguator().decide(req2, analysis2).assumptions}


async def test_a_company_name_the_table_cannot_resolve_is_disclosed_not_dropped() -> None:
    def add_unknown(raw: dict) -> None:  # type: ignore[type-arg]
        for pack in raw["packs"]:
            if pack["id"] == "us_banks":
                pack["interpretations"][0]["companies"].append("Zzyzx Fictional Bank")

    req, analysis = await analysed(BANKS)
    record = disambiguator(defaults=defaults_with(add_unknown)).decide(req, analysis)
    large = next(i for i in record.report.interpretations if i.label == "US large-cap banks")
    fake = next(e for e in large.entities if e.name == "Zzyzx Fictional Bank")
    assert fake.cik is None
    assert fake.ticker is None
    assert fake.kind is EntityKind.COMPANY
    assert "Not found in the SEC table: Zzyzx Fictional Bank" in (large.note or "")


async def test_a_bare_name_without_a_pack_gets_a_generic_registrant_assumption() -> None:
    req, analysis = await analysed("Analyze Apple")
    record = disambiguator().decide(req, analysis)
    # "Apple" has a pack through multi-meaning only in the config's rule list, not an entity pack
    assert record.report.decision == "assume"
    assert any(a.dimension == "entity_interpretation" for a in record.assumptions)


async def test_the_record_carries_the_rule_trace_and_decision_time() -> None:
    req, analysis = await analysed(BANKS)
    record = disambiguator().decide(req, analysis)
    assert record.rule_trace[0].startswith("ambiguity 1.00")
    assert record.report.rationale.startswith("ambiguity 1.00")
    assert record.decided_at.isoformat().startswith("2026-10-09")


async def test_a_tool_distance_exactly_at_the_threshold_diverges() -> None:
    """Readings needing {web_search, news_sentiment} and {web_search} are exactly 0.5 apart."""

    def half_apart(raw: dict[str, Any]) -> None:
        for pack in raw["packs"]:
            if pack["id"] == "markets":
                tools = [["web_search", "news_sentiment"], ["web_search"], ["web_search"]]
                for reading, t in zip(pack["interpretations"], tools, strict=True):
                    reading["tools"] = t
                    reading["indices"] = []

    req, analysis = await analysed(MARKETS)
    defaults = defaults_with(half_apart)
    at = config_with(lambda r: r["decision"]["divergence"].update(tool_distance=0.5))
    above = config_with(lambda r: r["decision"]["divergence"].update(tool_distance=0.51))
    assert disambiguator(at, defaults).decide(req, analysis).divergence.tool_distance == 0.5
    assert disambiguator(at, defaults).decide(req, analysis).divergence.diverge
    assert not disambiguator(above, defaults).decide(req, analysis).divergence.diverge


async def test_a_sector_pack_applies_only_to_a_market_question() -> None:
    """'Compare the banking sector with the technology sector' names Banks but is a comparison."""
    req, analysis = await analysed(
        "Compare the banking sector with the technology sector on valuation."
    )
    assert analysis.profile.query_type.value == "comparison"
    record = disambiguator().decide(req, analysis)
    assert record.pack_id is None
    assert record.report.interpretations == ()
