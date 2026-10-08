"""Hints change a plan's ordering (P20 acceptance), through the planner-facing interface.

``StubPlanner`` is the shape P23's planner will have: it takes a query profile and the candidate
tools for a step, asks episodic memory for strategy hints, and orders the candidates with
:func:`~memory.episodic_hints.order_candidates` and the budget with
:func:`~memory.episodic_hints.budget_multiplier`. Nothing here is a mock of the behaviour under
test: the store, the lesson rules and the ranking are the real ones, fed synthetic episodes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ara.models.enums import QueryType
from ara.models.planning import QueryProfile
from memory.episodic import EpisodicStore
from memory.episodic_hints import OrderedCandidates, budget_multiplier, order_candidates
from tests.unit.episodic_support import (
    episode,
    outcome,
    profile,
    seed_transcript_guidance,
    store,
)
from tests.unit.memory_support import HashEmbedder

CANDIDATES = ("financial_data_api", "sec_filing_search", "earnings_transcript", "news_sentiment")


@dataclass
class StubPlan:
    order: OrderedCandidates
    call_budget: int
    hint_texts: tuple[str, ...]


class StubPlanner:
    """The interface P23 will call: profile + candidates in, ordering + budget out."""

    def __init__(self, memory: EpisodicStore, base_budget: int = 20) -> None:
        self._memory = memory
        self._budget = base_budget

    async def plan(self, profile_: QueryProfile, candidates: Sequence[str]) -> StubPlan:
        hints = await self._memory.strategy_hints(profile_)
        ordering = order_candidates(candidates, hints)
        return StubPlan(
            order=ordering,
            call_budget=round(self._budget * budget_multiplier(hints, 1.5)),
            hint_texts=tuple(h.hint.text for h in hints),
        )


async def test_seeded_episodes_move_the_transcript_earlier() -> None:
    st = store()
    planner = StubPlanner(st)
    cold = await planner.plan(profile(QueryType.EARNINGS), CANDIDATES)
    assert cold.order.order == CANDIDATES  # no memory: the planner's own order stands
    assert cold.hint_texts == ()

    await seed_transcript_guidance(st)
    warm = await planner.plan(profile(QueryType.EARNINGS), CANDIDATES)

    assert warm.order.order.index("earnings_transcript") < cold.order.order.index(
        "earnings_transcript"
    )
    assert warm.order.order[0] == "earnings_transcript"
    assert warm.order.moved_earlier == ("earnings_transcript",)
    assert warm.order.applied_hint_ids
    assert any("earnings_transcript" in t and "86.5" in t for t in warm.hint_texts)
    # the other tools keep their relative order
    assert [t for t in warm.order.order if t != "earnings_transcript"] == [
        t for t in CANDIDATES if t != "earnings_transcript"
    ]


async def test_the_same_episodes_do_not_reorder_a_different_kind_of_request() -> None:
    st = store()
    await seed_transcript_guidance(st)
    plan = await StubPlanner(st).plan(profile(QueryType.RISK), CANDIDATES)
    assert plan.order.order == CANDIDATES


async def test_an_unreliable_source_is_asked_last_and_the_budget_is_raised() -> None:
    st = store()
    for n in range(1, 5):
        await st.record_episode(
            episode(
                n,
                qtype="full_report",
                tools=("financial_data_api", "sec_filing_search"),
                outcomes=[
                    outcome("financial_data_api", 3, failures=2, fallbacks=1),
                    outcome("sec_filing_search", 1),
                ],
                quality=None,
            )
        )
    plan = await StubPlanner(st, base_budget=20).plan(profile(QueryType.FULL_REPORT), CANDIDATES)
    assert plan.order.order[-1] == "financial_data_api"
    assert plan.order.moved_later == ("financial_data_api",)
    assert plan.call_budget == 30


async def test_hints_with_an_embedder_still_alter_the_plan() -> None:
    st = store(embedder=HashEmbedder())
    await seed_transcript_guidance(st)
    plan = await StubPlanner(st).plan(profile(QueryType.EARNINGS), CANDIDATES)
    assert plan.order.order[0] == "earnings_transcript"
