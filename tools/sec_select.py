"""Pure selection and budgeting helpers for ``sec_filing_search`` (T01).

Split from :mod:`tools.sec_edgar` because none of this touches the network: which of a company's
filings the arguments mean, how a section is cut to fit a character budget, and when Item 8 is only
a pointer. Keeping it pure makes each rule testable with a literal and keeps the tool module about
orchestration.
"""

from __future__ import annotations

from typing import Final

from ara.errors import FilingNotFoundError
from tools.sec_client import TOOL_NAME, FilingRecord, Submissions
from tools.sec_html import Block, ParsedDocument
from tools.sec_models import FilingSummary, SecFilingArgs, SectionPayload, SplitMethod, TextChunk
from tools.sec_sections import SectionSpan

__all__ = ["CHUNK_CHARS", "budget_section", "resolve_statements", "select_filing", "window_chunks"]

#: Forms whose "year" is the year of the period they cover, not the year they were filed.
_PERIOD_FORMS: Final[frozenset[str]] = frozenset({"10-K", "10-Q"})
_MAX_ALTERNATIVES: Final[int] = 6
#: Target size of a non-risk-factor chunk, in characters (about 1,500 tokens).
CHUNK_CHARS: Final[int] = 6_000
#: Item 8 shorter than this is a pointer to Item 15, not the statements themselves.
_POINTER_ITEM_CHARS: Final[int] = 1_500
#: A truncated section is cut at the last paragraph break in the final slice of the budget, not
#: mid-sentence — but never so far back that most of the budget is wasted.
_CUT_SEARCH_FRACTION: Final[float] = 0.2


def _summary(record: FilingRecord) -> FilingSummary:
    return FilingSummary(
        accession=record.accession,
        form=record.form,
        filing_date=record.filing_date,
        period_of_report=record.report_date,
    )


def _matches_year(record: FilingRecord, year: int) -> bool:
    """Apply the year rule: period year for 10-K/10-Q, filing year for everything else."""
    if record.form in _PERIOD_FORMS and record.report_date is not None:
        return record.report_date.year == year
    return record.filing_date.year == year


def select_filing(
    subs: Submissions, args: SecFilingArgs
) -> tuple[FilingRecord, tuple[FilingSummary, ...]]:
    """Pick the filing the arguments mean, and list the alternatives it was chosen from.

    An exact ``accession`` wins over everything else. Otherwise candidates are the company's
    filings of exactly ``filing_type`` (so a ``10-K/A`` is a different form and is not returned for
    a ``10-K`` request), filtered by ``year`` when given, newest first.

    Raises:
        ara.errors.FilingNotFoundError: If nothing matches. The message lists the years that *do*
            have a filing of that form, because "no 10-K for 2012" is far more useful when it also
            says the earliest on record is 2018.
    """
    same_form = sorted(
        (rec for rec in subs.filings if rec.form == args.filing_type),
        key=lambda rec: (rec.filing_date, rec.accession),
        reverse=True,
    )
    if args.accession is not None:
        exact = next((rec for rec in subs.filings if rec.accession == args.accession), None)
        if exact is None:
            raise FilingNotFoundError(
                f"{subs.name} has no filing with accession {args.accession}",
                tool=TOOL_NAME,
                context={"accession": args.accession},
            )
        if exact.form != args.filing_type:
            raise FilingNotFoundError(
                f"accession {args.accession} is a {exact.form}, not a {args.filing_type}",
                tool=TOOL_NAME,
                context={"accession": args.accession, "form": exact.form},
            )
        return exact, tuple(_summary(rec) for rec in same_form if rec is not exact)[
            :_MAX_ALTERNATIVES
        ]

    candidates = (
        same_form
        if args.year is None
        else [rec for rec in same_form if _matches_year(rec, args.year)]
    )
    if not candidates:
        years = sorted(
            {
                (rec.report_date or rec.filing_date).year
                if rec.form in _PERIOD_FORMS
                else rec.filing_date.year
                for rec in same_form
            },
            reverse=True,
        )
        scope = f" for {args.year}" if args.year is not None else ""
        raise FilingNotFoundError(
            f"{subs.name} has no {args.filing_type}{scope} in SEC's filing index"
            + (f"; years with one: {years[:12]}" if years else "; it has none of that form"),
            tool=TOOL_NAME,
            context={"form": args.filing_type, "year": args.year},
        )
    return candidates[0], tuple(_summary(rec) for rec in candidates[1 : 1 + _MAX_ALTERNATIVES])


