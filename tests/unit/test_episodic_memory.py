"""Episodic memory (P20): round trip, rule-based lessons, ranking, compaction, planner functions."""

from __future__ import annotations

from pathlib import Path

import pytest

from ara.errors import MemoryStoreError
from ara.models.enums import EntityKind, QueryType
from ara.models.memory import QuerySignature
from memory.episodic import EpisodicStore
from memory.episodic_hints import (
    cosine,
    signature_from_profile,
    structural_similarity,
)
from memory.episodic_models import ANY_TYPE, NotableEvent, signature_text
from tests.unit.episodic_support import (
    episode,
    outcome,
    policy,
    profile,
    seed_transcript_guidance,
    store,
)
from tests.unit.memory_support import NOW, FakeClock, HashEmbedder
from tests.unit.test_episodic_memory_support import (
    _record,
    _runs,
    _two_types,
)


# ------------------------------------------------------------------ round trip
async def test_an_episode_round_trips_with_every_field() -> None:
    st = store()
    ep = episode(1, quality=81.5, outcomes=[outcome("financial_data_api", 3, failures=1)])
    await st.record_episode(ep)
    assert st.get_episode("ep_0001") == ep
    assert st.get_episode("ep_9999") is None
    assert st.count() == 1
    assert st.episodes("earnings") == [ep]
    assert st.episodes("risk") == []


async def test_recording_an_episode_twice_replaces_it_and_does_not_double_support() -> None:
    st = store()
    for n in range(1, 5):
        fail = n <= 3
        await st.record_episode(
            episode(n, outcomes=[outcome("financial_data_api", 2, failures=1 if fail else 0)])
        )
    first = st.lessons("earnings")
    await st.record_episode(
        episode(3, outcomes=[outcome("financial_data_api", 2, failures=1)])
    )  # a retried write
    assert st.count() == 4
    assert st.lessons("earnings") == first
    assert first[0].support_count == 3


async def test_the_store_persists_to_disk(tmp_path: Path) -> None:
    path = tmp_path / "episodic.sqlite"
    first = EpisodicStore(path, policy(), clock=FakeClock())
    await first.record_episode(episode(1))
    first.close()
    second = EpisodicStore(path, policy(), clock=FakeClock())
    assert second.get_episode("ep_0001") is not None
    second.close()


async def test_a_closed_store_raises_a_store_error() -> None:
    st = store()
    st.close()
    with pytest.raises(MemoryStoreError, match="read failed"):
        st.count()
    with pytest.raises(MemoryStoreError, match="write failed"):
        await st.record_episode(episode(1))


async def test_a_tool_that_failed_in_three_of_four_runs_is_marked_avoid_first() -> None:
    st = store()
    await _record(st, _runs(3, 4))
    (lesson,) = st.lessons("earnings")
    assert lesson.rule == "avoid_first"
    assert lesson.tool == "financial_data_api"
    assert lesson.support_count == 3
    assert lesson.episode_ids == ("ep_0001", "ep_0002", "ep_0003")
    assert lesson.facts["runs_using"] == 4
    assert lesson.facts["runs_failed"] == 3
    assert "3 of 4 earnings runs" in lesson.text
    assert not lesson.derived
    assert lesson.compacted_into is None


@pytest.mark.parametrize(
    ("failed", "total", "fires"),
    [(2, 4, True), (1, 3, False), (2, 2, False), (1, 4, False), (3, 3, True)],
)
async def test_the_failure_rate_and_run_count_thresholds(
    failed: int, total: int, fires: bool
) -> None:
    st = store()
    await _record(st, _runs(failed, total))
    assert bool(st.lessons("earnings")) is fires


