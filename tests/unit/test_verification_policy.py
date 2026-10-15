"""The advice and prediction block (P31; CLAUDE.md section 0.7)."""

from __future__ import annotations

import pytest

from ara.models.enums import ClaimKind
from tests.unit.verify_support import CONFIG, claim
from verification.models import IssueCode
from verification.policy import check_policy, sentences


def codes(text: str, kind: ClaimKind = ClaimKind.FACT) -> list[IssueCode]:
    found = check_policy(claim("C1", text, kind=kind), CONFIG.policy, CONFIG.severity)
    return [i.code for i in found]


@pytest.mark.parametrize(
    "text",
    [
        "Investors should buy the shares now.",
        "We recommend buying Microsoft.",
        "Analysts recommend that investors hold.",
        "The consensus is a strong buy rating.",
        "Microsoft is a great buy at this price.",
        "It is time to sell Microsoft.",
        "Our price target is $450.",
        "Microsoft looks overvalued.",
        "Buy the dip.",
    ],
)
def test_recommendation_language_is_blocked(text: str) -> None:
    assert codes(text) == [IssueCode.POLICY_RECOMMENDATION]


@pytest.mark.parametrize(
    "text",
    [
        "Microsoft stock will rise next year.",
        "The share price is expected to double.",
        "The stock price is likely to fall.",
        "Microsoft will outperform the market.",
        "The price will reach $500.",
        "Returns are guaranteed to rise.",
    ],
)
def test_price_predictions_are_blocked(text: str) -> None:
    assert codes(text) == [IssueCode.POLICY_PREDICTION]


@pytest.mark.parametrize(
    "text",
    [
        "Microsoft revenue rose 10.1% in FY2023.",
        "Management expects revenue to grow next quarter.",
        "The company will report earnings on October 24.",
        "Cloud demand may increase pricing pressure.",
        "The buy-side of the market is described in the filing.",
    ],
)
def test_ordinary_financial_prose_is_not_blocked(text: str) -> None:
    assert codes(text) == []


def test_a_disclaimer_is_not_advice() -> None:
    text = "This report does not constitute an investment recommendation to buy or sell."
    assert codes(text, ClaimKind.UNCERTAINTY) == []


def test_a_sentence_that_names_the_recommendation_it_disclaims_is_not_blocked() -> None:
    text = "This report does not recommend buying or selling any security."
    assert codes(text, ClaimKind.UNCERTAINTY) == []
    # the same words without the disclaimer are advice
    assert codes("We recommend buying any security.") == [IssueCode.POLICY_RECOMMENDATION]


def test_a_scenario_interpretation_may_use_conditional_forecast_wording() -> None:
    text = "If demand persists, the stock price will rise."
    assert codes(text, ClaimKind.INTERPRETATION) == []
    assert codes(text, ClaimKind.FACT) == [IssueCode.POLICY_PREDICTION]


def test_a_scenario_is_still_not_allowed_to_recommend() -> None:
    text = "If demand persists, investors should buy."
    assert codes(text, ClaimKind.INTERPRETATION) == [IssueCode.POLICY_RECOMMENDATION]


def test_each_offending_sentence_is_reported_once() -> None:
    text = "Revenue rose. Investors should buy. The stock will rise."
    assert codes(text) == [IssueCode.POLICY_RECOMMENDATION, IssueCode.POLICY_PREDICTION]


def test_sentences_split_on_terminal_punctuation_only() -> None:
    assert sentences("Revenue was $61.9 billion. Margin was 12.5%. Done!") == [
        "Revenue was $61.9 billion.",
        "Margin was 12.5%.",
        "Done!",
    ]


def test_a_policy_finding_blocks_whatever_the_claim_cites() -> None:
    found = check_policy(
        claim("C1", "Investors should buy.", evidence_ids=("E1", "E2")),
        CONFIG.policy,
        CONFIG.severity,
    )
    assert [i.severity.value for i in found] == ["block"]
