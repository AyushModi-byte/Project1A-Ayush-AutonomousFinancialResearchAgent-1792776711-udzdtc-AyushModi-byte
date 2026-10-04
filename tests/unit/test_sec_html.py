"""Tests for the filing HTML → text converter (:mod:`tools.sec_html`).

The converter's contract is that **the text and the offsets travel together**: every block's
``start``/``end`` indexes ``ParsedDocument.text`` exactly, because a citation's ``char_span`` is
only meaningful if re-slicing the text reproduces the quote. Most tests here therefore assert on the
block list *and* on that round trip.
"""

# ruff: noqa: RUF001  (these tests assert on typographic apostrophes on purpose: decoding them
# correctly is the behaviour under test, and an ASCII stand-in would test nothing)
from __future__ import annotations

import pytest

from tests.unit.sec_builders import BOLD, ITALIC, build, lead_in, p, row, strong
from tools.sec_html import PARSER_VERSION, decode_html, html_to_document


def texts(*parts: str) -> list[str]:
    """Return the block texts of a built document."""
    return [block.text for block in build(*parts).blocks]


# --------------------------------------------------------------------------- decoding
def test_utf8_bytes_decode_unchanged() -> None:
    assert decode_html("Apple’s 10-K".encode()) == "Apple’s 10-K"


def test_a_windows_1252_meta_declaration_is_honoured() -> None:
    """Prevents ``Management<U+FFFD>s`` in a heading, which then fails every title match."""
    raw = b'<html><head><meta charset="windows-1252"></head><body>Management\x92s</body></html>'
    assert "Management’s" in decode_html(raw)


def test_a_http_charset_wins_over_a_guess() -> None:
    assert decode_html(b"caf\xe9", declared="latin-1") == "café"


def test_an_xml_declaration_is_honoured() -> None:
    raw = b'<?xml version="1.0" encoding="windows-1252"?><p>it\x92s</p>'
    assert "it’s" in decode_html(raw)


def test_undeclared_non_utf8_falls_back_to_windows_1252() -> None:
    """cp1252 maps every byte, so the last resort cannot raise."""
    assert decode_html(b"it\x92s") == "it’s"


def test_an_unknown_declared_charset_is_skipped_not_fatal() -> None:
    assert decode_html(b"plain", declared="no-such-charset") == "plain"


# --------------------------------------------------------------------------- blocks and offsets
def test_block_elements_become_separate_blocks() -> None:
    assert texts(p("One"), p("Two"), "<p>Three</p>") == ["One", "Two", "Three"]


def test_a_line_break_splits_a_block() -> None:
    assert texts("<div>First<br>Second</div>") == ["First", "Second"]


def test_whitespace_and_nbsp_are_collapsed() -> None:
    assert texts(p("A   lot\n of\xa0 space  ")) == ["A lot of space"]


def test_character_references_are_decoded() -> None:
    assert texts(p("AT&amp;T &#8217;s &#x2014; ok")) == ["AT&T ’s — ok"]


def test_every_block_offset_indexes_the_document_text() -> None:
    """The invariant citations rest on."""
    doc = build(p("First paragraph"), strong("A heading"), p("Third  one"), row("a", "b"))
    assert doc.blocks
    for block in doc.blocks:
        assert doc.text[block.start : block.end] == block.text
        assert block.end == block.start + len(block.text)


def test_blocks_are_joined_by_single_newlines() -> None:
    doc = build(p("alpha"), p("beta"))
    assert doc.text == "alpha\nbeta"
    assert doc.blocks[1].start == len("alpha") + 1


def test_empty_markup_yields_no_blocks_and_empty_text() -> None:
    doc = html_to_document("")
    assert doc.blocks == ()
    assert doc.text == ""


def test_markup_with_only_whitespace_yields_nothing() -> None:
    assert html_to_document("<div>   </div><p>\n</p>").blocks == ()


def test_the_output_is_deterministic() -> None:
    markup = "<div>x</div>" * 50
    assert html_to_document(markup) == html_to_document(markup)


def test_a_parser_version_is_published() -> None:
    """Spans depend on this module's output, so the version that produced them travels with them."""
    assert PARSER_VERSION


# --------------------------------------------------------------------------- emphasis
def test_a_bold_span_marks_the_whole_block_emphasised() -> None:
    (block,) = build(strong("Heading")).blocks
    assert block.emphasis == 1.0


@pytest.mark.parametrize("style", [f"{BOLD}", "font-weight:bold", "font-weight:600", ITALIC])
def test_bold_and_italic_styles_both_count(style: str) -> None:
    (block,) = html_to_document(f'<div><span style="{style}">Text</span></div>').blocks
    assert block.emphasis == 1.0


