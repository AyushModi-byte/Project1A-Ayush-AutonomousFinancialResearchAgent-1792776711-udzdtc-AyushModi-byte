"""Tests for Item, risk-factor and segment-note location (:mod:`tools.sec_sections`).

Each test builds the smallest document that shows one real-world variance, named for the filing that
exhibited it. The golden tests against the full recorded filings live in
``tests/component/test_sec_tool.py``; these are the ones that explain *why* a rule exists.
"""

from __future__ import annotations

from tests.unit.sec_builders import (
    build,
    filler,
    italic,
    lead_in,
    p,
    row,
    strong,
    ten_k_toc,
)
from tools.sec_html import ParsedDocument
from tools.sec_sections import (
    SectionSpan,
    find_segment_note,
    locate_sections,
    split_risk_factors,
)


def by_key(doc: ParsedDocument, form: str = "10-K") -> dict[str, SectionSpan]:
    """Locate sections and index them by semantic key."""
    return {span.key: span for span in locate_sections(doc, form)}


def minimal_10k() -> ParsedDocument:
    """A 10-K with a table of contents, then the real headings, each with body text."""
    return build(
        ten_k_toc(),
        strong("Item 1. Business"),
        filler(3),
        strong("Item 1A. Risk Factors"),
        filler(5),
        strong("Item 7. Management's Discussion and Analysis"),
        filler(4),
        strong("Item 8. Financial Statements and Supplementary Data"),
        filler(6),
    )


# --------------------------------------------------------------------------- locating Items
def test_the_real_heading_beats_the_table_of_contents_entry() -> None:
    """The TOC entry governs one row; the heading governs the section. Longest span wins."""
    doc = minimal_10k()
    sections = by_key(doc)
    assert set(sections) == {"business", "risk_factors", "mdna", "financial_statements"}
    risk = sections["risk_factors"]
    assert doc.blocks[risk.first_block].text.startswith("Item 1A. Risk Factors")
    assert risk.length > 800, "the span must cover the body, not a single TOC row"


def test_a_section_starts_at_its_heading_and_ends_where_the_next_begins() -> None:
    doc = minimal_10k()
    sections = by_key(doc)
    assert sections["business"].end_block == sections["risk_factors"].first_block
    assert sections["risk_factors"].end_block == sections["mdna"].first_block


def test_spans_index_the_document_text() -> None:
    doc = minimal_10k()
    for span in locate_sections(doc, "10-K"):
        text = doc.text[span.start : span.end]
        assert text.startswith(doc.blocks[span.first_block].text)
        assert text.endswith(doc.blocks[span.end_block - 1].text)


def test_the_last_section_runs_to_the_end_of_the_document() -> None:
    doc = minimal_10k()
    assert by_key(doc)["financial_statements"].end == len(doc.text)


def test_a_bare_running_page_header_is_not_a_heading() -> None:
    """MSFT prints "Item 1A" at the top of every page of the section."""
    doc = build(
        strong("Item 1A. Risk Factors"),
        filler(2),
        p("Item 1A"),
        filler(2),
        p("Item 1A"),
        filler(2),
        strong("Item 7. Management's Discussion and Analysis"),
        filler(2),
    )
    sections = by_key(doc)
    assert doc.blocks[sections["risk_factors"].first_block].text.startswith("Item 1A. Risk")
    assert sections["risk_factors"].end_block == sections["mdna"].first_block


def test_a_bare_heading_takes_its_title_from_the_next_block() -> None:
    """Some filings put the number and the title in separate cells or divs."""
    doc = build(
        strong("Item 1A."),
        strong("Risk Factors"),
        filler(3),
        strong("Item 7. Management's Discussion"),
        filler(2),
    )
    assert "risk_factors" in by_key(doc)


def test_a_bare_heading_does_not_borrow_a_following_item_heading_as_its_title() -> None:
    """MSFT's "Item 1A" directly precedes "ITEM 1A. RISK FACTORS"; merging doubles the heading."""
    doc = build(
        p("Item 1A"),
        strong("ITEM 1A. RISK FACTORS"),
        filler(3),
        strong("Item 7. Management's Discussion"),
        filler(2),
    )
    risk = by_key(doc)["risk_factors"]
    assert doc.blocks[risk.first_block].text == "ITEM 1A. RISK FACTORS"


def test_a_title_must_open_with_the_items_own_keyword() -> None:
    """A cross-reference that merely mentions risk factors is not the Item 1A heading."""
    doc = build(strong("Item 1A. See the discussion of risk factors elsewhere"), filler(3))
    assert "risk_factors" not in by_key(doc)


