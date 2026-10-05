"""Language filter, syndication de-duplication, lead paragraph and quote location (P11)."""

from __future__ import annotations

import pytest

from tools.sentiment_text import (
    Candidate,
    dedupe,
    detect_language,
    find_quote,
    lead_paragraph,
    title_key,
)

ENGLISH = (
    "Microsoft said on Tuesday that cloud revenue grew faster than analysts had expected, and "
    "that the company will raise its spending on data centers over the next year."
)
FRENCH = (
    "Le groupe a annoncé mardi que les ventes dans le cloud ont progressé plus vite que prévu et "
    "que la société va augmenter ses dépenses pour les centres de données."
)
GERMAN = (
    "Der Konzern hat am Dienstag mitgeteilt, dass der Umsatz mit der Cloud schneller gewachsen "
    "ist als erwartet und dass die Ausgaben für die Rechenzentren steigen werden."
)
SPANISH = (
    "La empresa anunció el martes que los ingresos de la nube crecieron más rápido de lo "
    "esperado y que va a aumentar el gasto en los centros de datos para el próximo año."
)


# ==================================================================================== language
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (ENGLISH, "english"),
        (FRENCH, "non_english"),
        (GERMAN, "non_english"),
        (SPANISH, "non_english"),
        ("微软公司周二表示云业务收入增长", "non_english"),
        ("Приложение выручка облачного бизнеса выросла быстрее ожиданий аналитиков", "non_english"),
        # Too short to tell: kept, not guessed at.
        ("Apple beats earnings estimates", "unknown"),
        ("Tesla recalls cars", "unknown"),
        ("", "unknown"),
        ("12345 67890 $$$", "unknown"),
    ],
)
def test_language_is_dropped_only_when_confidently_not_english(text: str, expected: str) -> None:
    assert detect_language(text) == expected


def test_a_short_foreign_headline_is_unknown_not_dropped() -> None:
    """Honest limit: a 5-word French headline has no stop-word evidence either way."""
    assert detect_language("Apple dépasse les attentes") == "unknown"


def test_english_financial_prose_with_numbers_is_english() -> None:
    text = (
        "Revenue rose 12% to $61.9 billion in the quarter, while operating income was up 15% "
        "from a year ago, the company said in a statement that was released after the close."
    )
    assert detect_language(text) == "english"


# =================================================================================== duplicates
def cand(
    index: int, title: str, *, snippet: str = "", tier: int = 4, publisher: str = "a.com"
) -> Candidate:
    return Candidate(index, title, snippet, tier, publisher)


def test_title_key_drops_a_trailing_publisher_and_punctuation() -> None:
    assert title_key("Tesla Recalls 100,000 Cars - Reuters") == (
        "tesla",
        "recalls",
        "100",
        "000",
        "cars",
    )
    assert title_key("Tesla recalls 100,000 cars | CNBC") == title_key(
        "TESLA RECALLS 100,000 CARS!"
    )
    assert title_key(
        "A - B - Long publisher name here for sure that is too long to be one"
    ) != title_key("A")


def test_the_same_wire_headline_on_three_sites_is_one_article_with_two_copies() -> None:
    kept, copies = dedupe(
        [
            cand(
                0,
                "Tesla recalls 100,000 vehicles over seat belt defect - Reuters",
                publisher="reuters.com",
                tier=4,
            ),
            cand(
                1,
                "Tesla recalls 100,000 vehicles over seat belt defect",
                publisher="blog.example",
                tier=5,
            ),
            cand(
                2,
                "TESLA RECALLS 100,000 VEHICLES OVER SEAT BELT DEFECT | MSN",
                publisher="msn.com",
                tier=4,
            ),
            cand(
                3, "Microsoft cloud revenue beats expectations on AI demand", publisher="cnbc.com"
            ),
        ]
    )
    assert kept == [0, 3]  # tier 4 beats tier 5; of the two tier-4 copies the earlier wins
    assert copies == {0: 2, 3: 0}


def test_the_best_tier_copy_survives_whatever_its_position() -> None:
    kept, copies = dedupe(
        [
            cand(0, "Nvidia shares jump after earnings beat forecasts", tier=5),
            cand(1, "Nvidia shares jump after earnings beat forecasts", tier=2),
        ]
    )
    assert kept == [1]
    assert copies == {1: 1}


def test_a_reworded_headline_is_matched_by_token_overlap_and_a_much_longer_one_is_not() -> None:
    kept, copies = dedupe(
        [
            cand(0, "Apple raises quarterly dividend and expands the buyback program"),
            # one word dropped: Jaccard 8/9 = 0.89 >= 0.8
            cand(1, "Apple raises quarterly dividend and expands buyback program"),
            # four extra words: Jaccard 8/12 = 0.67 < 0.8 - treated as a different story
            cand(2, "Apple raises quarterly dividend and expands buyback program by $10 billion"),
        ]
    )
    assert kept == [0, 2]
    assert copies == {0: 1, 2: 0}


