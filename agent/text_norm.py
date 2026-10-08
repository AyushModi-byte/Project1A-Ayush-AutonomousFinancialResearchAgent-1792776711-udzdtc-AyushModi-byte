"""Small text normalisation shared by the query-analysis modules (P21)."""

from __future__ import annotations

__all__ = ["CURLY_APOSTROPHE", "straighten_apostrophes"]

#: U+2019, the typographic apostrophe word processors and phones insert. Built from its code point
#: so the source file holds no ambiguous character.
CURLY_APOSTROPHE = chr(0x2019)


def straighten_apostrophes(text: str) -> str:
    """Replace typographic apostrophes with the plain one, so "What's" matches "What's"."""
    return text.replace(CURLY_APOSTROPHE, "'")