def resolve_statements(
    item8: SectionSpan, item15: SectionSpan | None
) -> tuple[SectionSpan, list[str]]:
    """Return the section that actually holds the financial statements, with a disclosure.

    Some filers (NVIDIA) answer Item 8 with a sentence pointing at Item 15 and print the statements
    there. Returning the sentence as "the financial statements" would be technically what Item 8
    says and practically useless, so the larger section is returned *and the substitution is
    disclosed*.
    """
    if (
        item15 is not None
        and item8.length < _POINTER_ITEM_CHARS
        and item15.length > 10 * item8.length
    ):
        return item15, [
            f"Item 8 is a {item8.length}-character pointer; the financial statements are printed "
            "under Item 15, which is what is returned here."
        ]
    return item8, []


def window_chunks(doc: ParsedDocument, span: SectionSpan) -> list[TextChunk]:
    """Cut a section into chunks of about :data:`CHUNK_CHARS`, always on block boundaries.

    A chunk is a run of whole paragraphs, so a quote never straddles a cut, and each chunk is a
    separately citable span. A single paragraph longer than the window becomes one oversized chunk
    rather than being split mid-sentence. Semantic chunking for the vector store is P15's job; this
    only has to make a long section pageable.
    """
    chunks: list[TextChunk] = []
    group: list[Block] = []
    size = 0

    def flush() -> None:
        if not group:
            return
        start, end = group[0].start, group[-1].end
        chunks.append(
            TextChunk(
                index=len(chunks),
                kind="section",
                title=span.title if not chunks else None,
                text=doc.text[start:end],
                char_span=(start, end),
            )
        )

    for index in range(span.first_block, span.end_block):
        block = doc.blocks[index]
        if group and size + len(block.text) + 1 > CHUNK_CHARS:
            flush()
            group, size = [], 0
        group.append(block)
        size += len(block.text) + 1
    flush()
    return chunks


def budget_section(
    span: SectionSpan,
    chunks: list[TextChunk],
    method: SplitMethod,
    max_chars: int,
    offset: int = 0,
) -> SectionPayload:
    """Return the chunks from ``offset`` that fit in ``max_chars``, and say what remains.

    Whole chunks are kept in order until the next one would overflow the budget. The first chunk
    from ``offset`` is always returned — cut near the budget at a paragraph break if it alone
    exceeds it — so a tiny budget never yields an empty page for a section that has content.
    ``next_chunk_offset`` tells the caller exactly where to resume, which is what makes a section
    too big for one response *reachable* rather than merely truncated.
    """
    kept: list[TextChunk] = []
    used = 0
    cut_first = False
    for chunk in chunks[offset:]:
        if used + len(chunk.text) <= max_chars:
            kept.append(chunk)
            used += len(chunk.text)
            continue
        if not kept:
            cut = _cut_point(chunk.text, max_chars)
            kept.append(
                chunk.model_copy(
                    update={
                        "text": chunk.text[:cut],
                        "char_span": (chunk.char_span[0], chunk.char_span[0] + cut),
                    }
                )
            )
            used += cut
            cut_first = True
        break
    consumed = min(offset + len(kept), len(chunks))
    remaining = len(chunks) - consumed
    return SectionPayload(
        key=span.key,
        title=span.title,
        item=span.item,
        char_span=(span.start, span.end),
        total_chars=sum(len(chunk.text) for chunk in chunks),
        returned_chars=used,
        truncated=remaining > 0 or cut_first,
        chunk_offset=offset,
        total_chunks=len(chunks),
        omitted_chunks=remaining,
        next_chunk_offset=consumed if remaining > 0 else None,
        split_method=method,
        chunks=tuple(kept),
    )


def _cut_point(text: str, limit: int) -> int:
    """Return where to cut ``text`` to fit ``limit``, preferring the last paragraph break."""
    floor = int(limit * (1 - _CUT_SEARCH_FRACTION))
    newline = text.rfind("\n", floor, limit)
    return newline if newline != -1 else limit
