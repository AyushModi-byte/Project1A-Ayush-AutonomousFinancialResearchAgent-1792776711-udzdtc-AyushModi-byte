"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

import asyncio

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ara.errors import ContextError
from ara.models.enums import StepStatus
from ara.models.planning import PlanStep, ResearchPlan
from memory.context_models import ContextSnapshot
from memory.context_summary import missing_facts
from tests.unit.test_context_manager_support import (
    CHAR,
    NOW,
    POLICY,
    item,
    lean,
    manager,
    prov,
    step_text,
    text_ev,
)


async def test_a_discarded_session_cannot_be_used() -> None:
    m = manager()
    m.discard()
    assert m.closed
    for call in (m.build_prompt, m.snapshot, lambda: m.pin("x")):
        with pytest.raises(ContextError, match="was discarded"):
            call()
    with pytest.raises(ContextError):
        await m.maintain()


async def test_closing_writes_back_then_discards() -> None:
    m = manager()
    m.pin("Revenue was $5 billion [E1].", evidence_ids=["E1"])
    got: list[ContextSnapshot] = []

    async def semantic(snap: ContextSnapshot) -> None:
        got.append(snap)

    async def episodic(snap: ContextSnapshot) -> None:
        got.append(snap)

    m.add_write_back("semantic", semantic)
    m.add_write_back("episodic", episodic)
    report = await m.close()
    assert report.all_ok
    assert report.discarded
    assert m.closed
    assert [h.name for h in report.hooks] == ["semantic", "episodic"]
    assert len(got) == 2
    assert got[0].pinned[0].text.startswith("Revenue")


async def test_a_failed_write_back_keeps_the_session_so_it_can_be_retried() -> None:
    m = manager()
    calls: list[str] = []

    async def bad(snap: ContextSnapshot) -> None:
        raise RuntimeError("vector store down")

    async def good(snap: ContextSnapshot) -> None:
        calls.append("good")

    m.add_write_back("semantic", bad)
    m.add_write_back("episodic", good)
    report = await m.close()
    assert calls == ["good"]  # one failing hook did not stop the other
    assert not report.all_ok
    assert not report.discarded
    assert not m.closed
    assert report.hooks[0].error == "vector store down"
    m.discard()  # and the caller may still drop it
    assert m.closed


async def test_closing_without_write_back_just_discards() -> None:
    m = manager()
    called: list[int] = []

    async def hook(snap: ContextSnapshot) -> None:
        called.append(1)

    m.add_write_back("x", hook)
    report = await m.close(write_back=False)
    assert report.discarded
    assert not called


def test_replacing_the_plan_keeps_statuses_of_surviving_steps() -> None:
    def plan(*ids: str) -> ResearchPlan:
        return ResearchPlan(
            plan_id="plan2",
            steps=tuple(
                PlanStep(
                    step_id=i, objective=f"do {i}", tool_candidates=("web_search",),
                    expected_output="x", success_criteria="y", priority=1, est_calls=1,
                )
                for i in ids
            ),
            created_at=NOW, rationale="r", est_total_calls=len(ids),
        )  # fmt: skip

    m = manager(plan=plan("S1", "S2"))
    m.mark_step("S1", StepStatus.DONE)
    m.mark_step("S2", StepStatus.FAILED)
    m.set_plan(plan("S1", "S3"))
    text = m.build_prompt().text
    assert "S1 [done]" in text
    assert "S3 [pending]" in text
    assert "S2" not in text
    m.unpin("nope")  # unpinning an unknown pin is harmless


