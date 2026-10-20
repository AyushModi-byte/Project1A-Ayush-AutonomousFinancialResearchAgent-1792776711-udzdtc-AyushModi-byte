"""Finding numbers in prose, with the precision and meaning they were written with.

One definition shared by the fact checker (``tools.fc_parse``: the figure a claim states) and the
context manager (``memory.context_summary``: the figures a summary must keep). ``$1.2 billion`` is
1 200 000 000 with a half-width of 50 000 000; ``12.5%`` is 12.5 and flagged as a percentage.

A *figure* is a number that is evidently a measurement: it carries a currency symbol, a percent
sign, a scale word, a thousands separator or a decimal point. A bare integer ("3 segments",
"FY2025", "2024") is a number but not a figure, because treating every year and count as a
financial fact would make "retain every figure" unsatisfiable and meaningless (TD-097).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

__all__ = ["NumberToken", "extract_figures", "extract_numbers", "split_sentences"]

_WORD_FACTOR: Final[dict[str, Decimal]] = {
    "trillion": Decimal(10**12),
    "billion": Decimal(10**9),
    "bn": Decimal(10**9),
    "b": Decimal(10**9),
    "million": Decimal(10**6),
    "mm": Decimal(10**6),
    "m": Decimal(10**6),
    "thousand": Decimal(10**3),
    "k": Decimal(10**3),
}
_NUMBER: Final = re.compile(
    r"(?P<num>\d{1,3}(?:,\d{3})+|\d+)(?:\.(?P<dec>\d+))?"
    r"(?:\s*(?P<word>trillion|billion|million|thousand|bn|mm|b|m|k|percent|per\s?cent)\b"
    r"|\s*(?P<pct>%))?",
    re.IGNORECASE,
)
_PERCENT_WORDS: Final = frozenset({"%", "percent", "per cent"})
_CURRENCY: Final = "$€£¥"
#: A sentence ends at . ! ? or a line break, but not inside a number ("1.2") or an abbreviation
#: followed by a lower-case letter.
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|\n+")


@dataclass(frozen=True, slots=True)
class NumberToken:
    """A number found in text, in base units.

    Args:
        base_value: The value with its scale word applied (``1.2 billion`` -> 1 200 000 000).
        halfwidth: Half of the last digit written, in base units: the precision of the number.
        is_percent: Written as a percentage (the value is then the percent, not a fraction).
        text: The matched text, e.g. ``$1.2 billion``.
        start: Offset of the match in the source text.
        is_figure: Evidently a measurement; see the module docstring.
    """

    base_value: Decimal
    halfwidth: Decimal
    is_percent: bool
    text: str = ""
    start: int = 0
    is_figure: bool = False


def extract_numbers(text: str) -> list[NumberToken]:
    """Return every number in ``text`` with the precision it was written to.

    ``$1.2 billion`` is 1 200 000 000 with a half-width of 50 000 000: the claim is only precise to
    the last digit it wrote, which is what lets the comparison accept a rounded figure.
    """
    tokens: list[NumberToken] = []
    for match in _NUMBER.finditer(text):
        word = (match.group("word") or ("%" if match.group("pct") else "")).lower()
        word = re.sub(r"\s+", " ", word)
        decimals = len(match.group("dec") or "")
        number = Decimal(match.group("num").replace(",", "") + "." + (match.group("dec") or "0"))
        is_percent = word in _PERCENT_WORDS
        factor = Decimal(1) if is_percent else _WORD_FACTOR.get(word, Decimal(1))
        before = text[match.start() - 1] if match.start() else ""
        after_currency = bool(before) and before in _CURRENCY  # "" is "in" every string
        glued = match.start() > 0 and (text[match.start() - 1].isalpha())
        figure = (
            after_currency or bool(word) or "," in match.group("num") or decimals > 0
        ) and not glued
        start = match.start() - 1 if after_currency else match.start()
        tokens.append(
            NumberToken(
                base_value=number * factor,
                halfwidth=Decimal(5) * Decimal(10) ** (-decimals - 1) * factor,
                is_percent=is_percent,
                text=text[start : match.end()].strip(),
                start=start,
                is_figure=figure,
            )
        )
    return tokens


def extract_figures(text: str) -> list[NumberToken]:
    """Return only the numbers of ``text`` that are measurements (see the module docstring)."""
    return [t for t in extract_numbers(text) if t.is_figure]


def split_sentences(text: str) -> list[str]:
    """Split ``text`` into sentences and lines, keeping each piece's own punctuation."""
    return [piece.strip() for piece in _SENTENCE_END.split(text) if piece and piece.strip()]
