"""Reading a segment from a 10-K segment note: both layouts, the traps found on real filings (P13).

The text here is **invented in the layouts of the real notes** (read 2026-10-06): the point is each
rule in isolation, including the two defects the first live run exposed - a stray heading in the
prose that matched the wrong block (Amazon), and a table that prints "$" on some rows only
(Alphabet). The real notes are parsed from the recordings in the component tests.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from tools.peer_config import SegmentMember
from tools.peer_segment_parse import SegmentParseError, parse_segment


def blocks(
    label: str = "Cloud", rev: str = "Net sales", oi: str = "Operating income"
) -> SegmentMember:
    return SegmentMember(
        ticker="TST",
        segment=label,
        comparability="reported_segment",
        layout="blocks",
        label=label,
        revenue_label=rev,
        operating_income_label=oi,
        caveats=("c",),
    )


def rows(label: str = "Cloud") -> SegmentMember:
    return SegmentMember(
        ticker="TST",
        segment=label,
        comparability="reported_segment",
        layout="rows",
        label=label,
        revenue_heading="Revenues:",
        operating_income_heading="Operating income (loss):",
        caveats=("c",),
    )


BLOCKS = """\
Information on reportable segments is as follows (in millions):
Year Ended December 31,
2023 | | 2024 | | 2025
Retail
Net sales | $ | 300,000 | | | $ | 320,000 | | | $ | 350,000
Operating expenses | 290,000 | | | 300,000 | | | 320,000
Operating income | $ | 10,000 | | | $ | 20,000 | | | $ | 30,000
Cloud
Net sales | $ | 90,000 | | | $ | 107,000 | | | $ | 128,500
Operating expenses | 66,000 | | | 67,000 | | | 83,000
Operating income | $ | 24,000 | | | $ | 40,000 | | | $ | 45,500
Consolidated
Net sales | $ | 390,000 | | | $ | 427,000 | | | $ | 478,500
"""

ROWS = """\
The following table presents revenue and profit by segment (in millions):
Year Ended December 31,
2023 | | 2024 | | 2025
Revenues:
Services | $ | 272,543 | | | $ | 304,930 | | | $ | 342,721
Cloud | 33,088 | | | 43,229 | | | 58,705
Other | 1,527 | | | 1,648 | | | 1,537
Total revenues | $ | 307,394 | | | $ | 350,018 | | | $ | 402,836
Operating income (loss):
Services | $ | 95,858 | | | $ | 121,263 | | | $ | 139,404
Cloud | 1,716 | | | 6,112 | | | 13,910
Other | (4,095) | | | (4,444) | | | (7,515)
Total income | $ | 84,293 | | | $ | 112,390 | | | $ | 129,039
"""


# ======================================================================================= blocks
def test_a_block_layout_reads_the_named_segments_revenue_and_operating_income() -> None:
    f = parse_segment(BLOCKS, blocks())
    assert f.years == (2023, 2024, 2025)
    assert f.latest_year == 2025
    assert f.revenue == {
        2023: Decimal(90_000) * 10**6,
        2024: Decimal(107_000) * 10**6,
        2025: Decimal(128_500) * 10**6,
    }
    assert f.operating_income[2025] == Decimal(45_500) * 10**6


def test_values_are_converted_from_millions_to_base_units() -> None:
    assert parse_segment(BLOCKS, blocks()).revenue[2025] == Decimal("128500000000")
    assert parse_segment(BLOCKS.replace("in millions", "in thousands"), blocks()).revenue[
        2025
    ] == Decimal("128500000")
    assert parse_segment(BLOCKS.replace("in millions", "in billions"), blocks()).revenue[
        2025
    ] == Decimal("128500000000000")


def test_the_segment_is_taken_from_its_own_block_not_the_one_before_it() -> None:
    f = parse_segment(BLOCKS, blocks("Retail"))
    assert f.revenue[2025] == Decimal(350_000) * 10**6
    assert f.operating_income[2025] == Decimal(30_000) * 10**6


def test_a_heading_in_the_prose_does_not_capture_the_next_blocks_rows() -> None:
    """Amazon's note names "AWS" on its own line in the description, then North America's table
    follows within a few lines; the first match must not borrow the wrong block's figures."""
    prose = "Cloud\nThe Cloud segment consists of compute and storage services.\n"
    text = prose + BLOCKS
    f = parse_segment(text, blocks())
    assert f.revenue[2025] == Decimal(128_500) * 10**6


def test_a_line_with_no_numbers_ends_a_blocks_scan() -> None:
    text = BLOCKS.replace(
        "Operating expenses | 66,000 | | | 67,000 | | | 83,000\n", "A note.\n"
    ).replace("Operating income | $ | 24,000 | | | $ | 40,000 | | | $ | 45,500\n", "")
    with pytest.raises(SegmentParseError, match="no block headed 'Cloud'"):
        parse_segment(text, blocks())


