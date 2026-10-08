"""Deterministic query reading: type, complexity, ambiguity, timeframe, metrics, sections (P21)."""

from __future__ import annotations

import pytest

from agent.query_heuristics import (
    Counts,
    classify_type,
    extract_metrics,
    parse_timeframe,
    reconcile_type,
    rule_ambiguity,
    rule_complexity,
    select_sections,
)
from ara.models.enums import QueryType, ReportSection
from tests.unit.query_support import config

CFG = config()
ONE = Counts(companies=1, company_names=("tesla",))
TWO = Counts(companies=2)
NONE = Counts()


# ---------------------------------------------------------------------------- classify_type
@pytest.mark.parametrize(
    ("query", "counts", "expected", "defaulted"),
    [
        ("Compare Apple and Microsoft", TWO, QueryType.COMPARISON, False),
        # "compare" names no comparison with a single company, and no other cue is present
        ("Compare actual results to consensus", ONE, QueryType.COMPANY_PROFILE, True),
        ("Apple vs Microsoft", TWO, QueryType.COMPARISON, False),
        ("Tesla earnings", ONE, QueryType.EARNINGS, False),
        ("Risk factors for Tesla", ONE, QueryType.RISK, False),
        ("Profile of Tesla", ONE, QueryType.COMPANY_PROFILE, False),
        (
            "Explain the apparent contradiction at Tesla",
            ONE,
            QueryType.CONTRADICTION_INVESTIGATION,
            False,
        ),
        (
            "Based on what you've already researched, themes?",
            NONE,
            QueryType.MEMORY_SYNTHESIS,
            False,
        ),
        ("A complete investment research report on Tesla", ONE, QueryType.FULL_REPORT, False),
        ("Tesla", ONE, QueryType.COMPANY_PROFILE, True),
        ("Tesla and Apple", TWO, QueryType.COMPARISON, True),
        ("anything", NONE, QueryType.AMBIGUOUS_MARKET, True),
    ],
)
def test_classification_follows_cues_then_entity_counts(
    query: str, counts: Counts, expected: QueryType, defaulted: bool
) -> None:
    reading = classify_type(query, counts, CFG)
    assert reading.query_type is expected
    assert reading.defaulted is defaulted
    assert (reading.cue is None) is defaulted


def test_cue_precedence_puts_memory_synthesis_above_risk() -> None:
    reading = classify_type("From memory, what risks recur across the companies?", NONE, CFG)
    assert reading.query_type is QueryType.MEMORY_SYNTHESIS


def test_a_company_cue_without_a_company_falls_back_to_ambiguous_market() -> None:
    reading = classify_type("Tell me about the banks", Counts(sectors_or_indices=1), CFG)
    assert reading.query_type is QueryType.AMBIGUOUS_MARKET


def test_cue_matching_is_on_word_boundaries() -> None:
    """'versus' contains no 'vs' match, and 'risky' is not the cue 'risk'."""
    assert classify_type("Evs of the world", TWO, CFG).query_type is QueryType.COMPARISON  # default
    assert classify_type("Describe a risky bet on Tesla", ONE, CFG).defaulted


# ---------------------------------------------------------------------------- reconcile_type
def test_a_comparison_of_one_entity_is_replaced_by_the_rule_type() -> None:
    qtype, why = reconcile_type(QueryType.COMPARISON, "Tesla earnings", ONE, CFG)
    assert qtype is QueryType.EARNINGS
    assert why
    assert "comparison" in why


def test_a_company_type_with_no_company_becomes_ambiguous_market() -> None:
    qtype, why = reconcile_type(QueryType.RISK, "risks?", NONE, CFG)
    assert qtype is QueryType.AMBIGUOUS_MARKET
    assert why


def test_other_model_choices_are_left_alone() -> None:
    assert reconcile_type(QueryType.FULL_REPORT, "Tesla", ONE, CFG) == (QueryType.FULL_REPORT, None)
    assert reconcile_type(QueryType.COMPARISON, "a vs b", TWO, CFG) == (QueryType.COMPARISON, None)


# ---------------------------------------------------------------------------- complexity
def test_complexity_is_the_type_base_plus_a_bonus_for_many_companies() -> None:
    assert rule_complexity(QueryType.COMPARISON, TWO, CFG) == 3
    assert rule_complexity(QueryType.COMPARISON, Counts(companies=3), CFG) == 3
    assert rule_complexity(QueryType.COMPARISON, Counts(companies=5), CFG) == 5
    assert rule_complexity(QueryType.FULL_REPORT, Counts(companies=9), CFG) == 5  # capped


# ---------------------------------------------------------------------------- timeframe
def test_a_quarter_label_is_kept_unplaced() -> None:
    tf = parse_timeframe("Apple Q3 2024 earnings")
    assert tf.quarters == ((2024, 3),)
    assert tf.needs_fiscal_calendar
    assert tf.has_window
    assert tf.describe() == "Q3 2024"


def test_a_two_digit_year_is_expanded() -> None:
    assert parse_timeframe("Q1 FY25").quarters == ((2025, 1),)


def test_fiscal_calendar_and_bare_years_are_told_apart() -> None:
    tf = parse_timeframe("FY2023 vs CY2022 vs calendar 2021 vs 2020")
    assert tf.fiscal_years == (2023,)
    assert tf.calendar_years == (2022, 2021)
    assert tf.bare_years == (2020,)
    assert tf.notes  # a bare year is noted as ambiguous