def test_an_inline_cross_reference_does_not_cut_the_real_section_short() -> None:
    doc = build(
        strong("Item 1A. Risk Factors"),
        filler(4),
        strong("Item 7. Management's Discussion and Analysis"),
        filler(2),
        p("Item 1A. Risk Factors, which should be read with this section."),
        filler(2),
        strong("Item 8. Financial Statements and Supplementary Data"),
        filler(2),
    )
    sections = by_key(doc)
    assert sections["risk_factors"].end_block == sections["mdna"].first_block
    assert sections["mdna"].end_block == sections["financial_statements"].first_block


def test_combined_toc_rows_with_no_single_title_are_ignored() -> None:
    """MSFT's "Item 1B, 1C" row names two items at once, so it cannot be either heading."""
    doc = build(row("Item 1B, 1C", "5"), strong("Item 1B. Unresolved Staff Comments"), filler(2))
    assert list(by_key(doc)) == ["unresolved_staff_comments"]


def test_items_are_returned_in_canonical_order_even_in_a_messy_document() -> None:
    doc = build(
        strong("Item 7. Management's Discussion"),
        filler(2),
        strong("Item 1. Business"),
        filler(3),
        strong("Item 8. Financial Statements and Supplementary Data"),
        filler(4),
    )
    items = [span.item for span in locate_sections(doc, "10-K")]
    order = {"1": 1, "7": 7, "8": 8}
    assert [order[i] for i in items] == sorted(order[i] for i in items)


def test_a_document_with_no_recognisable_headings_yields_no_sections() -> None:
    assert locate_sections(build(filler(5)), "10-K") == ()


def test_an_empty_document_yields_no_sections() -> None:
    assert locate_sections(build(), "10-K") == ()


def test_items_of_other_forms_get_positional_keys() -> None:
    doc = build(strong("Item 5. Market for Registrant's Common Equity"), filler(2))
    assert [span.key for span in locate_sections(doc, "DEF 14A")] == ["item_5"]


# --------------------------------------------------------------------------- 10-Q Parts
def minimal_10q() -> ParsedDocument:
    return build(
        strong("PART I - FINANCIAL INFORMATION"),
        strong("Item 1. Financial Statements"),
        filler(3),
        strong("Item 2. Management's Discussion and Analysis"),
        filler(3),
        strong("PART II - OTHER INFORMATION"),
        strong("Item 1. Legal Proceedings"),
        filler(2),
        strong("Item 1A. Risk Factors"),
        filler(3),
    )


def test_a_10q_numbers_items_per_part() -> None:
    """Item 1 means Financial Statements in Part I and Legal Proceedings in Part II."""
    sections = by_key(minimal_10q(), "10-Q")
    assert set(sections) == {"financial_statements", "mdna", "legal_proceedings", "risk_factors"}
    assert sections["financial_statements"].item == "I.1"
    assert sections["legal_proceedings"].item == "II.1"
    assert sections["risk_factors"].item == "II.1A"


def test_a_10q_part_ii_item_1_does_not_swallow_part_i() -> None:
    doc = minimal_10q()
    sections = by_key(doc, "10-Q")
    assert sections["financial_statements"].end_block == sections["mdna"].first_block


# --------------------------------------------------------------------------- risk factors
def rf_doc(*body: str) -> tuple[ParsedDocument, SectionSpan]:
    """A document whose Item 1A body is ``body``."""
    doc = build(
        strong("Item 1A. Risk Factors"),
        *body,
        strong("Item 1B. Unresolved Staff Comments"),
        filler(1),
    )
    return doc, by_key(doc)["risk_factors"]


HEAD_A = "We depend on a limited number of suppliers for critical components."
HEAD_B = "Our results may fluctuate significantly from quarter to quarter."


def test_each_emphasised_sentence_opens_a_risk_factor() -> None:
    doc, section = rf_doc(strong(HEAD_A), filler(2), strong(HEAD_B), filler(2))
    factors = split_risk_factors(doc, section)
    assert [f.title for f in factors] == [HEAD_A, HEAD_B]


def test_a_risk_factor_spans_its_headline_and_body_and_nothing_more() -> None:
    doc, section = rf_doc(strong(HEAD_A), filler(2), strong(HEAD_B), filler(2))
    first, second = split_risk_factors(doc, section)
    assert doc.text[first.start : first.end].startswith(HEAD_A)
    assert HEAD_B not in doc.text[first.start : first.end]
    assert first.end < second.start
    assert doc.text[second.start : second.end].startswith(HEAD_B)


