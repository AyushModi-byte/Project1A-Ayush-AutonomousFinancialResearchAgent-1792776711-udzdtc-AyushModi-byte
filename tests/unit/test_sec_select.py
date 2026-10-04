"""Tests for filing selection, chunking and budgeting (:mod:`tools.sec_select`).

These are the rules that decide *which* filing an argument set means and *how much* of it comes
back — pure functions, so each is tested with a literal rather than a recording.
"""

from __future__ import annotations

from datetime import date
from itertools import pairwise

import pytest

from ara.errors import FilingNotFoundError
from tests.unit.sec_builders import build, p, strong
from tools.sec_index import FilingRecord, Submissions
from tools.sec_models import SecFilingArgs, TextChunk
from tools.sec_sections import SectionSpan
from tools.sec_select import (
    CHUNK_CHARS,
    budget_section,
    resolve_statements,
    select_filing,
    window_chunks,
)


def rec(
    accession: str,
    form: str,
    filed: str,
    report: str | None = None,
) -> FilingRecord:
    return FilingRecord(
        accession=accession,
        form=form,
        filing_date=date.fromisoformat(filed),
        report_date=date.fromisoformat(report) if report else None,
        primary_document="doc.htm",
    )


def subs(*records: FilingRecord) -> Submissions:
    return Submissions(cik="0000000001", name="Example Corp", filings=tuple(records))


def args(**overrides: object) -> SecFilingArgs:
    values: dict[str, object] = {"ticker": "EX", "filing_type": "10-K"}
    values.update(overrides)
    return SecFilingArgs.model_validate(values)


TENKS = (
    rec("0000000001-26-000001", "10-K", "2026-02-20", "2025-12-31"),
    rec("0000000001-25-000001", "10-K", "2025-02-20", "2024-12-31"),
    rec("0000000001-24-000001", "10-K", "2024-02-20", "2023-12-31"),
)


# --------------------------------------------------------------------------- selection
def test_the_most_recent_filing_of_the_form_is_the_default() -> None:
    chosen, others = select_filing(subs(*reversed(TENKS)), args())
    assert chosen.accession == "0000000001-26-000001"
    assert [o.accession for o in others] == ["0000000001-25-000001", "0000000001-24-000001"]


def test_other_forms_are_never_selected() -> None:
    chosen, _ = select_filing(
        subs(rec("0000000001-26-000009", "10-Q", "2026-05-01", "2026-03-31"), *TENKS), args()
    )
    assert chosen.form == "10-K"


def test_an_amendment_is_a_different_form_and_is_not_returned_for_a_10k() -> None:
    """``10-K/A`` rarely contains the full document; returning it as "the 10-K" would mislead."""
    amended = rec("0000000001-26-000002", "10-K/A", "2026-03-01", "2025-12-31")
    chosen, _ = select_filing(subs(amended, *TENKS), args())
    assert chosen.accession == "0000000001-26-000001"


def test_a_10k_year_is_the_year_of_the_period_not_the_filing() -> None:
    """A December year-end 10-K is filed the *next* February; "2025" means the 2025 report."""
    chosen, _ = select_filing(subs(*TENKS), args(year=2025))
    assert chosen.accession == "0000000001-26-000001"


def test_a_january_year_end_belongs_to_the_year_the_period_ends_in() -> None:
    """NVIDIA's period ending 25 Jan 2026 is its fiscal 2026."""
    nvda = rec("0000000001-26-000003", "10-K", "2026-02-25", "2026-01-25")
    chosen, _ = select_filing(subs(nvda), args(year=2026))
    assert chosen.accession == nvda.accession


def test_a_10q_year_is_also_the_period_year() -> None:
    q = rec("0000000001-26-000010", "10-Q", "2026-01-30", "2025-12-27")
    chosen, _ = select_filing(subs(q), args(filing_type="10-Q", year=2025))
    assert chosen.accession == q.accession


def test_an_8k_year_is_the_filing_year() -> None:
    k8 = rec("0000000001-26-000020", "8-K", "2026-03-01", "2026-02-27")
    chosen, _ = select_filing(subs(k8), args(filing_type="8-K", year=2026))
    assert chosen.accession == k8.accession


def test_a_proxy_statement_year_is_the_filing_year() -> None:
    proxy = rec("0000000001-26-000030", "DEF 14A", "2026-01-08", "2026-02-24")
    chosen, _ = select_filing(subs(proxy), args(filing_type="DEF 14A", year=2026))
    assert chosen.accession == proxy.accession