async def test_a_fallback_or_a_breaker_trip_counts_as_the_primary_failing() -> None:
    st = store()
    for n in range(1, 4):
        await st.record_episode(
            episode(
                n,
                tools=("sec_filing_search",),
                outcomes=[outcome("sec_filing_search", 2, fallbacks=1)],
            )
        )
    assert [le.rule for le in st.lessons("earnings")] == ["avoid_first"]

    st2 = store()
    for n in range(1, 4):
        await st2.record_event(
            NotableEvent(
                session_id=f"ses_{n:04d}", tool="sec_filing_search", kind="breaker_trip", at=NOW
            )
        )
        await st2.record_episode(
            episode(n, tools=("sec_filing_search",), outcomes=[outcome("sec_filing_search", 2)])
        )
    (lesson,) = st2.lessons("earnings")
    assert lesson.rule == "avoid_first"
    assert lesson.support_count == 3


async def test_lessons_are_per_query_type() -> None:
    st = store()
    await _record(st, _runs(3, 4))
    assert st.lessons("risk") == []
    other = [
        episode(10 + n, qtype="risk", tools=("web_search",), outcomes=[outcome("web_search", 1)])
        for n in range(4)
    ]
    await _record(st, other)  # type: ignore[arg-type]
    assert {le.tool for le in st.lessons("earnings")} == {"financial_data_api"}
    assert st.lessons("risk") == []


# ------------------------------------------------------------------ lessons: prefer_early
async def test_a_tool_whose_runs_scored_higher_is_marked_prefer_early() -> None:
    st = store()
    await seed_transcript_guidance(st)
    lessons = {le.tool: le for le in st.lessons("earnings") if le.rule == "prefer_early"}
    assert set(lessons) == {"earnings_transcript"}
    le = lessons["earnings_transcript"]
    assert le.support_count == 4
    assert le.facts["runs_with"] == 4
    assert le.facts["runs_without"] == 2
    assert le.facts["mean_quality_with"] == pytest.approx(86.5)
    assert le.facts["mean_quality_without"] == pytest.approx(62.0)
    assert le.facts["mean_position"] == pytest.approx(3.0)
    assert "86.5" in le.text
    assert "62.0" in le.text
    assert "position 3.0" in le.text


@pytest.mark.parametrize(
    ("with_q", "without_q", "fires"),
    [(85.0, 75.0, True), (85.0, 75.1, False), (74.9, 40.0, False), (None, 40.0, False)],
)
async def test_the_quality_thresholds(with_q: float | None, without_q: float, fires: bool) -> None:
    st = store()
    for n in (1, 2):
        await st.record_episode(
            episode(n, tools=("a_tool", "earnings_transcript"), quality=with_q, outcomes=[])
        )
    await st.record_episode(episode(3, tools=("a_tool",), quality=without_q, outcomes=[]))
    got = [le for le in st.lessons("earnings") if le.tool == "earnings_transcript"]
    assert bool(got) is fires


async def test_a_tool_used_in_every_run_has_nothing_to_compare_against() -> None:
    st = store()
    for n in range(1, 5):
        await st.record_episode(
            episode(n, tools=("earnings_transcript",), quality=95.0, outcomes=[])
        )
    assert st.lessons("earnings") == []


# ------------------------------------------------------------------ lessons: raise_budget
async def test_a_type_whose_runs_keep_hitting_trouble_gets_a_budget_lesson() -> None:
    st = store()
    for n in range(1, 4):
        await st.record_episode(
            episode(
                n,
                qtype="full_report",
                tools=("a_tool", "b_tool"),
                outcomes=[
                    outcome("a_tool", 3, failures=1, fallbacks=1),
                    outcome("b_tool", 2, failures=1),
                ],
            )
        )
    (lesson,) = [le for le in st.lessons("full_report") if le.rule == "raise_budget"]
    assert lesson.tool is None
    assert lesson.facts["mean_trouble_calls"] == pytest.approx(3.0)
    await st.record_episode(
        episode(
            9, qtype="comparison", tools=("a_tool",), outcomes=[outcome("a_tool", 3, failures=1)]
        )
    )
    assert st.lessons("comparison") == []