def test_the_last_risk_factor_stops_at_the_end_of_the_section() -> None:
    doc, section = rf_doc(strong(HEAD_A), filler(2))
    (factor,) = split_risk_factors(doc, section)
    assert factor.end == section.end


def test_group_headings_label_the_risk_factors_beneath_them() -> None:
    doc, section = rf_doc(
        strong("Risks Related to Our Operations"),
        strong(HEAD_A),
        filler(1),
        strong("Risks Related to Our Stock"),
        strong(HEAD_B),
        filler(1),
    )
    first, second = split_risk_factors(doc, section)
    assert first.category == "Risks Related to Our Operations"
    assert second.category == "Risks Related to Our Stock"


def test_a_group_heading_is_not_itself_a_risk_factor() -> None:
    doc, section = rf_doc(strong("Business Risks"), strong(HEAD_A), filler(1))
    assert [f.title for f in split_risk_factors(doc, section)] == [HEAD_A]


def test_risk_factors_before_any_group_heading_have_no_category() -> None:
    doc, section = rf_doc(strong(HEAD_A), filler(1))
    assert split_risk_factors(doc, section)[0].category is None


def test_a_sub_heading_inside_a_risk_factor_does_not_split_it() -> None:
    """MSFT's "Competition in the technology sector" is emphasised but is not a new risk."""
    doc, section = rf_doc(
        strong(HEAD_A), strong("Competition in the technology sector"), filler(2), strong(HEAD_B)
    )
    assert len(split_risk_factors(doc, section)) == 2


def test_a_bold_opening_sentence_inside_a_paragraph_is_a_headline() -> None:
    """MSFT's other pattern: the headline is a bold lead-in, not a paragraph of its own."""
    doc, section = rf_doc(lead_in(HEAD_A, "Body text follows in the same paragraph."), filler(1))
    (factor,) = split_risk_factors(doc, section)
    assert factor.title == HEAD_A


def test_a_short_bold_phrase_opening_a_paragraph_is_not_a_headline() -> None:
    doc, section = rf_doc(lead_in("Overview.", "Body text follows in the same paragraph."))
    assert split_risk_factors(doc, section) == ()


def test_an_italic_headline_counts_the_same_as_a_bold_one() -> None:
    doc, section = rf_doc(italic(HEAD_A), filler(1))
    assert len(split_risk_factors(doc, section)) == 1


def test_the_preamble_is_not_a_risk_factor() -> None:
    doc, section = rf_doc(
        strong("You should carefully consider the risks described below before investing."),
        strong(HEAD_A),
        filler(1),
    )
    assert [f.title for f in split_risk_factors(doc, section)] == [HEAD_A]


def test_a_headline_without_a_full_stop_is_not_a_risk_factor() -> None:
    doc, section = rf_doc(strong("A heading with no terminal punctuation at all here"), filler(1))
    assert split_risk_factors(doc, section) == ()


def test_a_very_short_emphasised_sentence_is_not_a_risk_factor() -> None:
    doc, section = rf_doc(strong("See below."), filler(1))
    assert split_risk_factors(doc, section) == ()


def test_emphasised_table_rows_are_not_risk_factors() -> None:
    doc, section = rf_doc(row(f"<b>{HEAD_A}</b>", "12"), filler(1))
    assert split_risk_factors(doc, section) == ()


def test_the_section_heading_itself_is_not_a_risk_factor() -> None:
    doc, section = rf_doc(strong("Risk Factors"), strong(HEAD_A), filler(1))
    assert [f.title for f in split_risk_factors(doc, section)] == [HEAD_A]


def test_a_section_with_no_emphasis_cannot_be_split_and_says_so() -> None:
    """Empty means "could not split", which the tool discloses; it is not "no risk factors"."""
    doc, section = rf_doc(p(HEAD_A), filler(3))
    assert split_risk_factors(doc, section) == ()


# --------------------------------------------------------------------------- segment note
def notes_doc(*notes: str) -> ParsedDocument:
    return build(
        strong("Item 8. Financial Statements and Supplementary Data"),
        filler(1),
        *notes,
        strong("Item 9. Changes in and Disagreements with Accountants"),
        filler(1),
    )