def test_a_filing_with_no_period_falls_back_to_its_filing_year() -> None:
    chosen, _ = select_filing(
        subs(rec("0000000001-24-000005", "10-K", "2024-03-01")), args(year=2024)
    )
    assert chosen.accession == "0000000001-24-000005"


def test_several_filings_in_a_year_are_listed_so_one_can_be_picked_by_accession() -> None:
    quarters = tuple(
        rec(f"0000000001-25-0000{n}0", "10-Q", f"2025-0{n}-15", f"2025-0{n - 1}-30") for n in (5, 8)
    )
    chosen, others = select_filing(subs(*quarters), args(filing_type="10-Q", year=2025))
    assert chosen.filing_date > others[0].filing_date
    assert len(others) == 1


def test_at_most_six_alternatives_are_listed() -> None:
    many = tuple(rec(f"0000000001-25-{n:06d}", "8-K", f"2025-01-{n:02d}") for n in range(1, 20))
    _, others = select_filing(subs(*many), args(filing_type="8-K"))
    assert len(others) == 6


def test_an_exact_accession_overrides_the_year() -> None:
    chosen, others = select_filing(subs(*TENKS), args(accession="0000000001-24-000001", year=2025))
    assert chosen.accession == "0000000001-24-000001"
    assert all(o.accession != chosen.accession for o in others)


def test_an_unknown_accession_is_a_filing_not_found_error() -> None:
    with pytest.raises(FilingNotFoundError, match="0000000001-20-000001"):
        select_filing(subs(*TENKS), args(accession="0000000001-20-000001"))


def test_an_accession_of_the_wrong_form_says_what_it_is() -> None:
    q = rec("0000000001-26-000010", "10-Q", "2026-05-01", "2026-03-31")
    with pytest.raises(FilingNotFoundError, match="is a 10-Q, not a 10-K"):
        select_filing(subs(q, *TENKS), args(accession=q.accession))


def test_a_missing_year_lists_the_years_that_do_exist() -> None:
    """ "No 10-K for 2012" is far more useful when it adds what the earliest on record is."""
    with pytest.raises(FilingNotFoundError) as caught:
        select_filing(subs(*TENKS), args(year=2012))
    assert "2012" in str(caught.value)
    assert "2025" in str(caught.value)


def test_a_company_with_no_filing_of_the_form_says_so() -> None:
    with pytest.raises(FilingNotFoundError, match="none of that form"):
        select_filing(subs(), args())


# --------------------------------------------------------------------------- chunking
def make_section(*parts: str) -> tuple[object, SectionSpan]:
    doc = build(strong("Item 7. Management's Discussion"), *parts)
    first = 0
    return doc, SectionSpan("mdna", "7", "Item 7", first, len(doc.blocks), 0, len(doc.text))


def test_a_section_is_cut_on_block_boundaries_into_contiguous_chunks() -> None:
    doc, span = make_section(*(p(f"paragraph {i} " + "word " * 400) for i in range(10)))
    chunks = window_chunks(doc, span)  # type: ignore[arg-type]
    assert len(chunks) > 1
    for chunk in chunks:
        assert doc.text[chunk.char_span[0] : chunk.char_span[1]] == chunk.text  # type: ignore[attr-defined]
    for before, after in pairwise(chunks):
        assert after.char_span[0] == before.char_span[1] + 1, "chunks must tile the section"
    assert chunks[0].char_span[0] == span.start
    assert chunks[-1].char_span[1] == span.end


def test_chunks_respect_the_window_except_for_one_oversized_paragraph() -> None:
    doc, span = make_section(p("a " * 100), p("x" * (CHUNK_CHARS * 2)), p("b " * 100))
    chunks = window_chunks(doc, span)  # type: ignore[arg-type]
    big = [c for c in chunks if len(c.text) > CHUNK_CHARS]
    assert len(big) == 1, "a paragraph longer than the window is kept whole, not split mid-sentence"
    assert all(len(c.text) <= CHUNK_CHARS for c in chunks if c is not big[0])


def test_chunks_are_indexed_in_order_and_only_the_first_carries_the_title() -> None:
    doc, span = make_section(*(p("word " * 600) for _ in range(6)))
    chunks = window_chunks(doc, span)  # type: ignore[arg-type]
    assert [c.index for c in chunks] == list(range(len(chunks)))
    assert chunks[0].title == "Item 7"
    assert all(c.title is None for c in chunks[1:])
    assert all(c.kind == "section" for c in chunks)


def test_a_short_section_is_a_single_chunk() -> None:
    doc, span = make_section(p("short"))
    assert len(window_chunks(doc, span)) == 1  # type: ignore[arg-type]


# --------------------------------------------------------------------------- budgeting
SPAN = SectionSpan("risk_factors", "1A", "Risk Factors", 0, 10, 0, 1000)