@pytest.mark.parametrize(
    "query",
    [
        "the last quarter",
        "most recent quarter",
        "past 5 years",
        "last 30 days",
        "ytd",
        "year to date",
        "recently",
        "latest year",
    ],
)
def test_relative_windows_are_recognised(query: str) -> None:
    tf = parse_timeframe(query)
    assert tf.relative
    assert tf.has_window
    assert not tf.needs_fiscal_calendar


def test_a_money_amount_or_percentage_is_not_a_year() -> None:
    assert not parse_timeframe("revenue of $2023 million, up 2024%").has_window


def test_no_time_reference_is_no_window() -> None:
    tf = parse_timeframe("Describe the business")
    assert not tf.has_window
    assert tf.describe() is None


# ---------------------------------------------------------------------------- ambiguity
def amb(
    query: str, qtype: QueryType, counts: Counts, *, window: bool = True, defaulted: bool = False
) -> tuple[float, tuple[str, ...]]:
    return rule_ambiguity(query, qtype, counts, has_window=window, defaulted=defaulted, config=CFG)


def test_a_clear_single_company_request_scores_zero() -> None:
    assert amb("Tesla earnings", QueryType.EARNINGS, ONE) == (0.0, ())


def test_no_company_or_segment_is_the_largest_single_cause() -> None:
    score, missing = amb("x", QueryType.AMBIGUOUS_MARKET, NONE)
    assert score == 0.45
    assert missing == ("entity_set",)


def test_a_sector_standing_in_for_the_subject_adds_geography() -> None:
    score, missing = amb("banks", QueryType.AMBIGUOUS_MARKET, Counts(sectors_or_indices=1))
    assert score == 0.65
    assert missing == ("entity_set", "geography")


def test_memory_synthesis_is_exempt_from_the_entity_causes() -> None:
    assert amb("themes", QueryType.MEMORY_SYNTHESIS, Counts(sectors_or_indices=1)) == (0.0, ())


def test_an_open_ended_verb_counts_only_when_no_analysis_was_named() -> None:
    assert amb("Analyze Tesla", QueryType.EARNINGS, ONE, defaulted=False)[0] == 0.0
    assert amb("Analyze Tesla", QueryType.COMPANY_PROFILE, ONE, defaulted=True) == (
        0.25,
        ("metric_focus",),
    )


def test_a_lone_multi_meaning_name_with_no_analysis_is_ambiguous() -> None:
    counts = Counts(companies=1, company_names=("amazon",))
    assert amb("Amazon", QueryType.COMPANY_PROFILE, counts, defaulted=True) == (
        0.3,
        ("entity_interpretation",),
    )


def test_a_second_company_settles_the_meaning_of_a_bare_name() -> None:
    counts = Counts(companies=2, company_names=("apple", "microsoft"))
    assert amb("Apple and Microsoft", QueryType.COMPARISON, counts, defaulted=True)[0] == 0.0


def test_a_missing_window_matters_only_for_types_that_need_one() -> None:
    assert amb("x", QueryType.EARNINGS, ONE, window=False) == (0.1, ("time_window",))
    assert amb("x", QueryType.RISK, ONE, window=False) == (0.0, ())


def test_unresolved_companies_add_up_to_two_units() -> None:
    one = Counts(companies=1, unresolved=1)
    three = Counts(companies=3, unresolved=3)
    assert amb("x", QueryType.RISK, one) == (0.2, ("entity_identifier",))
    assert amb("x", QueryType.RISK, three)[0] == 0.4


def test_the_score_is_capped_at_one() -> None:
    score, _ = amb(
        "analyze what's happening",
        QueryType.AMBIGUOUS_MARKET,
        Counts(sectors_or_indices=1),
        window=False,
    )
    assert score == 1.0


# ---------------------------------------------------------------------------- metrics, sections
def test_metrics_follow_catalogue_order() -> None:
    assert extract_metrics("margins, revenue growth and market share", CFG) == (
        "revenue_growth",
        "profit_margins",
        "market_share",
    )
    assert extract_metrics("hello", CFG) == ()


def test_sections_are_the_type_defaults_plus_cue_sections_in_report_order() -> None:
    sections = select_sections(QueryType.COMPANY_PROFILE, "profile with competitive risks", CFG)
    assert ReportSection.RISK_ASSESSMENT in sections
    assert ReportSection.COMPETITIVE_POSITION in sections
    assert list(sections) == [s for s in ReportSection if s in set(sections)]
    base = select_sections(QueryType.COMPANY_PROFILE, "profile", CFG)
    assert ReportSection.RISK_ASSESSMENT not in base


def test_every_query_type_has_default_sections_with_the_required_closing_sections() -> None:
    for query_type in QueryType:
        sections = select_sections(query_type, "", CFG)
        assert {ReportSection.SOURCES, ReportSection.DATA_LIMITATIONS} <= set(sections)


def test_a_sum_of_causes_above_one_is_capped_so_the_profile_stays_valid() -> None:
    counts = Counts(sectors_or_indices=1, companies=0, unresolved=2)
    score, _ = amb("analyze what's happening", QueryType.AMBIGUOUS_MARKET, counts, window=False)
    assert score == 1.0  # 0.45 + 0.20 + 0.25 + 0.10 + 0.40 before the cap
