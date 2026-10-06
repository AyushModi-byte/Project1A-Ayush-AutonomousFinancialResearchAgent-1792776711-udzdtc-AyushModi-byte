"""Reading one segment's revenue and operating income out of a 10-K segment note (T09).

SEC's structured data (``companyfacts``) carries no segment-dimension values, so segment figures
come from the note's own table, as T01 returns it: text lines whose cells are separated by ``|``.
Two layouts occur in the filings this was written from (read 2026-10-06):

* **blocks** - a line naming the segment, then one row per metric under it: Microsoft
  ("Intelligent Cloud" / "Revenue | ... " / "Operating income | ..."), Amazon ("AWS" / "Net sales"),
  Tesla ("Automotive segment" / "Revenues").
* **rows** - a heading naming the metric, then one row per segment: Alphabet ("Revenues:" /
  "Google Cloud | 33,088 | ...").

The mapping (``config/peer_segments.yaml``) says which layout and which labels. Labels are matched
against the **whole** first cell (a trailing footnote marker such as ``(2)`` is ignored) so
"AWS" never matches "Total AWS costs". The year columns are read from the table's own header
line - never assumed
to run oldest-first - and the unit ("in millions") from the nearest mention before it. Anything not
found raises :class:`SegmentParseError` naming what was not found: a layout this does not understand
yields an explicit failure, not a guess (TD-068).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Final

from ara.errors import DataQualityError
from tools.peer_config import SegmentMember

__all__ = ["SegmentFigures", "SegmentParseError", "parse_segment"]

_YEAR = re.compile(r"^(?:19|20)\d{2}$")
_SCALE = re.compile(r"(?i)\bin\s+(millions|thousands|billions)\b")
_FOOTNOTE = re.compile(r"\s*\(\d+\)\s*$")
_FACTORS: Final[dict[str, Decimal]] = {
    "thousands": Decimal(1_000),
    "millions": Decimal(1_000_000),
    "billions": Decimal(1_000_000_000),
}
_DASHES: Final[frozenset[str]] = frozenset({"\u2014", "\u2013", "-"})
_BLOCK_WINDOW: Final[int] = 14
_SCALE_LOOKBACK: Final[int] = 2500


class SegmentParseError(DataQualityError):
    """The segment table could not be read; the message names what was not found."""


@dataclass(frozen=True, slots=True)
class SegmentFigures:
    """One segment's revenue and operating income by fiscal year, in base units."""

    years: tuple[int, ...]
    revenue: dict[int, Decimal | None]
    operating_income: dict[int, Decimal | None]
    scale_label: str
    in_dollars: bool
    char_span: tuple[int, int]

    @property
    def latest_year(self) -> int:
        """The most recent fiscal year in the table."""
        return max(self.years)


@dataclass(frozen=True, slots=True)
class _Line:
    start: int
    end: int
    cells: tuple[str, ...]


def _lines(text: str) -> list[_Line]:
    out: list[_Line] = []
    position = 0
    for raw in text.splitlines(keepends=True):
        cells = tuple(c.strip() for c in raw.split("|") if c.strip())
        out.append(_Line(position, position + len(raw.rstrip("\n")), cells))
        position += len(raw)
    return out


def _number(cell: str) -> Decimal | bool | None:
    """A table cell as a number; ``None`` for a dash; ``False`` if it is not a number at all."""
    cleaned = cell.replace(",", "").replace("$", "").strip()
    if cleaned in {"", *_DASHES}:
        return None if cell.strip() in _DASHES else False
    negative = cleaned.startswith("(") and cleaned.endswith(")")
    cleaned = cleaned.strip("()")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return False
    return -value if negative else value


def _label(line: _Line) -> str:
    return _FOOTNOTE.sub("", line.cells[0]).rstrip(":").strip().lower() if line.cells else ""


def _values(line: _Line) -> list[Decimal | None]:
    out: list[Decimal | None] = []
    for cell in line.cells[1:]:
        if cell == "$":
            continue
        parsed = _number(cell)
        if parsed is not False:
            out.append(parsed)  # type: ignore[arg-type]
    return out


