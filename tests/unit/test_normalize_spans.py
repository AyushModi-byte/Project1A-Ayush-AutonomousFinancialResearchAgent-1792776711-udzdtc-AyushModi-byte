"""Figures found in prose: span correctness, attribution rules, and the model-proposal check (P27).

The invariant under test is the prompt's acceptance criterion - **text extraction always includes a
verifiable snippet**: for every candidate, ``document[start:end] == snippet`` and the figure's own
text occurs inside the snippet. The attribution tests are drawn from sentences in NVIDIA's real
fiscal Q2 2026 release (recorded by P10), where a first version of this code attributed a segment's
revenue to the company, paired a ``$180 million`` release with an EPS metric, and pinned every
figure in a list to the same quarter.
"""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ara.models.enums import Scale, Unit
from synthesis.normalize.config import load_normalization_config
from synthesis.normalize.metric import load_metric_registry
from synthesis.normalize.spans import (
    FigureCandidate,
    FigureProposal,
    FigureSkips,
    find_figures,
    sentence_spans,
    verify_proposal,
)

REG = load_metric_registry()
CFG = load_normalization_config()
NVIDIA = frozenset({"nvidia", "nvda"})


def figures(
    text: str,
    *,
    offset: int = 0,
    own: frozenset[str] = NVIDIA,
    header: Scale | None = None,
) -> tuple[list[FigureCandidate], dict[str, int]]:
    skips = FigureSkips({})
    found = find_figures(
        text,
        offset=offset,
        registry=REG,
        config=CFG,
        header_scale=header,
        own_names=own,
        skips=skips,
    )
    return found, skips.counts


# ====================================================================== sentences and snippets
def test_sentence_spans_index_the_text_exactly_and_cover_every_sentence() -> None:
    text = "Revenue was $5 billion. Margin was 40%.  Net income was $1 billion!  Done"
    spans = sentence_spans(text)
    assert [text[s:e] for s, e in spans] == [
        "Revenue was $5 billion.",
        "Margin was 40%.",
        "Net income was $1 billion!",
        "Done",
    ]


def test_bullets_end_a_sentence() -> None:
    text = "•Revenue of $46.7 billion, up 6% •Gaming revenue was $4.3 billion"
    assert [text[s:e] for s, e in sentence_spans(text)] == [
        "Revenue of $46.7 billion, up 6%",
        "Gaming revenue was $4.3 billion",
    ]


def test_a_decimal_point_does_not_end_a_sentence() -> None:
    assert len(sentence_spans("Revenue was $94.9 billion in the quarter")) == 1


DOC = (
    "Thanks, operator. In the fourth quarter, total revenue was $94.9 billion, up 6 percent. "
    "Operating margin was 46.2%. Net income was $1.2 million. We expect revenue of $100 billion "
    "next quarter. Diluted EPS was $2.50, and adjusted EBITDA reached $5.1 billion for the "
    "full year."
)


def test_every_candidate_is_verifiable_in_the_document() -> None:
    found, _ = figures(DOC, offset=1000)
    assert len(found) >= 5
    for candidate in found:
        assert DOC[candidate.start - 1000 : candidate.end - 1000] == candidate.snippet
        assert candidate.amount_text in candidate.snippet
        assert candidate.start >= 1000


def test_the_metric_the_unit_and_the_basis_are_read_from_the_words() -> None:
    found, _ = figures(DOC)
    by_metric = {c.metric: c for c in found if not c.forward_looking}
    assert by_metric["Revenue"].quantity.value == 94_900_000_000
    assert by_metric["OperatingMargin"].quantity.unit is Unit.RATIO
    assert str(by_metric["OperatingMargin"].quantity.value) == "0.462"
    assert by_metric["EBITDA"].gaap_basis is False
    assert by_metric["EPSDiluted"].quantity.unit is Unit.PER_SHARE
    assert str(by_metric["EPSDiluted"].quantity.value) == "2.50"
    assert by_metric["Revenue"].amount_text == "$94.9 billion"


