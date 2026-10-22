"""Which companies memory holds records for, and how much (P48; PRD §24).

A request such as "based on the companies you've already researched" has no company in it: the
companies are the ones memory holds. :func:`held_companies` lists them with the record count and
the span of source dates, for scoping to a sector (:mod:`agent.sector_scope`).
"""

from __future__ import annotations

from datetime import datetime
from typing import NamedTuple

from ara.models.evidence import Evidence
from ara.models.memory import MemoryHit
from memory.semantic import SemanticMemory

__all__ = ["HeldCompany", "held_companies"]

_LIST_LIMIT = 20_000


class HeldCompany(NamedTuple):
    """One ticker memory holds records for."""

    ticker: str
    records: int
    newest: datetime
    oldest: datetime
    source_types: tuple[str, ...]
    seed_records: int = 0
    """How many of the records came from the seed corpus, not from a research run."""


class BriefResult(NamedTuple):
    """What the brief recalled."""

    evidence: tuple[Evidence, ...]
    hits: tuple[MemoryHit, ...]
    notes: tuple[str, ...]
    per_company: dict[str, int]


async def held_companies(memory: SemanticMemory) -> dict[str, HeldCompany]:
    """Return every ticker memory holds live records for, with the count and the source dates."""
    records = await memory.list_records(limit=_LIST_LIMIT)
    by_ticker: dict[str, list[tuple[datetime, str, bool]]] = {}
    for record in records:
        if not record.ticker:
            continue
        by_ticker.setdefault(record.ticker, []).append(
            (record.date, record.source_type.value, record.corpus == "seed")
        )
    return {
        ticker: HeldCompany(
            ticker=ticker,
            records=len(rows),
            newest=max(d for d, _, _ in rows),
            oldest=min(d for d, _, _ in rows),
            source_types=tuple(sorted({t for _, t, _ in rows})),
            seed_records=sum(1 for _, _, seeded in rows if seeded),
        )
        for ticker, rows in by_ticker.items()
    }