# ============================================================================ properties
@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    budget=st.integers(min_value=1500, max_value=9000),
    steps=st.lists(
        st.lists(st.tuples(st.integers(1, 9999), st.integers(0, 99)), min_size=1, max_size=3),
        min_size=1,
        max_size=30,
    ),
    pins=st.lists(st.integers(1, 9999), max_size=3, unique=True),
)
def test_summarising_never_drops_pinned_findings_or_unrecorded_figures(
    budget: int, steps: list[list[tuple[int, int]]], pins: list[int]
) -> None:
    async def run() -> None:
        m = manager(budget=budget)
        pin_texts = [f"Pinned finding of ${n}.5 million [E{n}]." for n in pins]
        for n, text in zip(pins, pin_texts, strict=True):
            m.pin(text, evidence_ids=[f"E{n}"])
        recorded = []
        for i, facts in enumerate(steps, 1):
            text = " ".join(
                f"Item {k} was ${a}.{b:02d} million [E{a}][C{k + 1}]."
                for k, (a, b) in enumerate(facts)
            )
            recorded.append(await m.record_step(f"S{i}", text, evidence_ids=[]))
            prompt = m.build_prompt()
            assert prompt.tokens <= prompt.input_budget
            for text_ in pin_texts:  # pinned findings are verbatim in every prompt
                assert text_ in prompt.text
        prompt = m.build_prompt()
        for step in recorded:  # every other figure is in the prompt, or recorded as left out
            for fact in step.facts:
                if fact.key not in prompt.omitted_facts:
                    assert missing_facts(prompt.text, [fact]) == []

    asyncio.run(run())


# ============================================================================ acceptance
async def test_a_simulated_long_session_stays_under_budget_with_pinned_facts_intact() -> None:
    """The prompt's acceptance: 80 steps of research, large outputs, a 5,000-token budget."""
    m = manager(budget=5000)
    pins = [
        m.pin("FY2025 revenue was $281.7 billion [E1].", evidence_ids=["E1"]),
        m.pin("Operating margin was 45.6% [C1].", calc_ids=["C1"]),
    ]
    worst = 0
    for i in range(1, 81):
        tier = 1 + i % 4
        m.ingest_tool_output(
            "sec_filing_search" if tier == 1 else "web_search",
            {"doc": i, "body": ("section text about the business " * 150)},
            prov(tier=tier, host=f"src{i % 6}.example"),
        )
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
        prompt = m.build_prompt()
        worst = max(worst, prompt.tokens)
        assert prompt.tokens <= prompt.input_budget
        for pin in pins:
            assert pin.text in prompt.text
    assert worst <= 0.9 * 5000
    snap = m.snapshot()
    assert snap.summaries_made >= 1
    assert len(snap.evidence) > 80
    final = m.build_prompt()
    assert final.summarized
    assert "S80: Segment 80" in final.text
    report = await m.close()
    assert report.discarded


# ===================================================================== closing mutation gaps
async def test_the_newest_steps_stay_verbatim_right_after_a_summary_is_made() -> None:
    m = lean(1500)
    i = 0
    while m.snapshot().summaries_made == 0:
        i += 1
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    text = m.build_prompt().text
    assert f"S{i}: Segment {i} revenue" in text
    assert f"S{i - 1}: Segment {i - 1} revenue" in text
    assert "S1: Segment 1 revenue" not in text.split("Earlier steps")[0]


def test_the_fit_loop_drops_lines_when_the_whole_costs_more_than_its_parts() -> None:
    class Superlinear:
        name = "superlinear"

        def count(self, text: str) -> int:
            return len(text) + len(text) ** 2 // 4000 if text else 0

    m = manager(
        budget=3000,
        counter=Superlinear(),
        policy=POLICY.model_copy(update={"tool_schema_tokens": 0}),
    )
    for n in range(1, 60):
        m.add_evidence(text_ev(n, "word " * 20, tier=1 + n % 3, host=f"h{n}.example"))
    prompt = m.build_prompt()
    assert prompt.tokens <= prompt.input_budget
    assert prompt.digest_ids
    assert prompt.omitted_evidence_ids


def test_room_one_side_of_the_split_does_not_use_passes_to_the_other() -> None:
    m = lean(3000)
    for n in range(1, 81):
        m.add_evidence(text_ev(n, "p" * 60, tier=1, host=f"p{n}.example"))
    shown = len(m.build_prompt().digest_ids)
    only_primary_share = int(0.4 / 0.7 * (m.build_prompt().input_budget - m.history_tokens()))
    assert shown * 80 > only_primary_share  # more than the primary share alone would hold


