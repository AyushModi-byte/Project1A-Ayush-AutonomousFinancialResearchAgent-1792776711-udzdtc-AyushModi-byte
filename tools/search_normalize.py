"""Normalisation shared by every ``web_search`` provider (T02): one shape, one dedupe, one tiering.

Raw hits from any adapter become :class:`~tools.search_models.SearchResult` here, in a fixed order
of operations so that the dropped-result counts add up and nothing disappears silently:

1. **Canonicalise** the URL; a hit with no usable ``http(s)`` address cannot be cited and is dropped
   (``no_usable_url``).
2. **De-duplicate** on the canonical URL. The first provider (in the caller's order) keeps the hit;
   later ones are recorded as ``also_from`` on it (``duplicate``).
3. **Date**: parse the provider's date string. With a ``date_range`` a result is kept only if its
   date is known *and* inside the range; an undated result is dropped (``undated``) because keeping
   it would let an out-of-range page through on a technicality, and one outside the range is
   dropped (``out_of_range``). Without a range, an unusable date just leaves ``published_at`` empty.
4. **Tier** the publisher and **trim** the snippet.

:func:`broaden_query` is the one-shot retry for an empty search: a small, auditable table of finance
synonyms, never a model call and never a guess at what the user "really" meant.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from tools.search_models import DateRange, SearchProvider, SearchResult
from tools.search_providers import RawHit
from tools.search_tiers import PublisherTiering
from tools.search_urls import (
    canonicalize_url,
    host_of,
    in_range,
    parse_published_at,
    trim_snippet,
)

__all__ = ["SYNONYMS", "NormalizedResults", "broaden_query", "normalize_hits"]

#: Finance vocabulary a search engine may not treat as interchangeable. One substitution per term.
SYNONYMS: Final[dict[str, str]] = {
    "earnings": "quarterly results",
    "revenue": "sales",
    "revenues": "sales",
    "profit": "net income",
    "profits": "net income",
    "guidance": "outlook",
    "buyback": "share repurchase",
    "buybacks": "share repurchases",
    "ceo": "chief executive",
    "cfo": "chief financial officer",
    "lawsuit": "litigation",
    "layoffs": "job cuts",
    "recall": "safety recall",
    "recalls": "safety recalls",
    "acquisition": "acquires",
    "merger": "merges",
    "ipo": "initial public offering",
    "dividend": "dividend payout",
}
_OPERATORS = re.compile(r"""["“”]|\b(?:AND|OR|NOT)\b|\b(?:site|intitle|inurl|filetype):\S+""")
_WORD = re.compile(r"[A-Za-z0-9$%.'-]+")


@dataclass(slots=True)
class _Entry:
    """A kept hit awaiting ranking."""

    hit: RawHit
    provider: SearchProvider
    canonical: str
    published: datetime | None
    also_from: list[SearchProvider] = field(default_factory=list)


class NormalizedResults:
    """Normalised results plus the accounting of what was dropped."""

    def __init__(self, results: tuple[SearchResult, ...], dropped: dict[str, int]) -> None:
        self.results = results
        self.dropped = dropped


def normalize_hits(
    batches: Sequence[tuple[SearchProvider, Iterable[RawHit]]],
    *,
    tiering: PublisherTiering,
    retrieved_at: datetime,
    date_range: DateRange | None,
    limit: int,
) -> NormalizedResults:
    """Turn provider batches (in preference order) into de-duplicated, tiered results.

    Args:
        batches: ``(provider, hits)`` in the caller's provider order.
        tiering: Publisher → tier mapping.
        retrieved_at: Stamped on every result (the call's clock reading, injected).
        date_range: Publication window; ``None`` for no date filter.
        limit: Maximum results returned. Dropped counts cover the *whole* input, so a result cut by
            this limit is not counted as dropped - it was valid, only surplus.
    """
    dropped: dict[str, int] = {}

    def drop(reason: str) -> None:
        dropped[reason] = dropped.get(reason, 0) + 1

    seen: dict[str, int] = {}
    kept: list[_Entry] = []
    for provider, hits in batches:
        for hit in hits:
            try:
                canonical = canonicalize_url(hit.url)
            except ValueError:
                drop("no_usable_url")
                continue
            if canonical in seen:
                earlier = kept[seen[canonical]]
                if provider != earlier.provider and provider not in earlier.also_from:
                    earlier.also_from.append(provider)
                drop("duplicate")
                continue
            published, _note = parse_published_at(hit.published, now=retrieved_at)
            if date_range is not None:
                if published is None:
                    drop("undated")
                    continue
                if not in_range(published, date_range.start, date_range.end):
                    drop("out_of_range")
                    continue
            seen[canonical] = len(kept)
            kept.append(_Entry(hit, provider, canonical, published))

    results = tuple(
        _build(rank, row, tiering, retrieved_at) for rank, row in enumerate(kept[:limit], start=1)
    )
    return NormalizedResults(results, dropped)


def _build(
    rank: int, entry: _Entry, tiering: PublisherTiering, retrieved_at: datetime
) -> SearchResult:
    host = host_of(entry.canonical)
    decision = tiering.tier_for(host)
    return SearchResult(
        rank=rank,
        title=" ".join(entry.hit.title.split()) or host,
        url=entry.hit.url.strip(),
        canonical_url=entry.canonical,
        publisher=host,
        tier=decision.tier,
        tier_basis=decision.basis,
        snippet=trim_snippet(entry.hit.snippet),
        published_at=entry.published,
        retrieved_at=retrieved_at,
        provider=entry.provider,
        also_from=tuple(entry.also_from),
        score=entry.hit.score,
    )


def broaden_query(query: str) -> str | None:
    """Return a broader form of ``query``, or ``None`` when no broadening rule applies.

    Rule 1: replace each finance term that has an entry in :data:`SYNONYMS` with its synonym.
    Rule 2 (only if rule 1 changed nothing): strip quotes, boolean operators and ``site:``-style
    filters, which are the usual reason an over-specified query finds nothing.
    Returns ``None`` when neither rule changes the text, so the caller reports an honest empty
    result instead of retrying the identical query.
    """
    lowered = query.lower()

    def swap(match: re.Match[str]) -> str:
        word = match.group(0)
        synonym = SYNONYMS.get(word.lower())
        # A query that already says "safety recall" must not become "safety safety recall".
        return word if synonym is None or synonym in lowered else synonym

    substituted = _WORD.sub(swap, query)
    if substituted != query:
        return " ".join(substituted.split())
    stripped = " ".join(_OPERATORS.sub(" ", query).split())
    return stripped if stripped and stripped != query else None