def test_a_trailing_segment_word_in_the_block_header_is_accepted() -> None:
    f = parse_segment(BLOCKS.replace("\nCloud\n", "\nCloud segment\n"), blocks())
    assert f.revenue[2025] == Decimal(128_500) * 10**6


def test_a_footnote_marker_on_a_metric_label_is_ignored() -> None:
    f = parse_segment(
        BLOCKS.replace("Net sales | $ | 90,000", "Net sales (2) | $ | 90,000"), blocks()
    )
    assert f.revenue[2023] == Decimal(90_000) * 10**6


def test_a_row_label_must_match_whole_so_a_longer_label_is_not_the_metric() -> None:
    text = BLOCKS.replace("Cloud\nNet sales |", "Cloud\nNet sales growth |")
    with pytest.raises(SegmentParseError):
        parse_segment(text, blocks())


# ======================================================================================== rows
def test_a_rows_layout_reads_the_segment_under_each_metric_heading() -> None:
    f = parse_segment(ROWS, rows())
    assert f.revenue[2025] == Decimal(58_705) * 10**6
    assert f.operating_income[2025] == Decimal(13_910) * 10**6


def test_a_negative_in_parentheses_is_negative() -> None:
    f = parse_segment(ROWS, rows("Other"))
    assert f.operating_income == {
        2023: Decimal(-4_095) * 10**6,
        2024: Decimal(-4_444) * 10**6,
        2025: Decimal(-7_515) * 10**6,
    }


def test_the_dollar_sign_is_found_across_the_table_not_only_on_the_segments_own_row() -> None:
    """Alphabet's Google Cloud row carries no "$"; the table's first row does."""
    assert parse_segment(ROWS, rows()).in_dollars is True
    assert parse_segment(ROWS.replace("$ | ", ""), rows()).in_dollars is False


def test_a_dash_is_a_missing_value_not_zero() -> None:
    f = parse_segment(
        ROWS.replace("1,527 | | | 1,648 | | | 1,537", "— | | | 1,648 | | | 1,537"), rows("Other")
    )
    assert f.revenue[2023] is None
    assert f.revenue[2024] == Decimal(1_648) * 10**6


# ===================================================================================== the header
def test_years_are_read_from_the_header_in_the_order_the_table_prints_them() -> None:
    """Microsoft prints newest first; Amazon oldest first. Neither is assumed."""
    newest_first = BLOCKS.replace(
        "2023 | | 2024 | | 2025", "Year Ended June 30, | | | 2026 | | | 2025 | | | 2024"
    )
    f = parse_segment(newest_first, blocks())
    assert f.years == (2026, 2025, 2024)
    assert f.latest_year == 2026
    assert f.revenue[2026] == Decimal(90_000) * 10**6
    assert f.revenue[2024] == Decimal(128_500) * 10**6


def test_a_table_with_no_year_header_is_refused() -> None:
    with pytest.raises(SegmentParseError, match="no year header"):
        parse_segment(BLOCKS.replace("2023 | | 2024 | | 2025\n", ""), blocks())


def test_a_table_that_does_not_state_its_unit_is_refused_not_guessed() -> None:
    with pytest.raises(SegmentParseError, match="thousands, millions or billions"):
        parse_segment(BLOCKS.replace("(in millions)", ""), blocks())


def test_fewer_values_than_years_is_refused() -> None:
    text = BLOCKS.replace(
        "Net sales | $ | 90,000 | | | $ | 107,000 | | | $ | 128,500",
        "Net sales | $ | 90,000 | | | $ | 107,000",
    )
    with pytest.raises(SegmentParseError, match="has 2 values for 3 years"):
        parse_segment(text, blocks())


# ===================================================================================== not found
def test_a_segment_that_is_not_in_the_note_names_what_was_not_found() -> None:
    with pytest.raises(
        SegmentParseError, match=r"no block headed 'Quantum'.*'Net sales'.*'Operating income'"
    ):
        parse_segment(BLOCKS, blocks("Quantum"))
    with pytest.raises(
        SegmentParseError, match=r"no heading 'Revenues:' followed by a 'Quantum' row"
    ):
        parse_segment(ROWS, rows("Quantum"))


def test_a_layout_the_mapping_does_not_describe_fails_loudly_never_with_a_guess() -> None:
    with pytest.raises(SegmentParseError):
        parse_segment(ROWS, blocks())  # right data, wrong declared layout
    with pytest.raises(SegmentParseError):
        parse_segment(BLOCKS, rows())


def test_the_error_is_a_data_quality_error_so_the_executor_classifies_it() -> None:
    from ara.errors import DataQualityError

    assert issubclass(SegmentParseError, DataQualityError)


def test_an_empty_note_is_refused() -> None:
    with pytest.raises(SegmentParseError):
        parse_segment("", blocks())


def test_the_char_span_covers_the_two_rows_that_were_read() -> None:
    f = parse_segment(BLOCKS, blocks())
    start, end = f.char_span
    assert "Net sales | $ | 90,000" in BLOCKS[start:end]
    assert BLOCKS[start:end].endswith("45,500")