def _year_header(lines: list[_Line], before: int) -> tuple[int, tuple[int, ...]] | None:
    """``(line index, years)`` of the nearest line of fiscal years above ``before``."""
    for index in range(before - 1, -1, -1):
        years = tuple(int(c) for c in lines[index].cells if _YEAR.match(c))
        if len(years) >= 2:
            return index, years
    return None


def _scale(text: str, header_start: int) -> str | None:
    found = _SCALE.findall(text[max(0, header_start - _SCALE_LOOKBACK) : header_start + 200])
    return found[-1].lower() if found else None


def _row(lines: list[_Line], first: int, last: int, label: str) -> int | None:
    wanted = label.lower().rstrip(":")
    for i in range(first, min(last, len(lines))):
        if not _values(lines[i]):
            return None  # a line with no numbers ends the block: the next one is another segment
        if _label(lines[i]) == wanted:
            return i
    return None


def parse_segment(note: str, member: SegmentMember) -> SegmentFigures:
    """Read the member's segment revenue and operating income from the note's text.

    Raises:
        SegmentParseError: The layout, a label, the year header or the unit was not found.
    """
    lines = _lines(note)
    revenue_at, income_at = (
        _find_blocks(lines, member) if member.layout == "blocks" else _find_rows(lines, member)
    )
    found = _year_header(lines, min(revenue_at, income_at))
    if found is None:
        raise SegmentParseError(
            f"{member.ticker}: no year header (a line of fiscal years) precedes the segment table"
        )
    header_at, header = found
    scale = _scale(note, lines[min(revenue_at, income_at)].start)
    if scale is None:
        raise SegmentParseError(
            f"{member.ticker}: the segment table does not say whether it is in thousands, millions "
            "or billions, so its numbers cannot be put in base units"
        )
    factor = _FACTORS[scale]

    def by_year(at: int) -> dict[int, Decimal | None]:
        row = _values(lines[at])
        if len(row) < len(header):
            raise SegmentParseError(
                f"{member.ticker}: {_label(lines[at])!r} has {len(row)} values for "
                f"{len(header)} years"
            )
        return {
            y: (v * factor if v is not None else None) for y, v in zip(header, row, strict=False)
        }

    return SegmentFigures(
        years=header,
        revenue=by_year(revenue_at),
        operating_income=by_year(income_at),
        scale_label=scale,
        # The dollar sign is printed on a table's first row and on totals, not on every row
        # (Alphabet's Google Cloud row has none), so look across the whole table region.
        in_dollars=any(
            "$" in c
            for line in lines[header_at : max(revenue_at, income_at) + 1]
            for c in line.cells
        ),
        char_span=(lines[min(revenue_at, income_at)].start, lines[max(revenue_at, income_at)].end),
    )


def _find_blocks(lines: list[_Line], member: SegmentMember) -> tuple[int, int]:
    title = member.label.lower()
    for i, line in enumerate(lines):
        # A block header names the segment and nothing else: no numbers, optionally "... segment".
        head = _FOOTNOTE.sub("", line.cells[0]).lower() if len(line.cells) == 1 else ""
        if head not in {title, f"{title} segment"}:
            continue
        revenue = _row(lines, i + 1, i + 1 + _BLOCK_WINDOW, member.revenue_label or "")
        income = _row(lines, i + 1, i + 1 + _BLOCK_WINDOW, member.operating_income_label or "")
        if revenue is not None and income is not None:
            return revenue, income
    raise SegmentParseError(
        f"{member.ticker}: no block headed {member.label!r} with {member.revenue_label!r} and "
        f"{member.operating_income_label!r} rows was found in the segment note"
    )


def _find_rows(lines: list[_Line], member: SegmentMember) -> tuple[int, int]:
    found: dict[str, int] = {}
    for key, heading in (
        ("revenue", member.revenue_heading),
        ("income", member.operating_income_heading),
    ):
        wanted = (heading or "").lower().rstrip(":")
        for i, line in enumerate(lines):
            if len(line.cells) == 1 and _label(line) == wanted:
                row = _row(lines, i + 1, i + 1 + _BLOCK_WINDOW, member.label)
                if row is not None:
                    found[key] = row
                    break
        else:
            raise SegmentParseError(
                f"{member.ticker}: no heading {heading!r} followed by a {member.label!r} row was "
                "found in the segment note"
            )
    return found["revenue"], found["income"]
