"""Figures, fact retention and verified summarisation for the context manager (P18)."""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal

import pytest

from ara.errors import ContextError, LLMUnavailableError
from ara.figures import extract_figures, extract_numbers, split_sentences
from memory.context_models import FactRef
from memory.context_summary import (
    ExtractiveSummarizer,
    LlmSummarizer,
    SummarySource,
    fact_line,
    facts_from,
    missing_facts,
    summarize_verified,
    with_inline_ids,
)
from memory.context_tokens import CalibratedCounter, HeuristicCounter

D = Decimal
COUNTER = HeuristicCounter(3.5)
EXTRACTIVE = ExtractiveSummarizer(COUNTER)


# ============================================================================ figures
@pytest.mark.parametrize(
    ("text", "figures"),
    [
        ("Revenue was $281.7 billion.", ["$281.7 billion"]),
        ("Margin of 12.5% and 1,234 units.", ["12.5%", "1,234"]),
        ("EPS $11.80 on 3 segments in FY2025.", ["$11.80"]),
        ("Q3 2024 saw 4 deals.", []),  # years, quarters and bare counts are numbers, not figures
        ("Cost of E12 was fine.", []),  # an evidence id is not a figure
    ],
)
def test_only_evident_measurements_are_figures(text: str, figures: list[str]) -> None:
    assert [f.text for f in extract_figures(text)] == figures


def test_a_figure_keeps_its_value_in_base_units_and_its_precision() -> None:
    (token,) = extract_figures("$1.2 billion")
    assert token.base_value == D(1_200_000_000)
    assert token.halfwidth == D(50_000_000)
    assert [t.base_value for t in extract_numbers("2024 and 7")] == [D(2024), D(7)]


def test_a_marker_after_the_full_stop_stays_in_its_sentence() -> None:
    sentences = split_sentences("Revenue was $5 billion. [E1]\nMargin was 4.5% [E2]. Next line.")
    assert sentences == ["Revenue was $5 billion. [E1]", "Margin was 4.5% [E2].", "Next line."]


# ============================================================================ facts_from
def test_facts_take_the_ids_in_their_sentence() -> None:
    facts = facts_from("Revenue was $5 billion [E1]. Margin was 4.5% [E2].", "S1")
    assert [(f.figure, f.ref_ids) for f in facts] == [("$5 billion", ("E1",)), ("4.5%", ("E2",))]
    assert facts[0].value == D(5_000_000_000)
    assert facts[1].is_percent


def test_a_sentence_without_ids_inherits_the_items_ids() -> None:
    (fact,) = facts_from("Revenue was $5 billion.", "S1", ("E1", "C2"))
    assert fact.ref_ids == ("E1", "C2")


def test_an_unsourced_figure_is_refused() -> None:
    with pytest.raises(ContextError, match="no evidence or calculation id"):
        facts_from("Revenue was $5 billion.", "S1")


def test_prose_with_no_figures_needs_no_ids() -> None:
    assert facts_from("The company expanded in Europe.", "S1") == ()


def test_inline_ids_go_before_the_closing_punctuation() -> None:
    out = with_inline_ids("Revenue was $5 billion. Nothing else.", ("E1",))
    assert out == "Revenue was $5 billion [E1]. Nothing else."
    complying = "Revenue was $5 billion [E1]."
    assert with_inline_ids(complying, ("E9",)) is complying
    assert with_inline_ids("Revenue was $5 billion.", ()) == "Revenue was $5 billion."


# ============================================================================ missing_facts
FACT = FactRef(
    figure="$1.2 billion",
    value=D(1_200_000_000),
    ref_ids=("E1", "C2"),
    origin="S1",
    sentence="Revenue was $1.2 billion [E1][C2].",
)


@pytest.mark.parametrize(
    ("summary", "kept"),
    [
        ("Revenue was $1.2 billion [E1][C2].", True),
        ("Sales: 1,200 million dollars... revenue 1,200 million [C2] [E1].", True),  # same value
        ("Revenue was $1.3 billion [E1][C2].", False),  # rounded or changed
        ("Revenue was $1.2 billion [E1].", False),  # an id lost
        ("Revenue was $1.2 billion. Sources: [E1][C2].", False),  # id in another sentence
        ("Revenue was 1.2% [E1][C2].", False),  # percent is not a dollar amount
        ("Revenue rose.", False),
    ],
)
def test_a_fact_is_kept_only_with_its_value_and_all_its_ids_together(
    summary: str, kept: bool
) -> None:
    assert (missing_facts(summary, [FACT]) == []) is kept


# ============================================================================ extractive
def sources(*texts: str) -> list[SummarySource]:
    return [
        SummarySource(f"S{i}", t, facts_from(t, f"S{i}", ("E1",))) for i, t in enumerate(texts, 1)
    ]


async def test_the_extractive_summary_keeps_every_fact_and_drops_the_chatter() -> None:
    srcs = sources("Revenue was $5 billion [E1]. We met many people. Margin was 4.5% [E2].")
    text = await EXTRACTIVE.summarize(srcs, target_tokens=500, missing=())
    assert missing_facts(text, srcs[0].facts) == []
    assert "We met many people" not in text


async def test_when_it_is_still_too_long_it_falls_back_to_one_line_per_fact() -> None:
    srcs = sources(("Filler words " * 40) + "Revenue was $5 billion [E1]. " * 1)
    text = await EXTRACTIVE.summarize(srcs, target_tokens=20, missing=())
    assert text.startswith("- S1:")
    assert "Filler" not in text.split("$5")[0][:5]
    assert missing_facts(text, srcs[0].facts) == []


