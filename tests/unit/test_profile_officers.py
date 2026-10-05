"""Officer parsing from filings: the two layouts it understands, and what it refuses (P12).

The text below is **invented but laid out exactly as the real filings were** when read on
2026-10-06 (a Microsoft-style and an NVIDIA-style 10-K table; an Apple-style proxy biography run).
Real filing text is parsed in ``tests/component/test_company_profile_component.py`` from the
recorded filings; here the point is each rule in isolation.
"""

from __future__ import annotations

from datetime import date

import pytest

from tools.profile_officers import parse_officer_table, parse_proxy_biographies

TABLE = """\
PART I
Item 1
INFORMATION ABOUT OUR EXECUTIVE OFFICERS
Our executive officers as of July 29, 2026 were as follows:
Name | | Age | | | Position with the Company
Jane Q. Roe | | | 58 | | | Chairman and Chief Executive Officer
Sam Doe | | | 53 | | | Chief Executive Officer, Widgets Business
Pat Poe | | | 54 | | | Executive Vice President and Chief Financial Officer
Ms. Roe was appointed Chairman of the Board in June 2021.
"""


def test_an_officer_table_is_read_with_ages_titles_and_the_stated_date() -> None:
    parsed = parse_officer_table(TABLE)
    assert parsed is not None
    assert parsed.method == "10k_table"
    assert parsed.as_of == date(2026, 7, 29)
    assert [(o.name, o.age, o.title) for o in parsed.officers] == [
        ("Jane Q. Roe", 58, "Chairman and Chief Executive Officer"),
        ("Sam Doe", 53, "Chief Executive Officer, Widgets Business"),
        ("Pat Poe", 54, "Executive Vice President and Chief Financial Officer"),
    ]


def test_each_row_has_a_span_that_points_at_its_own_line() -> None:
    parsed = parse_officer_table(TABLE)
    assert parsed is not None
    for officer in parsed.officers:
        start, end = officer.char_span
        assert officer.name in TABLE[start:end]
        assert str(officer.age) in TABLE[start:end]


def test_the_table_ends_at_the_first_line_that_is_not_a_row() -> None:
    """The biography sentence after the table must not become an officer."""
    parsed = parse_officer_table(TABLE)
    assert parsed is not None
    assert len(parsed.officers) == 3


def test_an_nvidia_style_table_with_two_pipe_columns_parses_the_same() -> None:
    text = (
        "Information About Our Executive Officers\n"
        "The following sets forth certain information regarding our executive officers, their ages,"
        " and positions as of February 20, 2026:\n"
        "Name | | Age | | Position\n"
        "Alex Roe | | 63 | | President and Chief Executive Officer\n"
        "Kim Poe | | 71 | | Executive Vice President, Worldwide Field Operations\n"
    )
    parsed = parse_officer_table(text)
    assert parsed is not None
    assert parsed.as_of == date(2026, 2, 20)
    assert [o.name for o in parsed.officers] == ["Alex Roe", "Kim Poe"]


def test_a_table_of_contents_entry_is_not_mistaken_for_the_section() -> None:
    toc = (
        "Item 1. | | Business | | 3\n"
        "Information about our Executive Officers | | 12\n"
        "Item 1A. | | Risk | | 14\n"
    )
    assert parse_officer_table(toc) is None


def test_a_filing_with_no_table_returns_none_rather_than_a_guess() -> None:
    text = (
        "Executive Officers\nThe information required by this Item will be included in the proxy.\n"
    )
    assert parse_officer_table(text) is None


def test_a_heading_with_no_header_row_nearby_is_skipped() -> None:
    assert (
        parse_officer_table(
            "Executive Officers\n"
            + "filler words " * 200
            + "\nName | Age | Position\nA B | 50 | CEO\n"
        )
        is None
    )


@pytest.mark.parametrize("age", ["12", "130", "x1"])
def test_an_implausible_age_ends_the_table(age: str) -> None:
    row = f"Ada Lovelace | {age} | Chief Executive Officer"
    text = f"Executive Officers\nName | Age | Position\n{row}\n"
    assert parse_officer_table(text) is None