def test_the_sentence_says_which_period_and_whether_it_looks_forward() -> None:
    found, _ = figures(DOC)
    revenue = [c for c in found if c.metric == "Revenue"]
    actual = next(c for c in revenue if not c.forward_looking)
    guided = next(c for c in revenue if c.forward_looking)
    assert actual.period_cue == "quarter"
    assert guided.amount_text == "$100 billion"
    margin = next(c for c in found if c.metric == "OperatingMargin")
    assert margin.period_cue is None  # no quarter or year in that sentence
    ebitda = next(c for c in found if c.metric == "EBITDA")
    assert ebitda.period_cue == "annual"


def test_a_sentence_naming_both_a_quarter_and_a_year_has_no_period_cue() -> None:
    found, _ = figures("Revenue was $5 billion for the quarter and $20 billion for the year.")
    assert found
    assert found[0].period_cue is None


# ================================================================ attribution (real NVIDIA text)
def test_a_segment_revenue_is_not_attributed_to_the_company() -> None:
    found, skips = figures("Data Center revenue of $41.1 billion, up 5% from Q1")
    assert found == []
    assert skips == {"scope_unclear": 1}


@pytest.mark.parametrize(
    "text",
    [
        "Gaming revenue was $4.3 billion",
        "Second-quarter Gaming revenue was $4.3 billion",
        "We recognized approximately $650 million of H20 revenue from sales to a customer",
        "Azure revenue was $20 billion",
        "Segment revenue was $20 billion",
    ],
)
def test_a_metric_qualified_by_a_part_of_the_business_is_left_in_the_text(text: str) -> None:
    found, skips = figures(text)
    assert found == [], text
    assert skips.get("scope_unclear", 0) + skips.get("unit_mismatch", 0) >= 1 or not skips


@pytest.mark.parametrize(
    "text",
    [
        "Revenue of $46.7 billion, up 6% from Q1",
        "Total revenue was $46.7 billion",
        "Second-quarter revenue was $46.7 billion",
        "Our revenue was $46.7 billion",
        "NVIDIA's revenue was $46.7 billion",
        "•Revenue of $46.7 billion",
    ],
)
def test_a_company_wide_metric_is_extracted(text: str) -> None:
    found, _ = figures(text)
    assert [c.metric for c in found] == ["Revenue"], text
    assert found[0].quantity.value == 46_700_000_000


def test_the_companys_own_name_does_not_scope_a_metric() -> None:
    assert figures("NVIDIA revenue was $46.7 billion", own=NVIDIA)[0]
    assert figures("NVIDIA revenue was $46.7 billion", own=frozenset())[0] == []


def test_a_per_share_metric_never_takes_a_scaled_amount() -> None:
    """'$180 million' was once paired with 'diluted earnings per share' two clauses away."""
    text = (
        "Excluding the $180 million release, non-GAAP diluted earnings per share was $1.04 "
        "for the quarter"
    )
    found, _ = figures(text)
    assert [(c.metric, str(c.quantity.value)) for c in found] == [("EPSDiluted", "1.04")]


def test_a_metric_takes_one_figure_and_the_rest_of_the_list_is_not_pinned_to_it() -> None:
    """Income tax expense was $4.8 billion and $2.6 billion for the second quarter, and $7.9 billion
    and $5.0 billion for the first half: only the first is this quarter's."""
    text = (
        "Income tax expense was $4.8 billion and $2.6 billion for the second quarter, "
        "and $7.9 billion and $5.0 billion for the first half"
    )
    found, _ = figures(text)
    assert [c.amount_text for c in found] == ["$4.8 billion"]
    assert found[0].metric == "IncomeTaxExpense"