# ------------------------------------------------------------------ hints and ranking
async def test_hints_come_back_ranked_with_support_and_recency() -> None:
    st = store()
    await seed_transcript_guidance(st)
    hints = await st.strategy_hints(profile(QueryType.EARNINGS))
    assert hints
    top = hints[0]
    assert top.action == "prefer_early"
    assert top.tool == "earnings_transcript"
    assert top.support_count == 4
    assert top.hint.support_count == 4
    assert top.hint.source_episode_ids
    assert not top.hint.derived
    assert top.recency_days == pytest.approx(1.0)  # age of the latest supporting run
    assert 0.0 < top.score <= 1.0
    assert [h.score for h in hints] == sorted((h.score for h in hints), reverse=True)


async def test_other_query_types_get_no_hints() -> None:
    st = store()
    await seed_transcript_guidance(st)
    assert await st.strategy_hints(profile(QueryType.RISK)) == []


async def test_support_recency_and_similarity_each_move_the_rank() -> None:
    clock = FakeClock()
    st = store(clock)
    # Lesson A: tool_a fails, 3 of 3 runs, long ago.  Lesson B: tool_b fails, 2 of 3 runs, recent.
    for n in range(1, 4):
        await st.record_episode(
            episode(
                n,
                tools=("tool_a", "tool_b"),
                outcomes=[
                    outcome("tool_a", 1, failures=1),
                    outcome("tool_b", 1, failures=1 if n <= 2 else 0),
                ],
                days_ago=400 + n,
            )
        )
    by_tool = {h.tool: h for h in await st.strategy_hints(profile(QueryType.EARNINGS))}
    assert by_tool["tool_a"].support_count == 3
    assert by_tool["tool_b"].support_count == 2
    # recency is the same for both here, so the better-supported lesson ranks first
    assert by_tool["tool_a"].score > by_tool["tool_b"].score
    clock.advance(days=365)
    older = {h.tool: h for h in await st.strategy_hints(profile(QueryType.EARNINGS))}
    assert older["tool_a"].score < by_tool["tool_a"].score  # recency decays
    assert older["tool_a"].recency_days == pytest.approx(by_tool["tool_a"].recency_days + 365)


async def test_a_request_unlike_the_supporting_runs_ranks_lower() -> None:
    st = store()
    for n in range(1, 4):
        await st.record_episode(
            episode(
                n,
                tools=("tool_a",),
                outcomes=[outcome("tool_a", 1, failures=1)],
                complexity=1,
                entities=1,
            )
        )
    similar = (await st.strategy_hints(profile(QueryType.EARNINGS, complexity=1, entities=1)))[0]
    unlike = (await st.strategy_hints(profile(QueryType.EARNINGS, complexity=5, entities=5)))[0]
    assert similar.similarity > unlike.similarity
    assert similar.score > unlike.score


async def test_top_k_limits_the_hints() -> None:
    st = store()
    await _record(st, _runs(3, 4, "tool_a"))
    for n in range(11, 15):
        await st.record_episode(
            episode(n, tools=("tool_b",), outcomes=[outcome("tool_b", 1, failures=1)])
        )
    all_hints = await st.strategy_hints(profile(QueryType.EARNINGS), top_k=10)
    assert len(all_hints) >= 2
    assert len(await st.strategy_hints(profile(QueryType.EARNINGS), top_k=1)) == 1


# ------------------------------------------------------------------ signatures and similarity
def test_the_signature_comes_from_the_profile() -> None:
    sig = signature_from_profile(profile(QueryType.COMPARISON, complexity=4, entities=3))
    assert sig.query_type == "comparison"
    assert sig.entity_count == 3
    assert sig.complexity == 4
    assert sig.entity_kinds == ("company",)
    assert not sig.has_time_window
    seg = signature_from_profile(profile(kind=EntityKind.SECTOR, entities=2))
    assert seg.entity_kinds == ("sector",)


def test_structural_similarity_is_one_for_equal_and_orders_by_closeness() -> None:
    a = QuerySignature(
        query_type="earnings", entity_kinds=("company",), entity_count=1, complexity=3
    )
    assert structural_similarity(a, a) == pytest.approx(1.0)
    near = a.model_copy(update={"complexity": 4})
    far = a.model_copy(update={"complexity": 1, "entity_count": 5, "has_time_window": True})
    other = a.model_copy(update={"query_type": "risk"})
    assert structural_similarity(a, near) > structural_similarity(a, far)
    assert structural_similarity(a, other) < structural_similarity(a, near)
    nokind = a.model_copy(update={"entity_kinds": ()})
    assert structural_similarity(nokind, nokind) == pytest.approx(1.0)


