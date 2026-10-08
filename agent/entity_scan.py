"""Find entity mentions in a query without a model (P21; PRD §14).

This is what the heuristic fallback uses when no valid model reply is available, and what catches an
entity the model forgot to list. It is deliberately conservative: a mention is reported only when
the text is *exactly* a registrant's core name (or a configured alias), a cashtag / parenthesised
ticker present in the SEC table, or a phrase from the segment / sector / index catalogues. A fuzzy
match would put a wrong company in a financial report, which is worse than missing one that the
model then supplies.

Claimed in this order, longest phrase first, with no text claimed twice: segments, indices and
sectors, tickers, then company names. So ``Google Cloud`` is the *segment* Google Cloud and is not
also read as the company Google.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise

from agent.entity_resolver import TickerTable, core_tokens
from agent.query_config import QueryAnalysisConfig
from agent.text_norm import CURLY_APOSTROPHE, straighten_apostrophes
from ara.models.enums import EntityKind

__all__ = ["Mention", "find_mentions"]

_TOKEN = re.compile(rf"[A-Za-z0-9][A-Za-z0-9&'{CURLY_APOSTROPHE}\-]*")
_CASHTAG = re.compile(r"(?<![A-Za-z0-9])\$([A-Z]{1,5})\b")
_PAREN_TICKER = re.compile(r"\(([A-Z]{1,5})\)")
_GAP_OK = re.compile(r"^\s*&?\s*$")
_CONNECTORS = frozenset({"of", "and", "&", "the"})
_MAX_NAME_WORDS = 5


@dataclass(frozen=True, slots=True)
class Mention:
    """A piece of the query that names an entity."""

    surface: str
    start: int
    end: int
    kind: EntityKind
    name: str
    """Catalogue name for a segment / sector / index; the text itself for a company or ticker."""
    parent: str | None = None
    """For a segment, the alias of the company that reports it."""
    ticker: str | None = None
    """For a ticker mention, the symbol as written."""


def _overlaps(spans: list[tuple[int, int]], start: int, end: int) -> bool:
    """Return True when [start, end) intersects any claimed span."""
    return any(start < b and a < end for a, b in spans)


def _phrase_regex(term: str) -> re.Pattern[str]:
    """Return a whole-word, case-insensitive pattern for a catalogue phrase."""
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)


def _catalogue_mentions(
    text: str, config: QueryAnalysisConfig, claimed: list[tuple[int, int]]
) -> list[Mention]:
    """Claim segment, index and sector phrases, longest phrase first."""
    entries: list[tuple[str, EntityKind, str, str | None]] = []
    entries += [(t, EntityKind.SEGMENT, s.name, s.parent) for s in config.segments for t in s.terms]
    entries += [(t, EntityKind.INDEX, i.name, None) for i in config.indices for t in i.terms]
    entries += [(t, EntityKind.SECTOR, s.name, None) for s in config.sectors for t in s.terms]
    found: list[Mention] = []
    for term, kind, name, parent in sorted(entries, key=lambda e: -len(e[0])):
        for match in _phrase_regex(term).finditer(text):
            if _overlaps(claimed, match.start(), match.end()):
                continue
            claimed.append((match.start(), match.end()))
            found.append(Mention(match.group(), match.start(), match.end(), kind, name, parent))
    return found


def _ticker_mentions(
    text: str, table: TickerTable, stop: frozenset[str], claimed: list[tuple[int, int]]
) -> list[Mention]:
    """Claim ``$NVDA`` and ``(NVDA)`` when the symbol is a real ticker."""
    found: list[Mention] = []
    for pattern in (_CASHTAG, _PAREN_TICKER):
        for match in pattern.finditer(text):
            symbol = match.group(1)
            registrant = table.by_ticker(symbol)
            if registrant is None or symbol.lower() in stop:
                continue
            if _overlaps(claimed, match.start(), match.end()):
                continue
            claimed.append((match.start(), match.end()))
            found.append(
                Mention(
                    match.group(),
                    match.start(),
                    match.end(),
                    EntityKind.COMPANY,
                    registrant.name,
                    ticker=symbol,
                )
            )
    return found


def _company_mentions(
    text: str,
    table: TickerTable,
    stop: frozenset[str],
    claimed: list[tuple[int, int]],
) -> list[Mention]:
    """Scan capitalised word runs for exact registrant core names, longest run first."""
    lowercase_query = text == text.lower()
    tokens = [(m.group(), m.start(), m.end()) for m in _TOKEN.finditer(text)]
    found: list[Mention] = []
    i = 0
    while i < len(tokens):
        taken = 0
        for size in range(min(_MAX_NAME_WORDS, len(tokens) - i), 0, -1):
            window = tokens[i : i + size]
            start, end = window[0][1], window[-1][2]
            if _overlaps(claimed, start, end):
                continue
            if any(not _GAP_OK.match(text[a[2] : b[1]]) for a, b in pairwise(window)):
                continue
            if not lowercase_query and not _capitalised(window):
                continue
            tokens_core = core_tokens(text[start:end], table.suffixes)
            if all(word in stop for word in tokens_core):
                continue
            if size == 1 and len(tokens_core[0]) < 3:
                continue
            if table.has_core(tokens_core):
                claimed.append((start, end))
                found.append(
                    Mention(text[start:end], start, end, EntityKind.COMPANY, text[start:end])
                )
                taken = size
                break
        i += taken or 1
    return found


def _capitalised(window: list[tuple[str, int, int]]) -> bool:
    """Return True when the run starts and ends on a capitalised word (connectors may be lower)."""
    first, last = window[0][0], window[-1][0]
    if not (first[0].isupper() or first[0].isdigit()):
        return False
    if not (last[0].isupper() or last[0].isdigit()):
        return False
    return all(w[0].isupper() or w[0].isdigit() or w.lower() in _CONNECTORS for w, _, _ in window)


def find_mentions(text: str, config: QueryAnalysisConfig, table: TickerTable) -> list[Mention]:
    """Return every entity mention in ``text``, in order of appearance.

    Args:
        text: The raw query. A typographic apostrophe is treated as a plain one.
        config: Catalogues, aliases and stopwords.
        table: The SEC table that decides what counts as a company.
    """
    cleaned = straighten_apostrophes(text)
    stop = frozenset(config.name_stopwords)
    claimed: list[tuple[int, int]] = []
    mentions = _catalogue_mentions(cleaned, config, claimed)
    mentions += _ticker_mentions(cleaned, table, stop, claimed)
    mentions += _company_mentions(cleaned, table, stop, claimed)
    return sorted(mentions, key=lambda m: m.start)