def test_normal_weight_is_not_emphasis() -> None:
    (block,) = html_to_document('<div><span style="font-weight:400">Text</span></div>').blocks
    assert block.emphasis == 0.0


@pytest.mark.parametrize("tag", ["b", "strong", "i", "em"])
def test_semantic_tags_count_as_emphasis(tag: str) -> None:
    (block,) = html_to_document(f"<div><{tag}>Text</{tag}></div>").blocks
    assert block.emphasis == 1.0


def test_emphasis_is_the_fraction_of_characters() -> None:
    (block,) = html_to_document(f'<div><span style="{BOLD}">1234</span>5678</div>').blocks
    assert block.emphasis == 0.5


def test_emphasis_is_inherited_from_a_parent_element() -> None:
    (block,) = html_to_document(f'<div style="{BOLD}"><span>inside</span></div>').blocks
    assert block.emphasis == 1.0


def test_a_bold_opening_sentence_is_reported_as_lead_emphasis() -> None:
    """MSFT's pattern: the headline is the first sentence of an otherwise ordinary paragraph."""
    (block,) = build(lead_in("This is the headline sentence.", "And here is the body.")).blocks
    assert block.emphasis < 0.8
    assert block.text[: block.lead_emphasis] == "This is the headline sentence."


def test_a_block_that_does_not_open_with_emphasis_has_no_lead() -> None:
    (block,) = html_to_document(f'<div>plain <span style="{BOLD}">bold</span></div>').blocks
    assert block.lead_emphasis == 0


# --------------------------------------------------------------------------- tables
def test_a_table_row_is_one_block_with_cells_joined() -> None:
    (block,) = build(row("Item 1A.", "Risk Factors", "10")).blocks
    assert block.text == "Item 1A. | Risk Factors | 10"
    assert block.in_table is True


def test_block_elements_inside_a_cell_do_not_split_the_row() -> None:
    (block,) = html_to_document(
        "<table><tr><td><div>Left</div><div>side</div></td><td>Right</td></tr></table>"
    ).blocks
    assert block.text == "Left side | Right"


def test_each_row_is_its_own_block() -> None:
    doc = html_to_document("<table><tr><td>a</td></tr><tr><td>b</td></tr></table>")
    assert [b.text for b in doc.blocks] == ["a", "b"]


def test_text_outside_a_table_is_not_marked_in_table() -> None:
    doc = build(row("x"), p("after"))
    assert [b.in_table for b in doc.blocks] == [True, False]


# --------------------------------------------------------------------------- what is dropped
def test_inline_xbrl_header_content_is_dropped() -> None:
    """``ix:header`` carries hidden facts that are not part of the readable filing."""
    markup = "<body><ix:header><div>hidden fact 12345</div></ix:header><div>visible</div></body>"
    assert [b.text for b in html_to_document(markup).blocks] == ["visible"]


def test_display_none_content_is_dropped() -> None:
    markup = '<div style="display: none">secret</div><div>shown</div>'
    assert [b.text for b in html_to_document(markup).blocks] == ["shown"]


def test_scripts_styles_and_titles_are_dropped() -> None:
    markup = (
        "<head><title>T</title><style>p{color:red}</style></head>"
        "<body><script>var x = 1;</script><div>body</div></body>"
    )
    assert [b.text for b in html_to_document(markup).blocks] == ["body"]


def test_table_of_contents_back_links_are_dropped() -> None:
    """PLTR repeats a bold "Table of Contents" on every page, which would read as a risk factor."""
    assert texts(strong("Table of Contents"), p("real text")) == ["real text"]


def test_bare_page_numbers_are_dropped() -> None:
    assert texts(p("body"), p("17"), p("- 18 -"), p("Page 19")) == ["body"]


def test_a_number_inside_a_table_is_data_not_a_page_number() -> None:
    assert [b.text for b in html_to_document("<table><tr><td>17</td></tr></table>").blocks] == [
        "17"
    ]


# --------------------------------------------------------------------------- tolerance
def test_void_tags_do_not_corrupt_the_open_element_stack() -> None:
    markup = (
        f'<div><span style="{BOLD}">bold<br><img src="x.png">still bold</span></div>'
        "<div>plain</div>"
    )
    doc = html_to_document(markup)
    assert [b.text for b in doc.blocks] == ["bold", "still bold", "plain"]
    assert doc.blocks[2].emphasis == 0.0


def test_stray_closing_tags_are_tolerated() -> None:
    assert texts("</span></div><div>ok</div></b>") == ["ok"]


def test_unclosed_elements_do_not_leak_emphasis_forever() -> None:
    doc = html_to_document(f'<div><span style="{BOLD}">bold</div><div>plain</div>')
    assert doc.blocks[1].emphasis == 0.0


def test_a_self_closing_block_tag_is_handled() -> None:
    assert texts("<div>a<br/>b</div>") == ["a", "b"]
