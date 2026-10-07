"""The short-term context manager (P18): thresholds, retention, budgets, digest, lifecycle."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ara.errors import ConfigError, ContextBudgetError, ContextError
from ara.models.enums import DocType, EvidenceKind, StepStatus
from ara.models.evidence import Evidence
from ara.models.planning import Assumption, PlanStep, ResearchPlan
from ara.models.primitives import Provenance
from memory.context_manager import ContextManager
from memory.context_models import ContextSnapshot
from memory.context_policy import load_context_policy
from memory.context_summary import missing_facts
from memory.context_tokens import HeuristicCounter

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)
POLICY = load_context_policy()
CHAR = HeuristicCounter(1.0)  # one token per character: arithmetic a test can follow


class FakeClock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


def prov(tier: int = 3, host: str = "a.example", tool: str = "web_search") -> Provenance:
    return Provenance(
        tool=tool, doc_type=DocType.WEB_PAGE, tier=tier, url=f"https://{host}/p", retrieved_at=NOW
    )


def text_ev(n: int, text: str, *, tier: int = 3, host: str = "a.example") -> Evidence:
    return Evidence(
        evidence_id=f"E{n}",
        kind=EvidenceKind.TEXTUAL,
        text=text,
        as_of=NOW,
        source=prov(tier, host),
        extraction_confidence=0.9,
    )


def manager(query: str = "Analyse Acme", **kw: Any) -> ContextManager:
    kw.setdefault("clock", FakeClock())
    return ContextManager(query, **kw)


def lean(budget: int, counter: Any = CHAR) -> ContextManager:
    """A manager with no tool-schema reservation and, by default, one token per character."""
    policy = POLICY.model_copy(update={"tool_schema_tokens": 0})
    return manager(budget=budget, counter=counter, policy=policy)


def step_text(i: int) -> str:
    return (
        f"Segment {i} revenue was ${i * 3}.5 billion [E{100 + i}]. Margin was {i}.2% "
        f"[E{100 + i}]. Some background that the summary may drop."
    )


# ============================================================================ policy
def test_the_shipped_policy_is_the_prd_split_and_a_60_percent_trigger() -> None:
    assert POLICY.summarize_at == 0.60
    s = POLICY.split
    assert (s.primary_data, s.supporting_evidence, s.prompt_and_tools, s.generation) == (
        0.40, 0.30, 0.20, 0.10,
    )  # fmt: skip
    assert POLICY.input_tokens(1000) == 900


def test_an_inconsistent_policy_is_a_config_error(tmp_path: Path) -> None:
    raw = yaml.safe_load(Path("config/context.yaml").read_text(encoding="utf-8"))

    def load(change: dict[str, Any]) -> None:
        path = tmp_path / "c.yaml"
        path.write_text(yaml.safe_dump({**raw, **change}), encoding="utf-8")
        load_context_policy(path)

    with pytest.raises(ConfigError, match="compact_to"):
        load({"compact_to": 0.7})
    with pytest.raises(ConfigError, match="sum to 1"):
        load({"split": {**raw["split"], "generation": 0.2}})
    with pytest.raises(ConfigError, match=r"never trigger|could never"):
        load({"summarize_at": 0.95, "compact_to": 0.5})
    with pytest.raises(ConfigError, match="cannot read"):
        load_context_policy(tmp_path / "missing.yaml")


# ============================================================================ prompt
async def test_the_prompt_has_the_sections_in_order_and_names_its_counter() -> None:
    plan = ResearchPlan(
        plan_id="plan1",
        steps=(
            PlanStep(
                step_id="S1", objective="Fetch the 10-K", tool_candidates=("sec_filing_search",),
                expected_output="filing", success_criteria="found", priority=1, est_calls=1,
            ),
        ),
        created_at=NOW, rationale="r", est_total_calls=1,
    )  # fmt: skip
    assumption = Assumption(
        assumption_id="A1", dimension="period", chosen="FY2025", rationale="latest", confidence=0.8
    )
    m = manager(plan=plan, assumptions=[assumption])
    m.pin("Revenue was $5 billion [E1].", evidence_ids=["E1"])
    m.add_evidence(text_ev(1, "A filing excerpt."))
    await m.record_step("S1", "Found the filing [E1].", evidence_ids=["E1"])
    prompt = m.build_prompt()
    heads = [
        h
        for h in (
            "## Query",
            "## Assumptions",
            "## Plan",
            "## Pinned",
            "## Progress",
            "## Evidence",
        )
        if h in prompt.text
    ]
    assert heads == [
        "## Query",
        "## Assumptions",
        "## Plan",
        "## Pinned",
        "## Progress",
        "## Evidence",
    ]
    assert prompt.text.index("## Query") < prompt.text.index("## Evidence")
    assert "S1 [done] Fetch the 10-K" in prompt.text
    assert "A1 period: FY2025" in prompt.text
    assert prompt.counter.startswith("heuristic(")  # the estimator is disclosed on every prompt
    assert prompt.tokens <= prompt.input_budget < prompt.budget
    assert "tool_schemas" in prompt.sections


def test_building_the_same_state_twice_gives_the_same_prompt() -> None:
    def build() -> str:
        m = manager(ids=None)
        m.add_evidence(text_ev(2, "Second.", tier=2, host="b.example"))
        m.add_evidence(text_ev(1, "First.", tier=1, host="a.example"))
        m.add_evidence(text_ev(3, "Third.", tier=4, host="c.example"))
        return m.build_prompt().text

    assert build() == build()


def test_the_digest_is_ordered_by_tier_not_by_arrival() -> None:
    m = manager()
    m.add_evidence(text_ev(1, "low tier", tier=4, host="a.example"))
    m.add_evidence(text_ev(2, "top tier", tier=1, host="b.example"))
    ids = m.build_prompt().digest_ids
    assert ids == ("E2", "E1")


# ============================================================================ thresholds
async def test_nothing_is_summarised_below_the_trigger_and_something_is_above_it() -> None:
    m = lean(2000)
    trigger = int(POLICY.summarize_at * 2000)
    i = 0
    while m.history_tokens() <= trigger - 400:
        i += 1
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    assert m.build_prompt().summarized is False  # still under 60%: verbatim steps only
    before = m.history_tokens()
    assert before <= trigger
    while m.history_tokens() <= trigger and not m.build_prompt().summarized:
        i += 1
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    prompt = m.build_prompt()
    assert prompt.summarized
    assert "Earlier steps (summarised)" in prompt.text
    assert m.history_tokens() <= trigger  # and the history was brought back under it


async def test_maintain_reports_whether_it_did_anything() -> None:
    m = manager()
    assert await m.maintain() is False


async def test_the_most_recent_steps_stay_verbatim() -> None:
    m = lean(1500)
    for i in range(1, 25):
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    text = m.build_prompt().text
    assert "S24: Segment 24 revenue" in text
    assert "S23: Segment 23 revenue" in text
    assert "S1: Segment 1 revenue" not in text.split("Earlier steps")[0]


# ============================================================================ retention
async def test_summarising_keeps_every_figure_with_its_ids() -> None:
    m = lean(1800, HeuristicCounter(3.5))
    steps = [step_text(i) for i in range(1, 41)]
    for i, text in enumerate(steps, 1):
        await m.record_step(f"S{i}", text, evidence_ids=[f"E{100 + i}"])
    snap = m.snapshot()
    assert snap.rolling is not None
    assert snap.summaries_made >= 1
    prompt = m.build_prompt()
    every = [f for s in (*snap.step_summaries,) for f in s.facts] + list(snap.rolling.facts)
    assert not prompt.omitted_facts
    assert missing_facts(prompt.text, every) == []
    assert "Some background" not in snap.rolling.text  # chatter went, figures stayed


async def test_a_step_with_an_unsourced_figure_is_refused_and_not_recorded() -> None:
    m = manager()
    with pytest.raises(ContextError, match="no evidence or calculation id"):
        await m.record_step("S1", "Revenue was $5 billion.")
    assert "S1" not in m.build_prompt().text


async def test_a_summariser_that_loses_a_figure_cannot_get_it_into_the_prompt() -> None:
    class Lossy:
        async def summarize(self, sources: Any, *, target_tokens: int, missing: Any) -> str:
            return "Revenue grew steadily."

    m = manager(budget=2500, summarizer=Lossy(), counter=CHAR)
    for i in range(1, 15):
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    snap = m.snapshot()
    assert snap.rolling is not None
    assert snap.rolling.method == "extractive"
    assert "Revenue grew steadily" not in m.build_prompt().text


# ============================================================================ over budget
def test_a_query_that_cannot_fit_is_an_error_not_a_truncation() -> None:
    with pytest.raises(ContextBudgetError, match="input budget"):
        manager("x" * 20_000, budget=2000)


def test_a_pin_that_does_not_fit_is_refused_and_leaves_the_rest_intact() -> None:
    m = lean(2000)
    m.pin("Revenue was $5 billion [E1].", evidence_ids=["E1"])
    with pytest.raises(ContextBudgetError):
        m.pin("Long finding. " * 135 + "Margin was 4.5% [E2].", evidence_ids=["E2"])
    prompt = m.build_prompt()
    assert "P1:" in prompt.text
    assert "P2:" not in prompt.text


async def test_when_even_the_minimal_summary_does_not_fit_old_facts_leave_and_are_recorded() -> (
    None
):
    m = lean(1200)
    for i in range(1, 40):
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    prompt = m.build_prompt()
    snap = m.snapshot()
    assert prompt.tokens <= prompt.input_budget
    assert prompt.omitted_facts
    assert prompt.omitted_facts == snap.omitted_fact_keys
    assert any("no longer fit the prompt" in w for w in prompt.warnings)
    assert prompt.omitted_facts[0].startswith("S1|")  # the oldest went first
    assert "S39: Segment 39" in prompt.text  # the newest stayed


async def test_the_prompt_is_always_within_the_input_budget() -> None:
    m = manager(budget=3000)
    for i in range(1, 60):
        prov_ = prov(host=f"h{i % 7}.example")
        m.ingest_tool_output("web_search", {"page": i, "body": "filler " * 400}, prov_)
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
        p = m.build_prompt()
        assert p.tokens <= p.input_budget


def test_the_prompt_asks_for_maintenance_if_the_history_was_never_compacted() -> None:
    m = lean(1500)
    m._steps.extend(  # bypass record_step, which would compact
        __import__("memory.context_models", fromlist=["StepSummary"]).StepSummary(
            step_id=f"S{i}", text="x" * 300, seq=i
        )
        for i in range(1, 6)
    )
    with pytest.raises(ContextBudgetError, match="call maintain"):
        m.build_prompt()


# ============================================================================ evidence and digest
def test_a_large_tool_output_is_chunked_into_the_store_with_a_short_digest() -> None:
    m = manager()
    body = {"rows": [f"row {i} of a very long statement table" for i in range(400)]}
    out = m.ingest_tool_output("financial_data_api", body, prov(tier=2, host="fmp.example"))
    assert out.chunks > 1
    assert out.evidence_ids[0] == "E1"
    assert out.evidence_ids[-1] == f"E{out.chunks}"
    assert out.tokens_digest < out.tokens_original / 20
    assert f"E1..E{out.chunks}" in out.digest
    assert "chunk(s)" in out.digest
    assert m.evidence("E2").text is not None  # the full chunk is still retrievable
    prompt = m.build_prompt()
    assert prompt.text.count("chunk(s)") == 1  # one line for the whole document, not one per chunk
    assert prompt.tokens < out.tokens_original


def test_ingesting_the_same_output_twice_returns_the_first_digest() -> None:
    m = manager()
    first = m.ingest_tool_output("web_search", {"a": "b" * 5000}, prov())
    again = m.ingest_tool_output("web_search", {"a": "b" * 5000}, prov())
    assert again.evidence_ids == first.evidence_ids
    assert len(m.snapshot().evidence) == first.chunks


def test_unknown_evidence_is_an_error_and_conflicting_ids_are_refused() -> None:
    m = manager()
    m.add_evidence(text_ev(1, "one"))
    m.add_evidence(text_ev(1, "one"))  # identical: idempotent
    with pytest.raises(ContextError, match="already holds other content"):
        m.add_evidence(text_ev(1, "different"))
    with pytest.raises(ContextError, match="no evidence 'E9'"):
        m.evidence("E9")


def test_one_chatty_source_cannot_crowd_out_the_others() -> None:
    m = lean(2200)
    for n in range(1, 31):
        m.add_evidence(text_ev(n, f"news item {n} " + "x" * 80, tier=3, host="news.example"))
    m.add_evidence(text_ev(31, "the filing says " + "y" * 80, tier=3, host="sec.example"))
    m.add_evidence(text_ev(32, "the provider says " + "z" * 80, tier=3, host="fmp.example"))
    ids = m.build_prompt().digest_ids
    assert "E31" in ids
    assert "E32" in ids
    assert sum(1 for i in ids if int(i[1:]) <= 30) < 30  # the news did not take everything


def test_the_digest_budget_is_split_forty_to_thirty_between_primary_and_supporting() -> None:
    m = lean(3000)
    for n in range(1, 41):
        m.add_evidence(text_ev(n, "p" * 60, tier=1, host=f"p{n}.example"))
    for n in range(41, 81):
        m.add_evidence(text_ev(n, "s" * 60, tier=4, host=f"s{n}.example"))
    ids = [int(i[1:]) for i in m.build_prompt().digest_ids]
    primary, support = sum(1 for i in ids if i <= 40), sum(1 for i in ids if i > 40)
    assert primary > support > 0
    assert abs(primary / support - 4 / 3) < 0.35  # 40:30 of what the history left


def test_evidence_cited_by_a_pinned_finding_is_shown_first() -> None:
    m = lean(1300)
    for n in range(1, 21):
        m.add_evidence(text_ev(n, "filler " * 10, tier=1, host=f"h{n}.example"))
    m.add_evidence(text_ev(21, "the cited one " * 4, tier=5, host="cited.example"))
    m.pin("Revenue was $5 billion [E21].", evidence_ids=["E21"])
    assert "E21" in m.build_prompt().digest_ids


# ============================================================================ lifecycle
async def test_a_snapshot_restores_to_an_identical_prompt() -> None:
    m = manager(budget=4000)
    m.pin("Revenue was $5 billion [E1].", evidence_ids=["E1"])
    m.ingest_tool_output("web_search", {"x": "y" * 4000}, prov())
    for i in range(1, 25):
        await m.record_step(f"S{i}", step_text(i), evidence_ids=[f"E{100 + i}"])
    snap = m.snapshot()
    restored = ContextManager.restore(snap, clock=FakeClock(), budget=4000)
    assert restored.build_prompt().text == m.build_prompt().text
    assert restored.session_id == m.session_id
    assert ContextSnapshot.model_validate_json(snap.model_dump_json()) == snap  # serialisable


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


def item(key: str, tier: int, source: str, seq: int, *, referenced: bool = False) -> Any:
    from memory.context_digest import DigestItem

    return DigestItem(key, (key,), f"{key} " + "x" * 20, tier, source, seq, referenced)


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
