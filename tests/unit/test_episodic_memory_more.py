"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from ara.errors import ConfigError
from ara.models.enums import AttemptOutcome, QueryType, ToolStatus
from ara.models.evidence import AttemptRecord
from memory.episodic_hints import (
    budget_multiplier,
    order_candidates,
    signature_from_profile,
)
from memory.episodic_lessons import generalise, lesson_id
from memory.episodic_models import ANY_TYPE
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
from tests.unit.memory_support import NOW
from tests.unit.test_episodic_memory_support import (
    _call,
    _two_types,
)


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
