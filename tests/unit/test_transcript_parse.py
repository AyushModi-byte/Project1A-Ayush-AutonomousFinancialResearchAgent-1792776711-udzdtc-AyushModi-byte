"""Transcript parser: speakers, prepared remarks vs Q&A, Q&A pairs, spans (P10 req. 2).

The three golden inputs under ``tests/fixtures/earnings_transcript/`` are **synthetic** - invented
text about a fictional company - written in the layouts observed on real pages on 2026-10-05
(inline ``Name: text`` labels with a roster and glossary; labels on their own line with navigation
around them; a plain ``Operator: ...`` string such as an API returns). The real pages themselves are
not stored (copyright); the parser was additionally run against both, in memory, and its findings
are in ``docs/tools/earnings_transcript.md``.
"""

from __future__ import annotations

import itertools
from pathlib import Path

import pytest

from ara.errors import DataQualityError
from tools.transcript_parse import MAX_CHUNK_WORDS, ParsedTranscript, parse_transcript, words_in

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "earnings_transcript"


def load(name: str) -> ParsedTranscript:
    return parse_transcript((FIXTURES / f"{name}.txt").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def inline() -> ParsedTranscript:
    return load("inline_layout")


@pytest.fixture(scope="module")
def standalone() -> ParsedTranscript:
    return load("standalone_layout")


@pytest.fixture(scope="module")
def plain() -> ParsedTranscript:
    return load("plain_content")


def qa(parsed: ParsedTranscript) -> list[tuple[str | None, str | None, tuple[str, ...]]]:
    return [
        (c.question_speaker, c.question_affiliation, c.speakers)
        for c in parsed.chunks
        if c.kind == "qa_pair"
    ]


# =========================================================================== inline layout
def test_inline_roles_follow_who_spoke_where(inline: ParsedTranscript) -> None:
    roles = [(t.speaker, t.role, t.section) for t in inline.turns]
    assert roles[0] == ("Dana Whitfield", "ir", "prepared_remarks")
    assert roles[1:3] == [
        ("Marcus Ellery", "management", "prepared_remarks"),
        ("Priya Raman", "management", "prepared_remarks"),
    ]
    assert roles[3] == ("Operator", "operator", "operator")
    analysts = {t.speaker for t in inline.turns if t.role == "analyst"}
    assert analysts == {"Elena Voss", "Tomas Brandt", "Ravi Menon"}
    assert all(t.section == "qa" for t in inline.turns if t.role == "analyst")


def test_inline_analyst_firms_come_from_the_operators_introduction(
    inline: ParsedTranscript,
) -> None:
    firms = {t.speaker: t.affiliation for t in inline.turns if t.role == "analyst"}
    assert firms == {
        "Elena Voss": "Harbor Securities",
        "Tomas Brandt": "Delta Capital",
        "Ravi Menon": "Orchard Research",
    }


def test_inline_prepared_remarks_are_one_chunk_per_speaker_turn(inline: ParsedTranscript) -> None:
    prepared = [c for c in inline.chunks if c.kind == "prepared_remarks"]
    assert [c.speakers for c in prepared] == [
        ("Dana Whitfield",),
        ("Marcus Ellery",),
        ("Priya Raman",),
    ]
    assert [c.chunk_id for c in prepared] == ["pr-001", "pr-002", "pr-003"]


def test_inline_each_analyst_question_with_its_answer_is_one_chunk(
    inline: ParsedTranscript,
) -> None:
    """The acceptance criterion: Q&A pairs chunked correctly."""
    assert qa(inline) == [
        ("Elena Voss", "Harbor Securities", ("Elena Voss", "Marcus Ellery", "Priya Raman")),
        ("Elena Voss", "Harbor Securities", ("Elena Voss", "Priya Raman")),  # her follow-up
        ("Tomas Brandt", "Delta Capital", ("Tomas Brandt", "Marcus Ellery")),
        ("Ravi Menon", "Orchard Research", ("Ravi Menon", "Priya Raman")),
    ]
    first = next(c for c in inline.chunks if c.kind == "qa_pair")
    assert "backlog is a record" in first.text
    assert "two thirds of the midpoint" in first.text
    assert first.chunk_id == "qa-001"


def test_inline_the_ir_moderator_and_operator_belong_to_no_pair(inline: ParsedTranscript) -> None:
    for chunk in inline.chunks:
        if chunk.kind == "qa_pair":
            assert "Operator" not in chunk.speakers
            assert "Dana Whitfield" not in chunk.speakers
            assert "next question please" not in chunk.text


def test_inline_a_glossary_entry_and_a_roster_line_are_not_turns(inline: ParsedTranscript) -> None:
    speakers = {t.speaker for t in inline.turns}
    assert "Backlog" not in speakers
    assert "Book-to-bill" not in speakers
    assert "Chief Executive Officer - Marcus Ellery" not in speakers


def test_inline_trailing_read_next_links_are_not_part_of_the_last_turn(
    inline: ParsedTranscript,
) -> None:
    last = inline.turns[-1]
    assert last.role == "operator"
    assert "Read Next" not in inline.text
    assert "7 Stocks to Watch" not in inline.text


# =========================================================================== standalone layout
def test_standalone_labels_on_their_own_line_collect_the_paragraphs_beneath(
    standalone: ParsedTranscript,
) -> None:
    first = standalone.turns[0]
    assert (first.speaker, first.role) == ("DANA WHITFIELD", "ir")
    assert first.text.startswith("Good afternoon, and thank you for joining us today.")
    marcus = standalone.turns[1]
    assert marcus.speaker == "MARCUS ELLERY"
    assert marcus.text.count("\n") == 3  # four paragraphs
    assert "Penang expansion" in marcus.text


def test_standalone_site_navigation_before_the_call_is_dropped(
    standalone: ParsedTranscript,
) -> None:
    for noise in ("Skip to main content", "Board of Directors", "Policies and Guidelines"):
        assert noise not in standalone.text
    assert standalone.text.startswith("DANA WHITFIELD:")


def test_standalone_site_navigation_after_the_call_is_not_the_last_turns_text(
    standalone: ParsedTranscript,
) -> None:
    assert standalone.turns[-1].speaker == "OPERATOR"
    for noise in ("Sitemap", "Terms of use", "Trademarks", "Diversity and inclusion"):
        assert noise not in standalone.text


def test_standalone_a_colon_inside_an_answer_is_not_a_speaker_label(
    standalone: ParsedTranscript,
) -> None:
    """``Priya, two related questions:`` begins a paragraph of Tomas Brandt's question."""
    tomas = next(t for t in standalone.turns if t.speaker == "TOMAS BRANDT")
    assert "Priya, two related questions:" in tomas.text
    assert "Priya" not in {t.speaker for t in standalone.turns}


def test_standalone_the_firm_given_once_is_carried_to_every_turn_of_that_analyst(
    standalone: ParsedTranscript,
) -> None:
    elena = [t for t in standalone.turns if t.speaker == "ELENA VOSS"]
    assert len(elena) == 2
    assert {t.affiliation for t in elena} == {"Harbor Securities"}


def test_standalone_an_analysts_thank_you_is_not_a_question(standalone: ParsedTranscript) -> None:
    assert [q[0] for q in qa(standalone)] == ["ELENA VOSS", "TOMAS BRANDT", "RAVI MENON"]
    for chunk in standalone.chunks:
        assert chunk.words > 5


def test_standalone_a_trailing_stage_direction_is_not_spoken_text(
    standalone: ParsedTranscript,
) -> None:
    """``(Operator Direction.)`` after Dana's turn is page furniture, not something she said."""
    dana = next(t for t in standalone.turns if t.index == 3)
    assert dana.text == (
        "Thanks, Priya. We will now move over to Q&A. Operator, can you please give the "
        "instructions?"
    )
    assert "(Operator Direction.)" not in standalone.text


def test_a_stage_direction_between_two_spoken_paragraphs_stays_in_the_turn() -> None:
    parsed = parse_transcript(
        "Operator: Good day.\nAlice Brown: Revenue was strong this quarter, up nine percent.\n"
        "(Pause.)\nAnd margins expanded for the third consecutive quarter running.\n"
        "Bob Green: Thanks.\nAlice Brown: Done.\nOperator: Bye."
    )
    alice = next(t for t in parsed.turns if t.speaker == "Alice Brown")
    assert "(Pause.)" in alice.text
    assert "margins expanded" in alice.text


# =========================================================================== plain content
def test_plain_content_with_no_furniture_parses_the_same_way(plain: ParsedTranscript) -> None:
    assert plain.turns[0].role == "operator"
    assert plain.turns[0].section == "operator"
    assert plain.qa_start == 3
    assert qa(plain) == [
        ("Elena Voss", "Harbor Securities", ("Elena Voss", "Marcus Ellery")),
        ("Tomas Brandt", "Delta Capital", ("Tomas Brandt", "Priya Raman")),
    ]


def test_plain_the_opening_operator_turn_that_mentions_questions_does_not_start_the_qa(
    plain: ParsedTranscript,
) -> None:
    """The welcome says "a question-and-answer session" will follow; it is not the Q&A."""
    assert plain.turns[0].section == "operator"
    assert plain.qa_start == 3
    assert [t.section for t in plain.turns[1:3]] == ["prepared_remarks"] * 2


# =========================================================================== spans
@pytest.mark.parametrize("name", ["inline_layout", "standalone_layout", "plain_content"])
def test_every_span_indexes_the_text_it_claims_to(name: str) -> None:
    parsed = load(name)
    for turn in parsed.turns:
        start, end = turn.char_span
        assert parsed.text[start:end].startswith(turn.speaker)
        assert turn.text in parsed.text[start:end]
    for chunk in parsed.chunks:
        start, end = chunk.char_span
        assert parsed.text[start:end] == chunk.text
        assert chunk.words == words_in(chunk.text)
    spans = [c.char_span for c in parsed.chunks]
    assert all(a[1] <= b[0] or a[0] >= b[1] for a, b in itertools.pairwise(spans))


@pytest.mark.parametrize("name", ["inline_layout", "standalone_layout", "plain_content"])
def test_chunk_ids_are_unique_and_deterministic(name: str) -> None:
    ids = [c.chunk_id for c in load(name).chunks]
    assert len(ids) == len(set(ids))
    assert ids == [c.chunk_id for c in load(name).chunks]


# =========================================================================== degenerate inputs
def test_text_with_no_speaker_labels_is_not_a_transcript_and_nothing_is_invented() -> None:
    with pytest.raises(DataQualityError, match="not recognisably a transcript"):
        parse_transcript("Revenue grew 9%.\nGross margin was 51.8%.\nThis is a press release.")


def test_a_lone_label_like_line_is_not_confirmed() -> None:
    """One ``Note: ...`` line - no operator, no repetition - must not become a transcript."""
    with pytest.raises(DataQualityError):
        parse_transcript("Note: this page is a summary.\nRevenue grew 9% this quarter.")


@pytest.mark.parametrize("text", ["", "   \n\n  ", "\n"])
def test_empty_text_is_not_a_transcript(text: str) -> None:
    with pytest.raises(DataQualityError):
        parse_transcript(text)


def test_prepared_remarks_with_no_qa_section_are_reported_as_such() -> None:
    parsed = parse_transcript(
        "Alice Brown: Welcome to the call.\nBob Green: Thank you. Revenue was strong.\n"
        "Alice Brown: Thank you all for joining us."
    )
    assert parsed.qa_start is None
    assert any("no Q&A section" in n for n in parsed.notes)
    assert {c.kind for c in parsed.chunks} == {"prepared_remarks"}


def test_a_qa_with_no_identifiable_analyst_is_reported_not_guessed() -> None:
    parsed = parse_transcript(
        "Operator: Welcome. We will take questions after the remarks.\n"
        "Alice Brown: Thank you for joining. Revenue was strong this quarter.\n"
        "Operator: We will now take your questions.\n"
        "Alice Brown: Happy to take any questions now.\n"
        "Operator: That concludes the call.\n"
    )
    assert parsed.qa_start == 2
    assert any("no analyst could be identified" in n for n in parsed.notes)
    assert [c for c in parsed.chunks if c.kind == "qa_pair"] == []


def test_lower_case_words_before_a_colon_are_not_a_name() -> None:
    parsed = parse_transcript(
        "Operator: Good day.\nAlice Brown: Welcome everyone.\n"
        "see below: this text has a colon but is not a speaker.\n"
        "Alice Brown: Thank you.\nOperator: Goodbye."
    )
    assert "see below" not in {t.speaker for t in parsed.turns}
    assert (
        "see below: this text" in next(t for t in parsed.turns if t.speaker == "Alice Brown").text
    )


def test_a_very_long_prepared_turn_is_split_at_paragraph_boundaries() -> None:
    paragraph = " ".join(["word"] * 300)
    body = "\n".join([paragraph] * 6)  # 1,800 words in six paragraphs
    parsed = parse_transcript(
        f"Operator: Good day.\nAlice Brown: {body}\nBob Green: Thanks.\nAlice Brown: Done.\n"
        "Operator: Bye."
    )
    long_turn = [
        c for c in parsed.chunks if c.kind == "prepared_remarks" and "Alice Brown" in c.speakers
    ]
    big = [c for c in long_turn if c.words > 50]
    assert len(big) >= 3
    assert all(c.words <= MAX_CHUNK_WORDS + 300 for c in big)
    assert [c.continuation for c in big] == list(range(len(big)))
    assert all(parsed.text[c.char_span[0] : c.char_span[1]] == c.text for c in big)
    assert len({c.chunk_id for c in parsed.chunks}) == len(parsed.chunks)


def test_a_speaker_named_only_in_the_operators_introduction_is_confirmed() -> None:
    parsed = parse_transcript(
        "Operator: Welcome. Our first question comes from the line of Zara Quinn with Lake Bank.\n"
        "Alice Brown: Thanks for joining; revenue was strong.\n"
        "Operator: We will now begin the question-and-answer session.\n"
        "Zara Quinn: Can you discuss margins?\n"
        "Alice Brown: Margins were stable.\n"
        "Operator: That concludes the call."
    )
    assert "Zara Quinn" in {t.speaker for t in parsed.turns}


def test_menu_lines_after_the_last_speaker_end_the_turn_even_if_a_prose_like_footer_follows() -> (
    None
):
    """Navigation, then 'All rights reserved ...': the footer sentence is not Alice's."""
    parsed = parse_transcript(
        "Operator: Good day.\nAlice Brown: Welcome everyone to the call.\n"
        "Bob Green: Thanks for joining; results were strong this quarter.\n"
        "Alice Brown: Thank you all for joining us today.\n"
        "Investors\nSitemap\nAll rights reserved by the company.\n"
    )
    last = parsed.turns[-1]
    assert last.text == "Thank you all for joining us today."
    assert "All rights reserved" not in parsed.text