def chunk(index: int, size: int = 100) -> TextChunk:
    start = index * (size + 1)
    return TextChunk(
        index=index,
        kind="risk_factor",
        title=f"t{index}",
        text="x" * size,
        char_span=(start, start + size),
    )


def test_everything_fits_when_the_budget_allows() -> None:
    page = budget_section(SPAN, [chunk(i) for i in range(3)], "risk_factor_headings", 1000)
    assert len(page.chunks) == 3
    assert page.truncated is False
    assert page.next_chunk_offset is None
    assert page.omitted_chunks == 0
    assert page.total_chunks == 3


def test_whole_chunks_are_kept_until_the_next_would_overflow() -> None:
    page = budget_section(SPAN, [chunk(i) for i in range(5)], "risk_factor_headings", 250)
    assert [c.index for c in page.chunks] == [0, 1]
    assert page.returned_chars == 200
    assert page.truncated is True
    assert page.omitted_chunks == 3
    assert page.next_chunk_offset == 2


def test_paging_with_next_chunk_offset_visits_every_chunk_exactly_once() -> None:
    """The reason paging exists: a section too big for one response must still be reachable."""
    chunks = [chunk(i) for i in range(11)]
    seen: list[int] = []
    offset = 0
    while True:
        page = budget_section(SPAN, chunks, "risk_factor_headings", 350, offset)
        seen.extend(c.index for c in page.chunks)
        if page.next_chunk_offset is None:
            break
        offset = page.next_chunk_offset
    assert seen == list(range(11))


def test_the_first_chunk_is_returned_even_when_it_alone_exceeds_the_budget() -> None:
    """A tiny budget must not produce an empty page for a section that has content."""
    page = budget_section(SPAN, [chunk(0, 5000), chunk(1)], "risk_factor_headings", 1000)
    assert len(page.chunks) == 1
    assert len(page.chunks[0].text) <= 1000
    assert page.truncated is True
    assert page.chunks[0].char_span[1] - page.chunks[0].char_span[0] == len(page.chunks[0].text)


def test_a_cut_chunk_prefers_a_paragraph_break() -> None:
    text = ("a" * 900) + "\n" + ("b" * 400)
    big = TextChunk(index=0, kind="section", text=text, char_span=(0, len(text)))
    page = budget_section(SPAN, [big], "whole", 1000)
    assert page.chunks[0].text == "a" * 900


def test_an_offset_past_the_end_returns_no_chunks() -> None:
    page = budget_section(SPAN, [chunk(0)], "risk_factor_headings", 1000, offset=5)
    assert page.chunks == ()
    assert page.next_chunk_offset is None
    assert page.total_chunks == 1


def test_the_page_reports_its_own_offset_and_the_section_totals() -> None:
    chunks = [chunk(i) for i in range(4)]
    page = budget_section(SPAN, chunks, "risk_factor_headings", 1000, offset=2)
    assert page.chunk_offset == 2
    assert page.total_chars == 400, "the total describes the whole section, not this page"
    assert page.returned_chars == 200


# --------------------------------------------------------------------------- Item 8 pointer
def span_of(key: str, length: int) -> SectionSpan:
    return SectionSpan(key, key, key, 0, 1, 0, length)


def test_a_pointer_item_8_is_replaced_by_item_15_and_the_swap_is_disclosed() -> None:
    chosen, notes = resolve_statements(
        span_of("financial_statements", 206), span_of("exhibits", 111_456)
    )
    assert chosen.key == "exhibits"
    assert notes
    assert "206" in notes[0]
    assert "Item 15" in notes[0]


def test_a_substantial_item_8_is_returned_as_is() -> None:
    chosen, notes = resolve_statements(
        span_of("financial_statements", 150_000), span_of("exhibits", 200_000)
    )
    assert chosen.key == "financial_statements"
    assert notes == []


def test_a_short_item_8_with_no_item_15_is_returned_as_is() -> None:
    chosen, notes = resolve_statements(span_of("financial_statements", 206), None)
    assert chosen.key == "financial_statements"
    assert notes == []


def test_a_short_item_8_is_not_replaced_by_a_comparably_short_item_15() -> None:
    chosen, _ = resolve_statements(span_of("financial_statements", 206), span_of("exhibits", 500))
    assert chosen.key == "financial_statements"


def test_a_section_with_no_blocks_chunks_to_nothing() -> None:
    doc, _ = make_section(p("only a heading"))
    empty = SectionSpan("mdna", "7", "Item 7", 1, 1, 0, 0)
    assert window_chunks(doc, empty) == []  # type: ignore[arg-type]