def test_different_stories_on_the_same_company_are_kept() -> None:
    kept, copies = dedupe(
        [
            cand(0, "Apple raises quarterly dividend and expands buyback program"),
            cand(1, "Apple faces antitrust probe over app store payment rules in Europe"),
            cand(2, "Apple supplier warns of weak iPhone demand in China this quarter"),
        ]
    )
    assert kept == [0, 1, 2]
    assert set(copies.values()) == {0}


def test_short_titles_are_never_matched_on_title_alone() -> None:
    """Three-word headlines like 'Tesla stock falls' collide across unrelated days."""
    kept, _ = dedupe([cand(0, "Tesla stock falls"), cand(1, "Tesla stock falls")])
    assert kept == [0, 1]


def test_syndicated_bodies_with_different_headlines_are_matched_on_the_snippet() -> None:
    body = (
        "Shares of the electric vehicle maker fell in premarket trading on Monday after the firm "
        "said it would recall more than one hundred thousand vehicles in the United States because "
        "of a defect in the seat belt warning system that could raise the risk of injury"
    )
    kept, copies = dedupe(
        [
            cand(0, "Tesla stock drops on huge recall", snippet=body),
            cand(1, "Why EV maker shares are sliding today", snippet=body + " in a crash"),
        ]
    )
    assert kept == [0]
    assert copies == {0: 1}


def test_short_snippets_are_not_compared() -> None:
    kept, _ = dedupe(
        [
            cand(0, "Alpha story about earnings here today", snippet="Shares rose."),
            cand(1, "Beta story about layoffs somewhere else", snippet="Shares rose."),
        ]
    )
    assert kept == [0, 1]


def test_an_empty_list_dedupes_to_nothing() -> None:
    assert dedupe([]) == ([], {})


# ======================================================================================= lead
def test_the_lead_is_the_first_real_paragraph_with_its_offsets() -> None:
    text = (
        "By Jane Reporter\n\nPublished October 1, 2026, 8:45am ET\n\n"
        "Tesla said on Thursday it is recalling more than 100,000 vehicles in the United States "
        "because the seat belt warning system may fail.\n\nA second paragraph follows here with "
        "enough words in it to qualify as a paragraph of its own, really.\n"
    )
    lead = lead_paragraph(text)
    assert lead is not None
    body, (start, end) = lead
    assert body.startswith("Tesla said on Thursday")
    assert text[start:end] == body


def test_a_boilerplate_or_short_line_is_skipped_even_when_long_enough() -> None:
    text = (
        "Advertisement - this line has more than twelve words in it, but it is not article text\n"
        "Photo: a car sits in a lot with a lot of other cars on a sunny day somewhere in Ohio\n"
        "Short line.\n"
        "Regulators said the company must file a corrective plan within thirty days or face fines."
    )
    lead = lead_paragraph(text)
    assert lead is not None
    assert lead[0].startswith("Regulators said")


def test_a_long_paragraph_is_cut_at_a_sentence_end_within_500_characters() -> None:
    sentence = (
        "The company reported results that were broadly in line with what analysts expected. "
    )
    text = sentence * 12
    lead = lead_paragraph(text)
    assert lead is not None
    body, (start, end) = lead
    assert len(body) <= 500
    assert body.endswith("expected.")
    assert text[start:end] == body


def test_a_long_paragraph_with_no_sentence_end_is_cut_at_500() -> None:
    text = "word " * 300
    lead = lead_paragraph(text)
    assert lead is not None
    assert len(lead[0]) == 500


def test_text_with_no_qualifying_paragraph_has_no_lead() -> None:
    assert lead_paragraph("Short.\n\nAlso short.") is None
    assert lead_paragraph("") is None


# ====================================================================================== quotes
def test_a_quote_is_found_verbatim_and_across_whitespace_differences() -> None:
    text = "Revenue rose 12%\nto $61.9 billion  in the quarter."
    assert find_quote(text, "Revenue rose 12% to $61.9 billion in the quarter.") == (0, len(text))


@pytest.mark.parametrize(
    "quote",
    ["revenue rose 12%", "Revenue rose 13%", "Revenue grew 12%", "", "   "],
)
def test_a_quote_that_differs_in_any_word_or_case_is_not_found(quote: str) -> None:
    assert find_quote("Revenue rose 12% to $61.9 billion.", quote) is None


def test_a_line_that_repeats_the_headline_is_not_the_lead() -> None:
    title = "Microsoft Stock Is Up 48% From Its Low as Azure Growth Heads Toward 45% | Example"
    text = (
        "Microsoft Stock Is Up 48% From Its Low as Azure Growth Heads Toward 45%\n"
        "Shares of the software maker have rallied sharply since April as investors warmed to "
        "its cloud growth and its plans to spend heavily on data centers.\n"
    )
    without = lead_paragraph(text)
    given = lead_paragraph(text, title=title)
    assert without is not None
    assert without[0].startswith("Microsoft Stock Is Up")  # the H1 would have been the lead
    assert given is not None
    assert given[0].startswith("Shares of the software maker")
    assert text[slice(*given[1])] == given[0]
