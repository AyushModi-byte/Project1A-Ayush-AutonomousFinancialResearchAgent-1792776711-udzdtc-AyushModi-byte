"""Historical-context disambiguation from verified facts only (P22; PRD §15, Error Audit E3).

"Bank stress tests in 2009" and "in 2007" are different questions, because the programmes that
exist depend on the year. The source document's own worked example of this got the dates wrong (E3:
it put SCAP in 2007 and after Dodd-Frank), so this hook is built so that it **cannot** repeat the
mistake: it speaks only about facts in ``config/reference_facts.yaml``, each with a source that was
opened and read, and for a year those facts do not cover it says so instead of filling the gap.
It never names a programme that is not in a fact.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.disambig_config import ReferenceFact, ReferenceFacts
from agent.text_norm import straighten_apostrophes

__all__ = ["HistoricalContext", "historical_context"]

_YEAR = re.compile(r"(?<![\d$.,])\b(19[5-9]\d|20[0-4]\d)\b(?![\d%])")


@dataclass(frozen=True, slots=True)
class HistoricalContext:
    """What the verified facts say about the year a query names."""

    year: int
    fact_ids: tuple[str, ...]
    statements: tuple[str, ...] = field(default=())
    """Sentences for the report, each ending with its source."""
    unverified: str | None = None
    """Set when the year precedes every fact that covers the topic."""


def _relation(year: int, fact: ReferenceFact) -> str:
    """Say how the query's year sits against a dated event."""
    if year < fact.event_date.year:
        return f"the query's year ({year}) is before this event"
    if year == fact.event_date.year:
        return f"the query's year ({year}) is the year of this event"
    return f"the query's year ({year}) is after this event"


def historical_context(query: str, facts: ReferenceFacts) -> HistoricalContext | None:
    """Return the verified context for a query that names a topic and a year, else None.

    Args:
        query: The raw request.
        facts: The verified fact set.
    """
    text = straighten_apostrophes(query.lower())
    years = [int(y) for y in _YEAR.findall(text)]
    if not years:
        return None
    year = years[0]
    relevant = [f for f in facts.facts if any(k in text for k in f.keywords)]
    if not relevant:
        return None
    statements = tuple(
        f"{f.statement} ({_relation(year, f)}; source: {f.source_url})." for f in relevant
    )
    earliest = min(f.event_date.year for f in relevant)
    unverified = (
        f"No verified fact covers {year}: the earliest event on record is from {earliest}. "
        "Nothing is asserted about earlier programmes."
        if year < earliest
        else None
    )
    return HistoricalContext(
        year=year,
        fact_ids=tuple(f.id for f in relevant),
        statements=statements,
        unverified=unverified,
    )