def test_a_single_word_name_is_not_an_officer_row() -> None:
    text = "Executive Officers\nName | Age | Position\nCher | 60 | Chief Executive Officer\n"
    assert parse_officer_table(text) is None


def test_with_no_as_of_sentence_the_date_is_none_so_the_caller_can_say_so() -> None:
    text = (
        "Executive Officers\nName | Age | Position\nAda Lovelace | 50 | Chief Executive Officer\n"
    )
    parsed = parse_officer_table(text)
    assert parsed is not None
    assert parsed.as_of is None


# ==================================================================================== proxy
PROXY = """\
Executive
Officers
Kate Adams Senior Vice President, General Counsel and Secretary | | Ms. Adams, 61, is GC.
Sabih Khan Chief Operating Officer | | Mr. Khan, 59, oversees worldwide operations.
Deirdre O\u2019Brien Senior Vice President, Retail + People | | Ms. O\u2019Brien, 59, runs retail.
Pat Director Independent Director | | Dr. Director, 66, has served on the Board since 2010.
Our 2025 Named Executive Officers Tim Cook Chief Executive Officer Kevan Parekh Senior Vice
President, Chief Financial Officer
"""


def test_proxy_biographies_split_the_run_together_name_and_title_by_the_surname() -> None:
    parsed = parse_proxy_biographies(PROXY)
    assert parsed is not None
    assert parsed.method == "proxy_biographies"
    assert parsed.as_of is None
    rows = {o.name: (o.title, o.age) for o in parsed.officers}
    assert rows["Kate Adams"] == ("Senior Vice President, General Counsel and Secretary", 61)
    assert rows["Sabih Khan"] == ("Chief Operating Officer", 59)
    assert rows["Deirdre O\u2019Brien"][1] == 59  # an apostrophe in the surname still splits


def test_a_directors_biography_is_not_an_officer() -> None:
    parsed = parse_proxy_biographies(PROXY)
    assert parsed is not None
    assert "Pat Director" not in {o.name for o in parsed.officers}


def test_the_ceo_is_taken_from_the_named_executive_officer_run() -> None:
    parsed = parse_proxy_biographies(PROXY)
    assert parsed is not None
    ceo = next(o for o in parsed.officers if o.name == "Tim Cook")
    assert ceo.title == "Chief Executive Officer"
    assert ceo.age is None


def test_an_entry_whose_surname_is_not_in_the_left_part_is_dropped_not_guessed() -> None:
    text = "Kate Adams Senior Vice President | | Ms. Smith, 61, oversees legal.\n"
    assert parse_proxy_biographies(text) is None


def test_an_entry_with_no_officer_title_after_the_name_is_dropped() -> None:
    assert (
        parse_proxy_biographies("Kate Adams Philanthropist | | Ms. Adams, 61, is generous.\n")
        is None
    )


def test_a_proxy_in_another_layout_yields_none() -> None:
    assert (
        parse_proxy_biographies("The Board has nine directors.\nNo officers are described.") is None
    )


def test_a_duplicate_biography_is_counted_once() -> None:
    line = "Kate Adams Senior Vice President, General Counsel | | Ms. Adams, 61, oversees legal.\n"
    parsed = parse_proxy_biographies(line * 2)
    assert parsed is not None
    assert len(parsed.officers) == 1


@pytest.mark.parametrize(
    ("stated", "expected"),
    [
        ("Feb. 20, 2026", date(2026, 2, 20)),
        ("Feb 20, 2026", date(2026, 2, 20)),
        ("February 20, 2026", date(2026, 2, 20)),
        ("Foo 20, 2026", None),
    ],
)
def test_the_as_of_date_accepts_full_and_abbreviated_months_and_nothing_else(
    stated: str, expected: date | None
) -> None:
    text = (
        f"Executive Officers\nOur officers as of {stated} were:\n"
        "Name | Age | Position\nAda Lovelace | 50 | Chief Executive Officer\n"
    )
    parsed = parse_officer_table(text)
    assert parsed is not None
    assert parsed.as_of == expected