def test_a_figure_that_is_about_something_else_is_not_the_metric() -> None:
    """'gross margin was an unfavorable impact of 1.1%' once became GrossMargin = 1.1%."""
    found, _ = figures("The net effect on our gross margin was an unfavorable impact of 1.1%")
    assert found == []
    found, _ = figures("growth in revenue, partially offset by a $4.5 billion charge")
    assert found == []


def test_a_comparison_value_is_not_the_current_figure() -> None:
    found, skips = figures("Up from $30 billion in revenue")
    assert found == []
    assert skips == {"comparative": 1}
    assert figures("Revenue rose from $40 billion")[0] == []
    found, _ = figures("Revenue was $46.7 billion, compared to $30.0 billion a year ago")
    assert [c.amount_text for c in found] == ["$46.7 billion"]


def test_a_hypothetical_figure_is_marked_forward_looking() -> None:
    """The rules do not pair a figure across 'would have been' at all; a model proposal that quotes
    such a sentence is accepted as a candidate but flagged, so the extractor keeps it as text."""
    text = "Non-GAAP gross margin for the quarter would have been 72.3%"
    assert figures(text)[0] == []
    proposal = FigureProposal(quote=text, metric="non-GAAP gross margin", amount="72.3%")
    result = verify_proposal(text, proposal, offset=0, registry=REG, config=CFG)
    assert not isinstance(result, str)
    assert result.forward_looking
    assert result.gaap_basis is False


def test_a_figure_in_the_figure_preceding_shape_is_paired() -> None:
    found, _ = figures("We booked $4.8 billion in revenue")
    assert [(c.metric, c.amount_text) for c in found] == [("Revenue", "$4.8 billion")]


def test_the_figure_before_two_metrics_serves_one_of_them() -> None:
    found, _ = figures("$4.8 billion in revenue and $2 billion in cost of revenue")
    assert sorted((c.metric, c.amount_text) for c in found) == [
        ("CostOfRevenue", "$2 billion"),
        ("Revenue", "$4.8 billion"),
    ]


def test_a_figure_with_no_metric_next_to_it_says_nothing() -> None:
    assert figures("We opened 3 offices and spent $5 billion on things")[0] == []


def test_an_ambiguous_metric_is_counted_not_guessed() -> None:
    found, skips = figures("EPS was $2.50")
    assert found == []
    assert skips == {"ambiguous_metric": 1}


def test_a_percent_beside_a_money_metric_is_a_unit_mismatch_not_a_value() -> None:
    found, skips = figures("Net income was 12%")
    assert found == []
    assert skips == {"unit_mismatch": 1}


def test_an_unscaled_money_figure_is_refused_unless_a_header_declares_the_scale() -> None:
    text = "Net income was $391,035"
    assert figures(text)[0] == []
    found, _ = figures(text, header=Scale.MILLIONS)
    assert found
    assert found[0].quantity.value == 391_035_000_000


def test_a_metric_and_figure_too_far_apart_are_not_paired() -> None:
    gap = "x " * 40
    found, _ = figures(f"Revenue {gap}was $5 billion")
    assert found == []


def test_a_long_sentence_is_cut_to_a_window_that_still_holds_the_figure() -> None:
    filler = "and the board met on several occasions to discuss routine matters " * 6
    text = f"{filler}Total revenue was $94.9 billion {filler}"
    found, _ = figures(text)
    assert len(found) == 1
    candidate = found[0]
    assert len(candidate.snippet) <= CFG.text.figure_window_chars
    assert text[candidate.start : candidate.end] == candidate.snippet
    assert "$94.9 billion" in candidate.snippet


# ============================================================== model proposals are verified
GOOD = FigureProposal(
    quote="total revenue was $94.9 billion, up 6 percent",
    metric="Total revenue",
    amount="$94.9 billion",
)


def _verify(proposal: FigureProposal, doc: str = DOC, offset: int = 500) -> FigureCandidate | str:
    return verify_proposal(doc, proposal, offset=offset, registry=REG, config=CFG)


