"""SEC-side readers for ``company_profile``: Item 1 excerpt, filing choice, share count (P12)."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

from ara.errors import FilingNotFoundError
from tools.profile_sec import (
    _latest_unambiguous,
    business_excerpt,
    latest_filing,
    read_cover_page_shares,
)
from tools.sec_html import ParsedDocument, html_to_document
from tools.sec_index import CompanyRef, FilingRecord, Submissions

COMPANY = CompanyRef(ticker="ACME", cik="0000000042", name="ACME CORP")


def rec(form: str, filed: date, n: int, doc: str | None = "d.htm") -> FilingRecord:
    return FilingRecord(
        accession=f"0000000042-26-{n:06d}", form=form, filing_date=filed, primary_document=doc
    )


# ============================================================================ latest filing
def test_the_latest_exact_form_wins_and_amendments_are_not_mistaken_for_it() -> None:
    subs = Submissions(
        cik="0000000042",
        name="x",
        filings=(
            rec("10-K", date(2025, 2, 1), 1),
            rec("10-K", date(2026, 2, 1), 2),
            rec("10-K/A", date(2026, 6, 1), 3),
            rec("10-K", date(2026, 9, 1), 4, doc=None),  # no primary document: unreadable
        ),
    )
    chosen = latest_filing(subs, "10-K")
    assert chosen is not None
    assert chosen.accession.endswith("000002")
    assert latest_filing(subs, "DEF 14A") is None


# ============================================================================== Item 1 excerpt
SENTENCE = (
    "The company designs, makes and sells widgets to customers around the world and services them. "
)


def doc_of(*paragraphs: str) -> ParsedDocument:
    html = "<html><body>" + "".join(f"<p>{p}</p>" for p in paragraphs) + "</body></html>"
    return html_to_document(html)


def test_headings_are_skipped_and_the_first_substantial_paragraph_starts_the_excerpt() -> None:
    doc = doc_of("PART I", "Item 1", "BUSINESS", "GENERAL", SENTENCE * 3, "Second paragraph. " * 40)
    found = business_excerpt(doc, 0, len(doc.text))
    assert found is not None
    text, (start, end) = found
    assert text.startswith("The company designs")
    assert doc.text[start:end] == text


def test_the_excerpt_is_cut_at_a_sentence_end_within_1500_characters() -> None:
    doc = doc_of("HEADING", SENTENCE * 40)
    found = business_excerpt(doc, 0, len(doc.text))
    assert found is not None
    text, _ = found
    assert 450 <= len(text) <= 1500
    assert text.endswith("them.")


def test_a_short_business_section_is_returned_whole() -> None:
    doc = doc_of("BUSINESS", SENTENCE * 2)
    found = business_excerpt(doc, 0, len(doc.text))
    assert found is not None
    assert found[0] == (SENTENCE * 2).strip()


def test_a_business_section_under_twenty_words_is_not_taken_as_a_description() -> None:
    """Too little to be a description (more likely a heading): the caller falls back to FMP's."""
    doc = doc_of("BUSINESS", SENTENCE)
    assert business_excerpt(doc, 0, len(doc.text)) is None


def test_a_section_with_only_headings_has_no_excerpt() -> None:
    doc = doc_of("PART I", "Item 1", "BUSINESS")
    assert business_excerpt(doc, 0, len(doc.text)) is None


def test_the_offsets_are_relative_to_the_whole_document_not_the_section() -> None:
    doc = doc_of("Preface " * 30, "HEADING", SENTENCE * 3)
    start = doc.text.index("HEADING")
    found = business_excerpt(doc, start, len(doc.text))
    assert found is not None
    assert doc.text[found[1][0] : found[1][1]] == found[0]
    assert found[1][0] > start


# ================================================================================== share count
def concept(*rows: dict[str, Any]) -> dict[str, Any]:
    return {"units": {"shares": list(rows)}}


def row(
    end: str, val: int, filed: str = "2026-08-01", accn: str = "0000000042-26-000001"
) -> dict[str, Any]:
    return {"end": end, "val": val, "filed": filed, "accn": accn}


def test_the_latest_dated_value_is_chosen() -> None:
    chosen = _latest_unambiguous(
        concept(row("2026-01-15", 90), row("2026-07-15", 100), row("2025-07-15", 80)), COMPANY
    )
    assert chosen is not None
    assert chosen.value == 100
    assert chosen.as_of == date(2026, 7, 15)
    assert chosen.url.endswith("/CIK0000000042/dei/EntityCommonStockSharesOutstanding.json")


def test_two_values_on_the_latest_date_mean_several_classes_and_return_none() -> None:
    assert (
        _latest_unambiguous(concept(row("2026-07-15", 100), row("2026-07-15", 40)), COMPANY) is None
    )


def test_a_restated_value_is_ambiguous_too_and_not_guessed() -> None:
    first = row("2026-07-15", 100, filed="2026-07-20")
    amended = row("2026-07-15", 101, filed="2026-09-01")
    assert _latest_unambiguous(concept(first, amended), COMPANY) is None


def test_the_same_value_filed_twice_is_one_value_and_the_latest_filing_is_cited() -> None:
    chosen = _latest_unambiguous(
        concept(
            row("2026-07-15", 100, filed="2026-07-20", accn="0000000042-26-000001"),
            row("2026-07-15", 100, filed="2026-09-01", accn="0000000042-26-000002"),
        ),
        COMPANY,
    )
    assert chosen is not None
    assert chosen.accession.endswith("000002")


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"units": {}},
        {"units": {"shares": []}},
        {"units": {"shares": [{"end": "x", "val": 1}]}},
        {"units": {"shares": [{"end": "2026-01-01", "val": "many", "accn": "a"}]}},
    ],
)
def test_a_payload_with_no_usable_row_is_none(payload: dict[str, Any]) -> None:
    assert _latest_unambiguous(payload, COMPANY) is None


async def test_a_company_sec_has_no_such_concept_for_is_none_not_an_error() -> None:
    class Client:
        async def company_concept(self, *_a: Any, **_k: Any) -> Any:
            raise FilingNotFoundError("404", tool="sec_filing_search")

    assert await read_cover_page_shares(Client(), COMPANY) is None  # type: ignore[arg-type]