def test_the_segment_note_runs_from_its_heading_to_the_next_note() -> None:
    doc = notes_doc(
        strong("Note 12 - Income Taxes"),
        filler(2),
        strong("Note 13 - Segment Information and Geographic Data"),
        filler(3),
        strong("Note 14 - Related Parties"),
        filler(2),
    )
    note = find_segment_note(doc, [by_key(doc)["financial_statements"]])
    assert note is not None
    assert note.key == "segment_note"
    assert doc.blocks[note.first_block].text.startswith("Note 13")
    assert doc.blocks[note.end_block].text.startswith("Note 14")


def test_a_note_numbered_without_the_word_note_is_found_when_emphasised() -> None:
    """PLTR prints "13. Segment and Geographic Information"."""
    doc = notes_doc(
        strong("12. Taxes"),
        filler(1),
        strong("13. Segment and Geographic Information"),
        filler(2),
        strong("14. Related Party Transactions"),
    )
    note = find_segment_note(doc, [by_key(doc)["financial_statements"]])
    assert note is not None
    assert doc.blocks[note.first_block].text.startswith("13. Segment")


def test_a_numbered_paragraph_that_is_not_emphasised_is_not_a_note() -> None:
    doc = notes_doc(p("13. Segment and Geographic Information is discussed here"), filler(2))
    assert find_segment_note(doc, [by_key(doc)["financial_statements"]]) is None


def test_the_candidate_with_the_longest_span_is_the_segment_note() -> None:
    """A stray "Note 5 - segment" cross-reference must not beat the real note."""
    doc = notes_doc(
        strong("Note 5 - Segment disclosures are in Note 13"),
        strong("Note 6 - Leases"),
        filler(1),
        strong("Note 13 - Segment Information"),
        filler(5),
        strong("Note 14 - Subsequent Events"),
    )
    note = find_segment_note(doc, [by_key(doc)["financial_statements"]])
    assert note is not None
    assert doc.blocks[note.first_block].text.startswith("Note 13")


def test_the_search_falls_back_through_the_regions_in_order() -> None:
    """NVIDIA answers Item 8 with a pointer and prints the notes under Item 15."""
    doc = build(
        strong("Item 8. Financial Statements and Supplementary Data"),
        p("The information is set forth in Item 15."),
        strong("Item 15. Exhibits and Financial Statement Schedules"),
        filler(1),
        strong("Note 16 - Segment Information"),
        filler(4),
    )
    sections = by_key(doc)
    note = find_segment_note(doc, [sections["financial_statements"], sections["exhibits"]])
    assert note is not None
    assert doc.blocks[note.first_block].text.startswith("Note 16")


def test_the_whole_document_is_searched_when_no_region_holds_the_note() -> None:
    doc = build(filler(1), strong("Note 3 - Segment Information"), filler(3))
    note = find_segment_note(doc)
    assert note is not None


def test_a_filing_with_no_segment_note_returns_none() -> None:
    doc = notes_doc(strong("Note 1 - Organization"), filler(2))
    assert find_segment_note(doc, [by_key(doc)["financial_statements"]]) is None


def test_table_rows_are_not_mistaken_for_note_headings() -> None:
    doc = notes_doc(row("Note 4 - Segment", "12"), filler(2))
    assert find_segment_note(doc, [by_key(doc)["financial_statements"]]) is None


def test_an_item_with_no_keyword_rule_is_accepted_on_its_number_alone() -> None:
    """Items outside the 10-K table (a new SEC Item, say) are still located, by position."""
    doc = build(strong("Item 17. A Newly Created Disclosure Item"), filler(3))
    assert [span.key for span in locate_sections(doc, "10-K")] == ["item_17"]


def test_a_shorter_second_segment_note_does_not_displace_the_longer_first() -> None:
    doc = notes_doc(
        strong("Note 13 - Segment Information"),
        filler(5),
        strong("Note 14 - Segment tables are summarised above"),
        strong("Note 15 - Subsequent Events"),
        filler(1),
    )
    note = find_segment_note(doc, [by_key(doc)["financial_statements"]])
    assert note is not None
    assert doc.blocks[note.first_block].text.startswith("Note 13")


def test_a_long_paragraph_that_merely_begins_with_item_text_is_not_a_heading() -> None:
    """Headings are short; a 300-character sentence opening "Item 1A. Risk Factors" is prose."""
    prose = "Item 1A. Risk Factors " + "that are described elsewhere in this report. " * 8
    doc = build(strong("Item 1A. Risk Factors"), filler(3), p(prose), filler(2))
    (risk,) = (s for s in locate_sections(doc, "10-K") if s.key == "risk_factors")
    assert doc.blocks[risk.first_block].text == "Item 1A. Risk Factors"
    assert risk.end_block == len(doc.blocks), "the prose paragraph did not end the section"