def test_cosine_edge_cases() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0
    assert cosine([1.0], [1.0, 0.0]) == 0.0


def test_signature_text_is_deterministic_and_order_free() -> None:
    a = QuerySignature(
        query_type="risk", entity_kinds=("sector", "company"), entity_count=2, complexity=2
    )
    b = a.model_copy(update={"entity_kinds": ("company", "sector")})
    assert signature_text(a) == signature_text(b)
    assert "with a time window" not in signature_text(a)


async def test_similar_episodes_filter_by_type_then_rank_by_similarity() -> None:
    emb = HashEmbedder()
    st = store(embedder=emb)
    await st.record_episode(episode(1, complexity=3, entities=1))
    await st.record_episode(episode(2, complexity=1, entities=5, window=True))
    await st.record_episode(episode(3, qtype="risk", complexity=3))
    sig = QuerySignature(
        query_type="earnings", entity_kinds=("company",), entity_count=1, complexity=3
    )
    found = await st.similar_episodes(sig, 5)
    assert [e.episode_id for e, _ in found] == ["ep_0001", "ep_0002"]
    assert found[0][1] > found[1][1]
    both = await st.similar_episodes(sig, 5, same_type_only=False)
    assert {e.episode_id for e, _ in both} == {"ep_0001", "ep_0002", "ep_0003"}
    assert (await st.similar_episodes(sig, 1))[0][0].episode_id == "ep_0001"


async def test_an_embedding_failure_degrades_to_structural_matching() -> None:
    emb = HashEmbedder()
    st = store(embedder=emb)
    emb.fail = True
    await st.record_episode(episode(1))  # stored without a vector
    sig = signature_from_profile(profile())
    found = await st.similar_episodes(sig)
    assert found
    assert found[0][1] == pytest.approx(structural_similarity(sig, found[0][0].query_signature))


async def test_vectors_from_another_embedder_are_not_compared() -> None:
    first = store(embedder=HashEmbedder(name="model/a"))
    await first.record_episode(episode(1))
    rows = first._episode_rows(None)
    assert rows[0][1] is not None
    other = HashEmbedder(name="model/b")
    first._embedder = other
    assert first._episode_rows(None)[0][1] is None


async def test_no_compaction_before_the_threshold() -> None:
    st = store(pol=policy(after_episodes=20))
    await _two_types(st)
    assert st.count() == 8
    assert st.lessons(ANY_TYPE) == []
    assert len(st.lessons()) == 2


async def test_at_the_threshold_the_same_rule_across_types_becomes_a_derived_lesson() -> None:
    st = store(pol=policy(after_episodes=8))
    await _two_types(st)
    (derived,) = st.lessons(ANY_TYPE)
    assert derived.derived
    assert derived.query_type == ANY_TYPE
    assert derived.rule == "avoid_first"
    assert derived.tool == "financial_data_api"
    assert derived.support_count == 6  # 3 + 3
    assert len(derived.episode_ids) == 6
    assert derived.facts["types"] == "earnings,risk"
    assert derived.facts["merged_lessons"] == 2
    assert "Across 2 query types" in derived.text
    originals = st.lessons(include_compacted=True)
    flagged = [o for o in originals if o.compacted_into == derived.lesson_id]
    assert len(flagged) == 2
    # compacted originals are no longer hints; the derived rule is, for any query type
    assert [le.lesson_id for le in st.lessons()] == [derived.lesson_id]
    hints = await st.strategy_hints(profile(QueryType.EARNINGS))
    assert [h.hint.derived for h in hints] == [True]
    assert [h.hint.support_count for h in hints] == [6]
    again = await st.strategy_hints(profile(QueryType.COMPARISON))
    assert len(again) == 1
