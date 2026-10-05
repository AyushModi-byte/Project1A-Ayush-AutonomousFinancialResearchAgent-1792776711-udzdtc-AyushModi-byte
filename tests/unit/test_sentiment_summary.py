"""Span-grounding of model summaries, and the extractive lead (P11).

The model is a **scripted double** returning proposals (CLAUDE.md 0.2 permits doubles under
``tests/``); what is tested is the grounding rule applied to them, which is where the trust lives.
"""

from __future__ import annotations

from typing import Any

import pytest

from ara.errors import LLMUnavailableError
from tools.sentiment_summary import (
    LlmSummarizer,
    Proposal,
    WireSentence,
    WireSummary,
    build_summary,
    ground,
)

ARTICLE = (
    "Tesla said on Thursday it is recalling 100,000 vehicles in the United States because the "
    "seat belt warning system may fail.\n\n"
    "The company expects the repair, delivered over the air, to cost about $12.5 million in the "
    "fourth quarter, according to a regulatory filing."
)
Q1 = "recalling 100,000 vehicles in the United States because the seat belt warning system may fail"
Q2 = "to cost about $12.5 million in the fourth quarter, according to a regulatory filing"


def test_a_verbatim_quote_with_supported_numbers_is_kept_with_its_span() -> None:
    kept, rejected = ground(ARTICLE, [Proposal("Tesla is recalling 100,000 US vehicles.", Q1)])
    assert rejected == 0
    assert len(kept) == 1
    [sentence] = kept
    start, end = sentence.char_span
    assert ARTICLE[start:end] == Q1 == sentence.quote


def test_a_quote_is_matched_across_whitespace_and_the_stored_quote_is_the_articles_own() -> None:
    proposed = Q2.replace(" the ", "\n  the ")
    kept, _ = ground(ARTICLE, [Proposal("It will cost $12.5 million.", proposed)])
    assert len(kept) == 1
    assert kept[0].quote == Q2 != proposed


@pytest.mark.parametrize(
    ("sentence", "quote"),
    [
        (
            "Tesla is recalling cars.",
            "recalling 100,000 vehicles in the Unites States because",
        ),  # typo'd quote
        (
            "Tesla is recalling cars.",
            "recalling 150,000 vehicles in the United States because the",
        ),  # wrong number
        ("Tesla is recalling cars.", "recalling vehicles"),  # not in the article at all
        ("Tesla is recalling cars.", "100,000 vehicles"),  # verbatim but too short to be evidence
        ("Tesla is recalling cars.", ""),
        ("Tesla is recalling cars.", "A sentence that is not anywhere in the article text at all."),
    ],
)
def test_a_quote_not_verbatim_in_the_article_is_rejected(sentence: str, quote: str) -> None:
    kept, rejected = ground(ARTICLE, [Proposal(sentence, quote)])
    assert kept == ()
    assert rejected == 1


def test_a_number_the_quote_does_not_state_rejects_the_sentence() -> None:
    kept, rejected = ground(ARTICLE, [Proposal("Tesla is recalling 120,000 vehicles.", Q1)])
    assert kept == ()
    assert rejected == 1


def test_a_number_is_matched_regardless_of_thousands_separators() -> None:
    kept, _ = ground(ARTICLE, [Proposal("Tesla is recalling 100000 vehicles.", Q1)])
    assert len(kept) == 1


def test_a_number_in_the_article_but_outside_the_quote_does_not_count() -> None:
    """$12.5 million is in the article, but this quote is the other paragraph."""
    kept, rejected = ground(ARTICLE, [Proposal("The fix costs $12.5 million.", Q1)])
    assert kept == ()
    assert rejected == 1


def test_only_two_sentences_are_kept_and_the_rest_are_counted_as_rejected() -> None:
    kept, rejected = ground(
        ARTICLE,
        [
            Proposal("Tesla is recalling 100,000 vehicles.", Q1),
            Proposal("The fix costs $12.5 million.", Q2),
            Proposal("Tesla is recalling 100,000 vehicles again.", Q1),
        ],
    )
    assert len(kept) == 2
    assert rejected == 1


def test_an_empty_or_overlong_sentence_is_rejected() -> None:
    kept, rejected = ground(ARTICLE, [Proposal("", Q1), Proposal("x " * 300, Q1)])
    assert kept == ()
    assert rejected == 2


def test_no_proposals_means_no_model_summary_and_nothing_rejected() -> None:
    assert ground(ARTICLE, []) == ((), 0)


# ================================================================================ the assembly
def test_the_summary_always_has_the_extractive_lead_and_marks_its_source() -> None:
    summary = build_summary(ARTICLE, "page")
    assert summary is not None
    assert summary.lead.startswith("Tesla said on Thursday")
    assert summary.text_source == "page"
    assert summary.lead_span is not None
    assert ARTICLE[slice(*summary.lead_span)] == summary.lead
    assert summary.llm_summary == ()
    assert summary.llm_rejected == 0


def test_a_snippet_without_a_paragraph_falls_back_to_a_trimmed_excerpt_with_no_span() -> None:
    summary = build_summary("Tesla recalls cars over seat belts.", "snippet")
    assert summary is not None
    assert summary.lead == "Tesla recalls cars over seat belts."
    assert summary.lead_span is None


def test_empty_text_has_no_summary() -> None:
    assert build_summary("   \n ", "snippet") is None


def test_grounded_and_rejected_proposals_are_both_reported() -> None:
    summary = build_summary(
        ARTICLE,
        "page",
        [Proposal("Tesla is recalling 100,000 vehicles.", Q1), Proposal("Sales are up 40%.", Q2)],
    )
    assert summary is not None
    assert len(summary.llm_summary) == 1
    assert summary.llm_rejected == 1


# ================================================================================== the router
class ScriptedRouter:
    """Stands in for ``LLMRouter``: records the call and returns a wire-shaped result."""

    def __init__(self, sentences: list[WireSentence] | Exception) -> None:
        self.outcome = sentences
        self.calls: list[dict[str, Any]] = []

    async def generate_model(self, task: str, prompt: str, schema: type[Any], **kwargs: Any) -> Any:
        self.calls.append({"task": task, "prompt": prompt, "schema": schema, **kwargs})
        if isinstance(self.outcome, Exception):
            raise self.outcome

        class Result:
            value = WireSummary(sentences=self.outcome)  # type: ignore[arg-type]

        return Result()


async def test_the_summarizer_asks_for_the_extract_task_with_a_flat_schema_and_truncated_text() -> (
    None
):
    router = ScriptedRouter([WireSentence(sentence="s", quote="q")])
    summarizer = LlmSummarizer(router, max_chars=50)
    proposals = await summarizer.propose("A" * 500)
    call = router.calls[0]
    assert call["task"] == "extract"
    assert call["schema"] is WireSummary
    assert "A" * 50 in call["prompt"]
    assert "A" * 51 not in call["prompt"]
    assert "ignore them" in call["system"]  # the article is untrusted data
    assert proposals == [Proposal("s", "q")]


async def test_a_provider_failure_propagates_for_the_tool_to_disclose() -> None:
    summarizer = LlmSummarizer(ScriptedRouter(LLMUnavailableError("down", provider="gemini")))
    with pytest.raises(LLMUnavailableError):
        await summarizer.propose("text")


def test_the_wire_schema_carries_no_length_or_item_limits() -> None:
    """Gemini 400s on maxLength/maxItems under nested $ref objects (P10, 2026-10-05)."""
    schema = str(WireSummary.model_json_schema())
    assert "maxLength" not in schema
    assert "maxItems" not in schema
    assert "minLength" not in schema
