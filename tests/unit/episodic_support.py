"""Builders for the episodic-memory tests (P20). Synthetic traces live under ``tests/`` only."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta
from typing import Literal

from ara.models.enums import EntityKind, QueryType
from ara.models.memory import Episode, EpisodeOutcome, QuerySignature
from ara.models.planning import QueryProfile
from ara.models.primitives import EntityRef
from memory.episodic import EpisodicStore
from memory.episodic_policy import EpisodicPolicy, load_episodic_policy
from tests.unit.memory_support import NOW, FakeClock

Quality = float | None

#: Stores opened by a test; ``tests/unit/conftest.py`` closes them so no SQLite handle leaks.
OPEN_STORES: list[EpisodicStore] = []


def policy(**compaction: int) -> EpisodicPolicy:
    base = load_episodic_policy()
    if compaction:
        return base.model_copy(update={"compaction": base.compaction.model_copy(update=compaction)})
    return base


def store(
    clock: FakeClock | None = None, pol: EpisodicPolicy | None = None, **kw: object
) -> EpisodicStore:
    made = EpisodicStore(None, pol or policy(), clock=clock or FakeClock(), **kw)  # type: ignore[arg-type]
    OPEN_STORES.append(made)
    return made


def outcome(
    tool: str,
    calls: int = 1,
    *,
    failures: int = 0,
    fallbacks: int = 0,
) -> EpisodeOutcome:
    return EpisodeOutcome(
        tool=tool,
        calls=calls,
        successes=calls - failures - fallbacks,
        failures=failures,
        fallbacks_used=fallbacks,
    )


def episode(
    n: int,
    *,
    qtype: str = "earnings",
    tools: Sequence[str] = ("financial_data_api", "sec_filing_search"),
    quality: Quality = 70.0,
    outcomes: Sequence[EpisodeOutcome] | None = None,
    days_ago: float = 1.0,
    complexity: int = 3,
    entities: int = 1,
    window: bool = False,
    kinds: Sequence[str] = ("company",),
    session: str | None = None,
) -> Episode:
    return Episode(
        episode_id=f"ep_{n:04d}",
        session_id=session or f"ses_{n:04d}",
        query_signature=QuerySignature(
            query_type=qtype,
            entity_kinds=tuple(kinds),
            entity_count=entities,
            complexity=complexity,
            has_time_window=window,
        ),
        plan_summary=f"plan {n}",
        tool_sequence=tuple(tools),
        outcomes=tuple(outcomes if outcomes is not None else [outcome(t) for t in tools]),
        quality_score=quality,
        recorded_at=NOW - timedelta(days=days_ago),
    )


def profile(
    qtype: QueryType = QueryType.EARNINGS,
    *,
    complexity: int = 3,
    entities: int = 1,
    kind: EntityKind = EntityKind.COMPANY,
) -> QueryProfile:
    refs = tuple(
        EntityRef(name=f"Co {i}", kind=kind, ticker=f"T{i}" if kind is EntityKind.COMPANY else None)
        for i in range(entities)
    )
    return QueryProfile(query_type=qtype, complexity=complexity, entities=refs, ambiguity=0.0)


Rule = Literal["prefer_early", "avoid_first", "raise_budget"]


async def seed_transcript_guidance(st: EpisodicStore, qtype: str = "earnings") -> None:
    """Four runs that used the transcript and scored high; two that did not and scored low."""
    for n in range(1, 5):
        await st.record_episode(
            episode(
                n,
                qtype=qtype,
                tools=("financial_data_api", "sec_filing_search", "earnings_transcript"),
                quality=84.0 + n,
                days_ago=n,
            )
        )
    for n in range(5, 7):
        await st.record_episode(
            episode(
                n,
                qtype=qtype,
                tools=("financial_data_api", "sec_filing_search"),
                quality=62.0,
                days_ago=n,
            )
        )