def test_the_forty_thirty_split_is_close_to_exact() -> None:
    m = lean(3000)
    for n in range(1, 41):
        m.add_evidence(text_ev(n, "p" * 60, tier=1, host=f"p{n}.example"))
    for n in range(41, 81):
        m.add_evidence(text_ev(n, "s" * 60, tier=4, host=f"s{n}.example"))
    ids = [int(i[1:]) for i in m.build_prompt().digest_ids]
    primary, support = sum(1 for i in ids if i <= 40), sum(1 for i in ids if i > 40)
    assert abs(primary / support - 4 / 3) < 0.2


async def test_evidence_cited_by_a_recent_step_or_a_textual_pin_is_shown_first() -> None:
    m = lean(1400)
    for n in range(1, 21):
        m.add_evidence(text_ev(n, "filler " * 10, tier=1, host=f"h{n}.example"))
    m.add_evidence(text_ev(21, "cited by a step " * 4, tier=5, host="step.example"))
    m.add_evidence(text_ev(22, "cited by a pin " * 4, tier=5, host="pin.example"))
    m.pin("Management expanded the cloud business.", evidence_ids=["E22"])
    await m.record_step("S1", "Looked at it [E21].", evidence_ids=["E21"])
    ids = m.build_prompt().digest_ids
    assert "E21" in ids
    assert "E22" in ids


def test_selection_prefers_cited_items_then_tier_then_recency_and_returns_prompt_order() -> None:
    from memory.context_digest import select_diverse

    one_line = CHAR.count(item("cited", 1, "s", 1).line) + 1  # room for exactly one line
    # within a source a cited tier-5 item beats an uncited tier-1 item
    chosen, _ = select_diverse(
        [item("good", 1, "s", 1), item("cited", 5, "s", 2, referenced=True)], one_line, CHAR
    )
    assert [i.key for i in chosen] == ["cited"]
    # across sources the source holding a cited item goes first
    chosen, _ = select_diverse(
        [item("a", 1, "A", 1), item("b", 5, "B", 2, referenced=True)], one_line, CHAR
    )
    assert [i.key for i in chosen] == ["b"]
    # the result is in prompt order: better tier first, newer first within a tier
    chosen, _ = select_diverse(
        [item("t3", 3, "A", 1), item("t1old", 1, "B", 1), item("t1new", 1, "C", 9)],
        10 * one_line,
        CHAR,
    )
    assert [i.key for i in chosen] == ["t1new", "t1old", "t3"]


def test_the_split_is_exactly_forty_thirty_when_both_sides_overflow() -> None:
    from memory.context_render import select_digest

    primary = [item(f"p{n:02d}", 1, f"P{n}", n) for n in range(70)]
    support = [item(f"s{n:02d}", 4, f"S{n}", n) for n in range(70)]
    line = CHAR.count(primary[0].line) + 1
    chosen, _ = select_digest([*primary, *support], 70 * line, POLICY, CHAR)
    assert sum(1 for i in chosen if i.tier == 1) == 40
    assert sum(1 for i in chosen if i.tier == 4) == 30


def test_references_come_from_pins_and_only_the_most_recent_steps() -> None:
    from memory.context_models import PinnedFact, StepSummary
    from memory.context_render import referenced_ids

    pin = PinnedFact(pin_id="P1", text="Management expanded cloud.", evidence_ids=("E9",))
    steps = [
        StepSummary(step_id=f"S{n}", text="t", evidence_ids=(f"E{n}",), seq=n) for n in (1, 2, 3)
    ]
    assert referenced_ids([pin], steps, 2) == {"E9", "E2", "E3"}
    assert referenced_ids([], steps, 0) == set()
    assert referenced_ids([], [], 2) == set()


async def test_after_a_summary_the_newest_steps_are_separate_lines_not_part_of_it() -> None:
    # a loose compaction target, so folding the older steps is enough and the recent ones stay
    loose = POLICY.model_copy(update={"tool_schema_tokens": 0, "compact_to": 0.58})
    m = manager(budget=1500, counter=CHAR, policy=loose)
    i = 0
    while m.snapshot().summaries_made == 0:
        i += 1
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    lines = m.build_prompt().text.splitlines()
    assert any(line.startswith(f"S{i}: ") for line in lines)
    assert any(line.startswith(f"S{i - 1}: ") for line in lines)
    assert not any(line.startswith("S1: ") for line in lines)  # S1 survives only inside the summary
