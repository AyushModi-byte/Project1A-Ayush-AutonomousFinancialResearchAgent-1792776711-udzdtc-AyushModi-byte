"""Reading executive officers out of SEC filings (T08) - two layouts, honestly limited.

SEC has no structured officer list for a registrant, so officers come from prose and tables:

* **A 10-K's "Information about our Executive Officers"** - a ``Name | Age | Position`` table with
  an "as of <date>" sentence above it. Microsoft and NVIDIA publish it in Part I. Parsed by
  :func:`parse_officer_table`.
* **A DEF 14A (proxy statement)** - when a 10-K defers to the proxy, as Apple's does, the officers
  appear as biographies: ``<Name> <Title> | | Mr. <Surname>, <age>, ...``. Parsed by
  :func:`parse_proxy_biographies`, which needs the surname in the biography to split name from title
  (they are run together in the source), so an entry it cannot split is dropped, not guessed.

Both were written from real filings read on 2026-10-06 and are **tests of those two layouts, not of
all proxies**: a layout neither recognises yields ``None``/an empty list and the caller reports the
source as *unparsed*. That is the intended failure - an officer list built from a layout the parser
half-understood would be a fabricated one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

__all__ = ["OfficerRow", "ParsedOfficers", "parse_officer_table", "parse_proxy_biographies"]

_HEADING = re.compile(
    r"(?im)^[ \t]*(?:information about our |our )?executive officers(?: of the registrant)?"
    r"[ \t]*:?[ \t]*$"
)
_HEADER_ROW = re.compile(r"(?i)^\s*name\b.*\bage\b.*\b(?:position|title|office)")
_AS_OF = re.compile(r"(?i)\bas of\s+([A-Z][a-z]{2,8}\.? \d{1,2}, \d{4})")
_BIO = re.compile(
    r"(?m)^(?P<left>[^|\n]{5,200}?)[ \t]*\|[ \t]*\|[ \t]*(?:Mr|Ms|Mrs|Dr|Miss)\.[ \t]+"
    r"(?P<surname>[^,\n]{2,40}),[ \t]*(?P<age>\d{2}),"
)
_NEO_CEO = re.compile(
    r"Named Executive Officers\s+(?P<name>(?:[A-Z][\w.\u2019'-]*\s+){1,3}?)Chief Executive Officer"
)
_TITLE_WORDS = re.compile(
    r"(?i)\b(?:chief|president|officer|counsel|secretary|treasurer|controller|chair|vice|head|"
    r"general manager|principal)\b"
)
_TABLE_LOOKAHEAD: Final[int] = 900
_MIN_AGE, _MAX_AGE = 25, 95


@dataclass(frozen=True, slots=True)
class OfficerRow:
    """One officer as a filing prints them."""

    name: str
    title: str
    age: int | None
    char_span: tuple[int, int]


@dataclass(frozen=True, slots=True)
class ParsedOfficers:
    """The officers a filing lists, and the date it says they were officers."""

    officers: tuple[OfficerRow, ...]
    as_of: date | None
    method: str


def _clean(value: str) -> str:
    return " ".join(value.split())


def _parse_date(raw: str) -> date | None:
    cleaned = raw.replace(".", "")
    for fmt in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue
    return None


def parse_officer_table(text: str) -> ParsedOfficers | None:
    """Parse a ``Name | Age | Position`` table that follows an "Executive Officers" heading.

    Returns None when no such heading is followed, within a short distance, by a header row and at
    least one row of ``name | age | title``. The "as of" date is read from the sentence between the
    heading and the table; if there is none, ``as_of`` is None and the caller falls back to the
    filing date and says so.
    """
    for heading in _HEADING.finditer(text):
        window_start = heading.end()
        window = text[window_start : window_start + _TABLE_LOOKAHEAD]
        offset = 0
        header_at: int | None = None
        for line in window.splitlines(keepends=True):
            if _HEADER_ROW.match(line):
                header_at = offset + len(line)
                break
            offset += len(line)
        if header_at is None:
            continue
        rows = _read_rows(text, window_start + header_at)
        if rows:
            found = _AS_OF.search(window[:header_at])
            return ParsedOfficers(
                tuple(rows), _parse_date(found.group(1)) if found else None, "10k_table"
            )
    return None


def _read_rows(text: str, start: int) -> list[OfficerRow]:
    rows: list[OfficerRow] = []
    position = start
    for line in text[start:].splitlines(keepends=True):
        cells = [c.strip() for c in line.split("|") if c.strip()]
        span_start = position
        position += len(line)
        if len(cells) < 3 or not cells[1].isdigit():
            break
        age = int(cells[1])
        if not _MIN_AGE <= age <= _MAX_AGE or len(cells[0].split()) < 2:
            break
        rows.append(
            OfficerRow(
                _clean(cells[0]),
                _clean(" ".join(cells[2:])),
                age,
                (span_start, span_start + len(line.rstrip("\n"))),
            )
        )
    return rows


def parse_proxy_biographies(text: str) -> ParsedOfficers | None:
    """Parse ``<Name> <Title> | | Mr. <Surname>, <age>, ...`` officer biographies from a proxy.

    The name and title are run together before the ``| |``; the biography's own surname marks where
    the name ends. An entry is kept only if the surname occurs in the left part, the remainder reads
    like an officer title, the name is two or more words, and the age is plausible. Directors'
    biographies are excluded by the title test (a director's line has no officer title).
    """
    rows: list[OfficerRow] = []
    seen: set[str] = set()
    for match in _BIO.finditer(text):
        left = _clean(match.group("left"))
        surname = _clean(match.group("surname"))
        at = left.find(surname)
        if at <= 0:
            continue
        name = left[: at + len(surname)]
        title = left[at + len(surname) :].strip(" ,-")
        age = int(match.group("age"))
        if (
            len(name.split()) < 2
            or not title
            or not _TITLE_WORDS.search(title)
            or not _MIN_AGE <= age <= _MAX_AGE
            or name in seen
        ):
            continue
        seen.add(name)
        rows.append(OfficerRow(name, title, age, (match.start(), match.start() + len(left))))
    ceo = _NEO_CEO.search(text)
    if ceo is not None and _clean(ceo.group("name")) not in seen:
        # The CEO is usually a director, so the proxy gives no biography line for the CEO among the
        # officers; the named-executive-officer run ("... Named Executive Officers Tim Cook Chief
        # Executive Officer Kevan Parekh ...") is where the proxy names the CEO.
        rows.append(
            OfficerRow(
                _clean(ceo.group("name")), "Chief Executive Officer", None, (ceo.start(), ceo.end())
            )
        )
    return ParsedOfficers(tuple(rows), None, "proxy_biographies") if rows else None