def test_a_proposal_the_source_bears_out_becomes_a_candidate_built_from_the_source() -> None:
    candidate = _verify(GOOD)
    assert not isinstance(candidate, str)
    assert candidate.method == "llm"
    assert candidate.metric == "Revenue"
    assert candidate.quantity.value == 94_900_000_000
    assert DOC[candidate.start - 500 : candidate.end - 500] == candidate.snippet
    assert candidate.snippet == GOOD.quote


def test_a_quote_that_is_not_in_the_source_is_rejected_however_plausible() -> None:
    fabricated = GOOD.model_copy(update={"quote": "total revenue was $95 billion, up 6 percent"})
    assert _verify(fabricated) == "unverified_quote"


def test_an_amount_that_is_not_in_the_quote_is_rejected() -> None:
    wrong = GOOD.model_copy(update={"amount": "$99.9 billion"})
    assert _verify(wrong) == "unverified_quote"


def test_an_amount_that_is_not_a_figure_is_rejected() -> None:
    assert _verify(GOOD.model_copy(update={"amount": "a lot"})) == "unit_mismatch"


def test_a_metric_the_registry_does_not_know_is_rejected() -> None:
    assert _verify(GOOD.model_copy(update={"metric": "Widgets"})) == "unmapped_metric"


def test_an_ambiguous_metric_name_is_rejected() -> None:
    assert _verify(GOOD.model_copy(update={"metric": "EPS"})) == "ambiguous_metric"


def test_a_unit_that_does_not_fit_the_metric_is_rejected() -> None:
    wrong = GOOD.model_copy(update={"metric": "Operating margin"})
    assert _verify(wrong) == "unit_mismatch"


def test_a_proposal_with_an_unstated_scale_is_rejected() -> None:
    doc = "Revenue was $391,035 for the quarter."
    proposal = FigureProposal(quote="Revenue was $391,035", metric="Revenue", amount="$391,035")
    assert _verify(proposal, doc) == "scale_unresolved"


def test_a_long_quote_is_windowed_around_the_figure() -> None:
    filler = "routine words " * 80
    doc = f"{filler}total revenue was $94.9 billion {filler}"
    quote = doc  # the model quotes far too much
    proposal = FigureProposal(quote=quote[:1000], metric="Revenue", amount="$94.9 billion")
    # The figure is beyond the first 1000 characters of the quote, so it is not in the quote.
    assert _verify(proposal, doc) == "unverified_quote"
    short = doc[len(filler) - 20 : len(filler) + 700]
    result = _verify(FigureProposal(quote=short, metric="Revenue", amount="$94.9 billion"), doc)
    assert not isinstance(result, str)
    assert len(result.snippet) <= CFG.text.snippet_max_chars
    assert "$94.9 billion" in result.snippet


def test_a_proposal_marks_forward_looking_text() -> None:
    doc = "We expect total revenue of $100 billion next quarter."
    proposal = FigureProposal(
        quote="We expect total revenue of $100 billion", metric="Revenue", amount="$100 billion"
    )
    result = _verify(proposal, doc)
    assert not isinstance(result, str)
    assert result.forward_looking


# ===================================================================================== property
words = st.sampled_from(
    ["revenue", "net income", "operating margin", "the", "was", "and", "of", "quarter", "Gaming"]
)
amounts = st.sampled_from(["$5 billion", "46.2%", "$2.50", "150 bps", "$1.2 million", "7"])


@given(st.lists(st.one_of(words, amounts), min_size=3, max_size=30), st.integers(0, 5000))
def test_property_every_candidate_span_reproduces_its_snippet(
    pieces: list[str], offset: int
) -> None:
    text = " ".join(pieces) + "."
    found, _ = figures(text, offset=offset)
    for candidate in found:
        assert text[candidate.start - offset : candidate.end - offset] == candidate.snippet
        assert candidate.amount_text in candidate.snippet
