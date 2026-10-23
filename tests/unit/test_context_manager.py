"""The short-term context manager (P18): thresholds, retention, budgets, digest, lifecycle."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from ara.errors import ConfigError, ContextBudgetError, ContextError
from ara.models.planning import Assumption, PlanStep, ResearchPlan
from memory.context_manager import ContextManager
from memory.context_models import ContextSnapshot
from memory.context_policy import load_context_policy
from memory.context_summary import missing_facts
from memory.context_tokens import HeuristicCounter
from tests.unit.test_context_manager_support import (
    CHAR,
    NOW,
    POLICY,
    FakeClock,
    lean,
    manager,
    prov,
    step_text,
    text_ev,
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
