"""SEC-side readers for ``company_profile`` (T08): business description, officers, share count.

Each reader fetches through the shared :class:`~tools.sec_client.EdgarClient` (SEC pacing, caching
and the descriptive User-Agent are its job) and returns a small typed result or ``None`` - never a
guess. They are independent so the tool can run them concurrently and report each one's failure as a
source status instead of failing the profile.

* :func:`read_annual_report` - the latest 10-K: Item 1's opening (verbatim, with offsets) and,
  if the filing has one, its executive-officer table.
* :func:`read_proxy` - the latest DEF 14A's officer biographies. Called only when the 10-K gave no
  officer table (a proxy is a megabyte more to read, and the 10-K is the more authoritative list).
* :func:`read_cover_page_shares` - ``dei:EntityCommonStockSharesOutstanding`` from SEC XBRL, the
  independent share count against which FMP's is checked.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from tools.profile_officers import ParsedOfficers, parse_officer_table, parse_proxy_biographies
from tools.sec_client import EdgarClient
from tools.sec_html import ParsedDocument, html_to_document
from tools.sec_index import CompanyRef, FilingRecord, Submissions
from tools.sec_sections import locate_sections

__all__ = [
    "AnnualReport",
    "CoverPageShares",
    "ProxyStatement",
    "business_excerpt",
    "latest_filing",
    "read_annual_report",
    "read_cover_page_shares",
    "read_proxy",
]

_EXCERPT_MIN_LINE_WORDS: Final[int] = 20
_EXCERPT_TARGET: Final[int] = 900
_EXCERPT_MAX: Final[int] = 1500
_SENTENCE_END = re.compile("[.!?][\"'\u201d\u2019)]?(?=\\s|$)")


@dataclass(frozen=True, slots=True)
class AnnualReport:
    """What the latest 10-K gave."""

    record: FilingRecord
    url: str
    sha256: str
    description: str | None
    description_span: tuple[int, int] | None
    officers: ParsedOfficers | None


@dataclass(frozen=True, slots=True)
class ProxyStatement:
    """What the latest DEF 14A gave."""

    record: FilingRecord
    url: str
    officers: ParsedOfficers | None


@dataclass(frozen=True, slots=True)
class CoverPageShares:
    """The latest unambiguous cover-page share count."""

    value: int
    as_of: date
    accession: str
    url: str


def latest_filing(subs: Submissions, form: str) -> FilingRecord | None:
    """The most recently filed ``form`` (exact match, so amendments are not mistaken for it)."""
    matches = [f for f in subs.filings if f.form == form and f.primary_document]
    return max(matches, key=lambda f: f.filing_date, default=None)


def business_excerpt(
    doc: ParsedDocument, start: int, end: int
) -> tuple[str, tuple[int, int]] | None:
    """The opening of Item 1: first substantial paragraph(s), verbatim, cut at a sentence end.

    Headings ("PART I", "Item 1", "BUSINESS", "GENERAL") are skipped by requiring a line of 20+
    words to begin. Paragraphs are then taken until ~900 characters, never beyond 1,500.
    """
    section = doc.text[start:end]
    position = 0
    first: int | None = None
    for line in section.splitlines(keepends=True):
        if first is None and len(line.split()) >= _EXCERPT_MIN_LINE_WORDS:
            first = position
        position += len(line)
        if first is not None and position - first >= _EXCERPT_TARGET:
            break
    if first is None:
        return None
    window = section[first : first + _EXCERPT_MAX]
    cut = len(window)
    if len(section) - first > _EXCERPT_MAX:
        ends = [m.end() for m in _SENTENCE_END.finditer(window)]
        cut = max((e for e in ends if e >= _EXCERPT_TARGET // 2), default=len(window))
    text = window[:cut].strip()
    return text, (start + first, start + first + len(text))


async def _parse(text: str) -> ParsedDocument:
    return await asyncio.to_thread(html_to_document, text)


async def read_annual_report(
    client: EdgarClient, company: CompanyRef, subs: Submissions
) -> AnnualReport | None:
    """Read the latest 10-K, or return None if the company has filed none.

    Raises:
        ara.errors.ToolError: SEC refused or failed the download (classified by the client).
        ara.errors.DataQualityError: The document was over the size cap.
    """
    record = latest_filing(subs, "10-K")
    if record is None:
        return None
    url, text, raw = await client.fetch_filing(company.cik, record)
    doc = await _parse(text)
    spans = await asyncio.to_thread(locate_sections, doc, "10-K")
    business = next((s for s in spans if s.key == "business"), None)
    excerpt = business_excerpt(doc, business.start, business.end) if business else None
    return AnnualReport(
        record=record,
        url=url,
        sha256=hashlib.sha256(raw).hexdigest(),
        description=excerpt[0] if excerpt else None,
        description_span=excerpt[1] if excerpt else None,
        officers=parse_officer_table(doc.text),
    )


async def read_proxy(
    client: EdgarClient, company: CompanyRef, subs: Submissions
) -> ProxyStatement | None:
    """Read the latest DEF 14A's officer biographies, or None if the company has filed none."""
    record = latest_filing(subs, "DEF 14A")
    if record is None:
        return None
    url, text, _raw = await client.fetch_filing(company.cik, record)
    doc = await _parse(text)
    return ProxyStatement(record=record, url=url, officers=parse_proxy_biographies(doc.text))


async def read_cover_page_shares(
    client: EdgarClient, company: CompanyRef
) -> CoverPageShares | None:
    """The latest ``dei:EntityCommonStockSharesOutstanding``, or None if absent or ambiguous.

    A company with several share classes reports one value per class on the same date and the
    payload does not say which is which; summing them would be a guess, so those return None.
    """
    from ara.errors import FilingNotFoundError

    try:
        payload = await client.company_concept(
            company.cik, "EntityCommonStockSharesOutstanding", taxonomy="dei"
        )
    except FilingNotFoundError:
        return None
    return _latest_unambiguous(payload, company)


def _latest_unambiguous(payload: Mapping[str, Any], company: CompanyRef) -> CoverPageShares | None:
    rows = payload.get("units", {}).get("shares", [])
    dated: list[tuple[date, str, int, str]] = []
    for row in rows:
        try:
            dated.append(
                (
                    date.fromisoformat(str(row["end"])),
                    str(row.get("filed", "")),
                    int(row["val"]),
                    str(row["accn"]),
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    if not dated:
        return None
    latest_end = max(d[0] for d in dated)
    values = {d[2] for d in dated if d[0] == latest_end}
    if len(values) != 1:
        return None
    chosen = max((d for d in dated if d[0] == latest_end), key=lambda d: d[1])
    accession = chosen[3]
    url = (
        "https://data.sec.gov/api/xbrl/companyconcept/"
        f"CIK{int(company.cik):010d}/dei/EntityCommonStockSharesOutstanding.json"
    )
    return CoverPageShares(value=chosen[2], as_of=latest_end, accession=accession, url=url)