def test_a_fact_line_names_its_origin_and_never_repeats_an_id_it_already_shows() -> None:
    line = fact_line(FACT)
    assert line == "- S1: Revenue was $1.2 billion [E1][C2]."
    lacking = FACT.model_copy(update={"sentence": "Revenue was $1.2 billion."})
    assert fact_line(lacking).endswith("$1.2 billion. [E1][C2]")


# ============================================================================ summarize_verified
class Scripted:
    """A summariser that replies from a script and records what it was told was missing."""

    def __init__(self, *replies: str | Exception) -> None:
        self.replies = list(replies)
        self.missing_seen: list[Sequence[FactRef]] = []

    async def summarize(
        self, sources: Sequence[SummarySource], *, target_tokens: int, missing: Sequence[FactRef]
    ) -> str:
        self.missing_seen.append(missing)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


GOOD_SOURCES = sources("Revenue was $5 billion [E1]. Margin was 4.5% [E1].")


async def run(model: Scripted | None, attempts: int = 2) -> tuple[str, str]:
    text, method, _ = await summarize_verified(
        GOOD_SOURCES, summarizer=model, fallback=EXTRACTIVE, target_tokens=400, attempts=attempts
    )
    return text, method


async def test_a_model_summary_that_keeps_the_facts_is_used() -> None:
    model = Scripted("Revenue $5 billion [E1]; margin 4.5% [E1].")
    text, method = await run(model)
    assert method == "llm"
    assert text.startswith("Revenue $5 billion")


async def test_a_rounded_figure_is_caught_and_the_model_is_told_what_it_lost() -> None:
    model = Scripted(
        "Revenue about $4.9 billion [E1]; margin 4.5% [E1].",
        "Revenue $5 billion [E1]; margin 4.5% [E1].",
    )
    _, method = await run(model)
    assert method == "llm"
    assert len(model.missing_seen) == 2
    assert model.missing_seen[0] == ()
    assert "$5 billion" in model.missing_seen[1][0].figure


async def test_a_model_that_keeps_losing_facts_is_replaced_by_the_extractive_summary() -> None:
    model = Scripted("Revenue grew.", "Revenue grew a lot.")
    text, method = await run(model)
    assert method == "extractive"
    assert missing_facts(text, GOOD_SOURCES[0].facts) == []


async def test_a_model_error_falls_back_without_failing() -> None:
    text, method = await run(Scripted(LLMUnavailableError("down", provider="groq")))
    assert method == "extractive"
    assert "$5 billion" in text


async def test_no_model_means_extractive() -> None:
    assert (await run(None))[1] == "extractive"


async def test_an_empty_model_reply_is_not_accepted() -> None:
    assert (await run(Scripted("  ", " ")))[1] == "extractive"


async def test_the_llm_adapter_uses_the_extract_route_and_names_what_was_lost() -> None:
    calls: list[tuple[str, str]] = []

    class Router:
        async def generate_model(self, task: str, prompt: str, schema: type, **_: object) -> object:
            calls.append((task, prompt))

            class R:
                value = schema(summary="ok")

            return R()

    out = await LlmSummarizer(Router()).summarize(
        GOOD_SOURCES, target_tokens=300, missing=GOOD_SOURCES[0].facts[:1]
    )
    assert out == "ok"
    assert calls[0][0] == "extract"
    assert "Your previous summary lost these" in calls[0][1]
    assert "[S1]" in calls[0][1]


# ============================================================================ tokens
def test_the_heuristic_counts_characters_and_says_so() -> None:
    c = HeuristicCounter(4)
    assert c.count("") == 0
    assert c.count("abcd") == 1
    assert c.count("abcde") == 2
    assert c.name == "heuristic(4 chars/token)"


def test_a_calibrated_counter_learns_but_never_below_its_floor() -> None:
    c = CalibratedCounter(4.0, floor=0.5)
    assert c.name.startswith("heuristic")
    c.observe(1000, 200)  # 5 chars/token: cheaper than assumed
    assert c.count("x" * 50) == 10
    assert "calibrated" in c.name
    c.observe(1000, 10_000)  # an absurd sample cannot push it under the floor
    assert c.count("x" * 20) == 10  # 20 / (4 * 0.5)
    c.observe(0, 5)
    c.observe(5, 0)  # ignored
    assert c.count("x" * 20) == 10


# ===================================================================== closing mutation gaps
def test_a_decimal_without_a_symbol_is_a_figure_but_a_number_glued_to_a_word_is_not() -> None:
    assert [f.text for f in extract_figures("The ratio was 1.5 today")] == ["1.5"]
    assert extract_figures("Part A1,234 and model v2.5") == []


def test_a_percentage_is_not_a_plain_number_of_the_same_value() -> None:
    plain = FactRef(
        figure="5", value=D(5), ref_ids=("E1",), origin="S1", sentence="Count was 5 [E1]."
    )
    assert missing_facts("Margin was 5% [E1].", [plain]) != []
    pct = plain.model_copy(update={"is_percent": True})
    assert missing_facts("Margin was 5% [E1].", [pct]) == []


def test_a_number_at_the_start_of_the_text_keeps_its_own_text() -> None:
    from ara.figures import extract_figures, extract_numbers

    (token,) = extract_numbers("42 officers were listed")
    assert token.text == "42"
    assert not token.is_figure
    assert [t.text for t in extract_figures("1,200 shares and $5 million")] == [
        "1,200",
        "$5 million",
    ]
