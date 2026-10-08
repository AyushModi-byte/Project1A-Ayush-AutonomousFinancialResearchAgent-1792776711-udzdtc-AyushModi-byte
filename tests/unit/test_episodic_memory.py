"""Episodic memory (P20): round trip, rule-based lessons, ranking, compaction, planner functions."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from ara.errors import ConfigError, MemoryStoreError
from ara.models.enums import AttemptOutcome, EntityKind, QueryType, ToolStatus
from ara.models.evidence import AttemptRecord, ToolCallRecord, ToolResult
from ara.models.memory import QuerySignature
from memory.episodic import EpisodicStore
from memory.episodic_hints import (
    budget_multiplier,
    cosine,
    order_candidates,
    signature_from_profile,
    structural_similarity,
)
from memory.episodic_lessons import generalise, lesson_id
from memory.episodic_models import ANY_TYPE, NotableEvent, signature_text
from memory.episodic_policy import load_episodic_policy
from memory.episodic_trace import events_from_calls, outcomes_from_calls, tool_sequence
from tests.unit.episodic_support import (
    episode,
    outcome,
    policy,
    profile,
    seed_transcript_guidance,
    store,
)
from tests.unit.memory_support import NOW, FakeClock, HashEmbedder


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


# ------------------------------------------------------------------ lessons: avoid_first
def _runs(failed: int, total: int, tool: str = "financial_data_api") -> list[object]:
    return [
        episode(n, outcomes=[outcome(tool, 2, failures=1 if n <= failed else 0)], tools=(tool,))
        for n in range(1, total + 1)
    ]


async def _record(st: EpisodicStore, eps: list[object]) -> None:
    for ep in eps:
        await st.record_episode(ep)  # type: ignore[arg-type]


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


# ------------------------------------------------------------------ compaction
async def _two_types(st: EpisodicStore) -> None:
    n = 0
    for qtype in ("earnings", "risk"):
        for i in range(4):
            n += 1
            await st.record_episode(
                episode(
                    n,
                    qtype=qtype,
                    days_ago=1 if qtype == "earnings" else 10,
                    tools=("financial_data_api",),
                    outcomes=[outcome("financial_data_api", 2, failures=1 if i < 3 else 0)],
                )
            )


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


async def test_compaction_is_idempotent_and_keeps_every_episode() -> None:
    st = store(pol=policy(after_episodes=8))
    await _two_types(st)
    before = (st.lessons(include_compacted=True), st.count())
    await st.record_episode(
        episode(
            8,
            qtype="risk",
            tools=("financial_data_api",),
            outcomes=[outcome("financial_data_api", 2)],
        )
    )
    after = (st.lessons(include_compacted=True), st.count())
    assert after[0] == before[0]
    assert after[1] == before[1]  # episode 8 existed and was replaced, not added


def test_generalise_needs_enough_distinct_types() -> None:
    from memory.episodic_lessons import extract_lessons

    eps = [episode(n, tools=("t",), outcomes=[outcome("t", 1, failures=1)]) for n in range(1, 5)]
    one_type = extract_lessons(eps, "earnings", {}, policy().lessons)
    assert one_type
    assert generalise(one_type, policy().compaction) == []
    assert (
        generalise(one_type + generalise(one_type, policy().compaction), policy().compaction) == []
    )


def test_lesson_ids_are_stable_and_distinct() -> None:
    assert lesson_id("avoid_first", "a", "x") == lesson_id("avoid_first", "a", "x")
    assert lesson_id("avoid_first", "a", "x") != lesson_id("avoid_first", "b", "x")
    assert len(lesson_id("raise_budget", None, "*")) <= 40


# ------------------------------------------------------------------ planner-facing functions
async def test_order_candidates_moves_preferred_earlier_and_avoided_later() -> None:
    st = store()
    await seed_transcript_guidance(st)
    for n in range(20, 28):
        await st.record_episode(
            episode(
                n,
                tools=("financial_data_api",),
                quality=70.0,
                outcomes=[outcome("financial_data_api", 2, failures=1)],
            )
        )
    hints = await st.strategy_hints(profile(QueryType.EARNINGS))
    candidates = ["financial_data_api", "sec_filing_search", "earnings_transcript", "web_search"]
    result = order_candidates(candidates, hints)
    assert result.order == (
        "earnings_transcript",
        "sec_filing_search",
        "web_search",
        "financial_data_api",
    )
    assert result.moved_earlier == ("earnings_transcript",)
    assert result.moved_later == ("financial_data_api",)
    assert len(result.applied_hint_ids) == 2
    assert order_candidates(candidates, []).order == tuple(candidates)
    assert order_candidates(["web_search"], hints).order == ("web_search",)


async def test_a_tool_with_both_hints_is_demoted() -> None:
    st = store()
    for n in range(1, 4):
        await st.record_episode(
            episode(
                n,
                tools=("t_x", "t_y"),
                quality=90.0,
                outcomes=[outcome("t_x", 2, failures=1), outcome("t_y", 1)],
            )
        )
    await st.record_episode(episode(9, tools=("t_y",), quality=50.0, outcomes=[outcome("t_y", 1)]))
    hints = await st.strategy_hints(profile(QueryType.EARNINGS))
    actions = {(h.tool, h.action) for h in hints}
    assert ("t_x", "prefer_early") in actions
    assert ("t_x", "avoid_first") in actions
    assert order_candidates(["t_x", "t_z"], hints).order == ("t_z", "t_x")


async def test_budget_multiplier_only_when_a_hint_asks() -> None:
    st = store()
    for n in range(1, 4):
        await st.record_episode(
            episode(
                n,
                qtype="full_report",
                tools=("a",),
                outcomes=[outcome("a", 5, failures=2, fallbacks=1)],
            )
        )
    hints = await st.strategy_hints(profile(QueryType.FULL_REPORT))
    assert budget_multiplier(hints, 1.5) == 1.5
    assert budget_multiplier([h for h in hints if h.action != "raise_budget"], 1.5) == 1.0


# ------------------------------------------------------------------ trace helpers
def _call(
    tool: str,
    status: ToolStatus,
    minute: int,
    attempts: tuple[AttemptRecord, ...] = (),
    served_by: str | None = None,
) -> ToolCallRecord:
    result = ToolResult(
        tool=tool,
        status=status,
        data={"x": 1} if status is not ToolStatus.ERROR else {},
        provenance=(),
        error="boom" if status is ToolStatus.ERROR else None,
        attempts=attempts,
        confidence_penalty=0.1 if status is ToolStatus.FALLBACK else 0.0,
        served_by=served_by,
    )
    return ToolCallRecord(
        call_id=f"call_{minute}",
        tool=tool,
        args_fingerprint="a" * 12,
        reason="test",
        result=result,
        started_at=datetime(2026, 10, 7, 9, minute, tzinfo=UTC),
    )


def test_outcomes_and_events_come_from_the_trace() -> None:
    calls = [
        _call("sec_filing_search", ToolStatus.OK, 3),
        _call("financial_data_api", ToolStatus.FALLBACK, 1, served_by="sec_xbrl"),
        _call(
            "financial_data_api",
            ToolStatus.ERROR,
            2,
            attempts=(
                AttemptRecord(
                    attempt=1,
                    tool="financial_data_api",
                    outcome=AttemptOutcome.CIRCUIT_OPEN,
                    error_class="transient",
                ),
            ),
        ),
        _call("financial_data_api", ToolStatus.PARTIAL, 4),
        _call(
            "web_search",
            ToolStatus.ERROR,
            5,
            attempts=(
                AttemptRecord(
                    attempt=1,
                    tool="web_search",
                    outcome=AttemptOutcome.BUDGET_EXHAUSTED,
                    error_class="budget",
                ),
            ),
        ),
    ]
    assert tool_sequence(calls) == ("financial_data_api", "sec_filing_search", "web_search")
    got = {o.tool: o for o in outcomes_from_calls(calls)}
    fd = got["financial_data_api"]
    assert (fd.calls, fd.successes, fd.failures, fd.fallbacks_used) == (3, 1, 1, 1)
    events = events_from_calls("ses_x", calls)
    assert [(e.tool, e.kind) for e in events] == [
        ("financial_data_api", "fallback_success"),
        ("financial_data_api", "breaker_trip"),
        ("web_search", "budget_exhausted"),
    ]


async def test_record_calls_persists_the_events_and_they_feed_the_lessons() -> None:
    st = store()
    trip = (
        AttemptRecord(
            attempt=1,
            tool="sec_filing_search",
            outcome=AttemptOutcome.CIRCUIT_OPEN,
            error_class="transient",
        ),
    )
    for n in range(1, 4):
        sid = f"ses_{n:04d}"
        saved = await st.record_calls(
            sid, [_call("sec_filing_search", ToolStatus.OK, 1, attempts=trip)]
        )
        assert [e.kind for e in saved] == ["breaker_trip"]
        await st.record_episode(
            episode(n, tools=("sec_filing_search",), outcomes=[outcome("sec_filing_search", 1)])
        )
    assert len(st.events()) == 3
    assert len(st.events("ses_0002")) == 1
    await st.record_calls("ses_0002", [_call("sec_filing_search", ToolStatus.OK, 1, attempts=trip)])
    assert len(st.events()) == 3  # the same event is not stored twice
    assert [le.rule for le in st.lessons("earnings")] == ["avoid_first"]


# ------------------------------------------------------------------ policy
def test_the_shipped_policy_loads() -> None:
    p = load_episodic_policy()
    assert p.ranking.weights["support"] == 0.4
    assert p.compaction.after_episodes == 20


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        (
            "weights: { support: 0.4, similarity: 0.4, recency: 0.2 }",
            "weights: { support: 0.5, similarity: 0.4, recency: 0.2 }",
            "sum to 1",
        ),
        (
            "weights: { support: 0.4, similarity: 0.4, recency: 0.2 }",
            "weights: { support: 0.4, similarity: 0.6 }",
            "exactly",
        ),
        ("unreliable_rate: 0.5", "unreliable_rate: 0", "unreliable_rate"),
        ("budget_multiplier: 1.5", "budget_multiplier: 0.5", "budget"),
    ],
)
def test_a_bad_policy_fails_at_load(tmp_path: Path, old: str, new: str, match: str) -> None:
    from ara.config import project_root

    text = (project_root() / "config" / "episodic.yaml").read_text(encoding="utf-8")
    assert old in text
    (tmp_path / "episodic.yaml").write_text(text.replace(old, new, 1), encoding="utf-8")
    with pytest.raises(ConfigError, match=match):
        load_episodic_policy(tmp_path)


def test_a_missing_or_malformed_policy_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_episodic_policy(tmp_path)
    (tmp_path / "episodic.yaml").write_text("- x", encoding="utf-8")
    with pytest.raises(ConfigError, match="mapping"):
        load_episodic_policy(tmp_path)


def test_lesson_validation_rejects_inconsistent_lessons() -> None:
    from memory.episodic_models import Lesson

    base = {
        "lesson_id": "L-abc",
        "rule": "avoid_first",
        "tool": "t",
        "query_type": "earnings",
        "text": "x",
        "support_count": 1,
        "episode_ids": ("ep_1",),
        "last_episode_at": NOW,
    }
    Lesson.model_validate(base)
    for bad in (
        {**base, "tool": None},
        {**base, "support_count": 3},
        {**base, "derived": True},
        {**base, "query_type": "*"},
    ):
        with pytest.raises(ValueError, match=r"tool|support|derived"):
            Lesson.model_validate(bad)
    naive = {**base, "last_episode_at": datetime(2026, 1, 1)}
    with pytest.raises(ValueError, match="timezone"):
        Lesson.model_validate(naive)
    assert Lesson.model_validate(base).as_hint().support_count == 1


async def test_all_episodes_can_be_listed_oldest_first() -> None:
    st = store()
    await st.record_episode(episode(2, days_ago=1))
    await st.record_episode(episode(1, qtype="risk", days_ago=5))
    assert [e.episode_id for e in st.episodes()] == ["ep_0001", "ep_0002"]


def test_no_runs_of_a_type_give_no_lessons() -> None:
    from memory.episodic_lessons import extract_lessons

    assert extract_lessons([episode(1)], "risk", {}, policy().lessons) == []
    assert extract_lessons([], "earnings", {}, policy().lessons) == []


async def test_a_hint_whose_supporting_episode_is_gone_still_ranks_with_zero_similarity() -> None:
    from memory.episodic_hints import rank_lessons

    st = store()
    await seed_transcript_guidance(st)
    lessons = st.lessons("earnings")
    ranked = rank_lessons(
        lessons,
        signature_from_profile(profile()),
        None,
        {},
        NOW,
        policy().ranking,
    )
    assert ranked
    assert all(h.similarity == 0.0 for h in ranked)


async def test_the_budget_rule_fires_exactly_at_the_threshold() -> None:
    def run(n: int, trouble: int) -> object:
        return episode(
            n, qtype="full_report", tools=("a",), outcomes=[outcome("a", 4, failures=trouble)]
        )

    at = store()
    for n in range(1, 4):
        await at.record_episode(run(n, 2))  # type: ignore[arg-type]
    assert "raise_budget" in [le.rule for le in at.lessons("full_report")]
    below = store()
    for n in range(1, 4):
        await below.record_episode(run(n, 2 if n < 3 else 1))  # type: ignore[arg-type]
    assert "raise_budget" not in [le.rule for le in below.lessons("full_report")]


async def test_a_derived_lesson_is_as_recent_as_its_newest_member() -> None:
    st = store(pol=policy(after_episodes=8))
    await _two_types(st)
    (derived,) = st.lessons(ANY_TYPE)
    members = st.lessons(include_compacted=True)
    newest = max(m.last_episode_at for m in members if not m.derived)
    assert derived.last_episode_at == newest


def test_generalise_never_merges_an_already_derived_lesson() -> None:
    from memory.episodic_lessons import extract_lessons

    eps = [episode(n, tools=("t",), outcomes=[outcome("t", 1, failures=1)]) for n in range(1, 5)]
    per_type = extract_lessons(eps, "earnings", {}, policy().lessons)
    derived = per_type[0].model_copy(
        update={"derived": True, "query_type": ANY_TYPE, "lesson_id": "L-derived"}
    )
    assert generalise([*per_type, derived], policy().compaction) == []


async def test_a_lesson_is_released_when_the_pattern_it_was_merged_for_ends() -> None:
    st = store(pol=policy(after_episodes=8))
    await _two_types(st)
    assert st.lessons(ANY_TYPE)
    assert len(st.lessons()) == 1  # both originals hidden behind the derived rule
    # risk runs start succeeding: the risk lesson disappears, so nothing is left to generalise
    for n in range(20, 30):
        await st.record_episode(
            episode(
                n,
                qtype="risk",
                tools=("financial_data_api",),
                outcomes=[outcome("financial_data_api", 2)],
            )
        )
    assert st.lessons(ANY_TYPE) == []
    (earnings,) = st.lessons("earnings")
    assert earnings.compacted_into is None  # visible again as a hint


async def test_re_recording_an_episode_updates_what_is_stored() -> None:
    st = store()
    await st.record_episode(episode(1, quality=50.0))
    await st.record_episode(episode(1, quality=90.0))
    stored = st.get_episode("ep_0001")
    assert stored is not None
    assert stored.quality_score == 90.0


async def test_similarity_is_the_best_supporting_episode_not_the_worst() -> None:
    st = store()
    # three failing runs: two unlike the request, one identical to it
    kw = {"tools": ("tool_a",), "outcomes": [outcome("tool_a", 1, failures=1)]}
    await st.record_episode(episode(1, complexity=1, entities=5, window=True, **kw))  # type: ignore[arg-type]
    await st.record_episode(episode(2, complexity=1, entities=5, window=True, **kw))  # type: ignore[arg-type]
    await st.record_episode(episode(3, complexity=3, entities=1, **kw))  # type: ignore[arg-type]
    (hint,) = await st.strategy_hints(profile(QueryType.EARNINGS, complexity=3, entities=1))
    assert hint.similarity == pytest.approx(1.0)


async def test_the_best_ranked_hint_comes_first() -> None:
    st = store()
    # tool_a: fails in 4/4 runs; tool_b: fails in 2/4 runs
    for n in range(1, 5):
        await st.record_episode(
            episode(
                n,
                tools=("tool_a", "tool_b"),
                outcomes=[
                    outcome("tool_a", 1, failures=1),
                    outcome("tool_b", 1, failures=1 if n <= 2 else 0),
                ],
            )
        )
    hints = await st.strategy_hints(profile(QueryType.EARNINGS))
    assert [h.tool for h in hints] == ["tool_a", "tool_b"]
    assert hints[0].score > hints[1].score
