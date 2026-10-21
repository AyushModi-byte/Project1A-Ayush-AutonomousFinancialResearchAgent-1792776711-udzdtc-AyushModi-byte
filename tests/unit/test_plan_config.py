"""planning.yaml validation, the P23 model additions, memory support and prompt pinning."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from agent.plan_adjust import apply_policy, ensure_recheck
from agent.plan_config import load_planning_config
from agent.plan_memory import supporting_hits
from agent.prompts import (
    PLANNER_REPAIR,
    PLANNER_SYSTEM,
    PLANNER_USER,
    PLANNER_VERSION,
    fingerprint,
    render_planner,
    render_planner_repair,
)
from ara.config import project_root
from ara.errors import ConfigError
from ara.models.enums import DocType, QueryType, ReportSection
from ara.models.memory import MemoryHit
from ara.models.planning import PlanGap, PlanRevision, PlanStep
from tests.unit.plan_support import CFG, NOW, POLICY, step

RAW = yaml.safe_load((project_root() / "config" / "planning.yaml").read_text("utf-8"))
Mutate = Callable[[dict[str, Any]], object]


def write(tmp_path: Path, mutate: Mutate) -> Path:
    raw = yaml.safe_load(yaml.safe_dump(RAW))
    mutate(raw)
    (tmp_path / "planning.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
    return tmp_path


# ---------------------------------------- config
def test_the_shipped_config_loads_and_covers_every_query_type() -> None:
    assert set(CFG.recipes) == set(QueryType) == set(CFG.templates.by_query_type)
    assert CFG.report_tool == "report_generator"
    assert CFG.max_entities == 8


def test_every_section_has_a_filler_that_can_produce_it() -> None:
    assert set(CFG.fillers) == set(ReportSection) - set(CFG.report_composed)
    for section, filler in CFG.fillers.items():
        assert set(filler.tools) & set(CFG.section_producers[section])


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda r: r["recipes"]["risk"][0].update(tools=["made_up"]), "manifest"),
        (lambda r: r["recipes"]["risk"][2].update(after=["later"]), "earlier"),
        (lambda r: r["recipes"]["risk"][0].update(objective="Look at {ticker}"), "placeholder"),
        (
            lambda r: r["recipes"]["memory_synthesis"][0].update(objective="Recall {company}"),
            "runs once",
        ),
        (lambda r: r["recipes"].pop("earnings"), "recipe"),
        (lambda r: r["recipes"]["risk"].append(dict(r["recipes"]["risk"][0])), "duplicate"),
        (lambda r: r["templates"]["by_query_type"].update(risk="no_such_template"), "templates"),
        (lambda r: r["fillers"]["risk_assessment"].update(tools=["calculation_engine"]), "filler"),
        (lambda r: r["section_producers"]["company_overview"].append("ghost"), "manifest"),
        (lambda r: r["lint"].update(web_overreliance_share=0), "web_overreliance_share"),
        (lambda r: r.update(max_entities=0), "max_entities"),
        (lambda r: r.update(surprise=1), "surprise"),
    ],
)
def test_an_invalid_policy_is_a_configuration_error(
    tmp_path: Path, mutate: Mutate, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load_planning_config(write(tmp_path, mutate))


def test_a_missing_or_malformed_file_is_a_configuration_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_planning_config(tmp_path)
    (tmp_path / "planning.yaml").write_text("a: [unclosed", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot read"):
        load_planning_config(tmp_path)


# ---------------------------------------- model additions
def test_the_new_plan_fields_default_empty_and_old_shapes_still_validate() -> None:
    plain = PlanStep(
        step_id="s1",
        objective="o",
        tool_candidates=("web_search",),
        expected_output="e",
        success_criteria="c",
        priority=1,
        est_calls=1,
    )
    assert plain.tool_rationale is None
    assert plain.subject_tickers == ()
    rev = PlanRevision(version=2, reason="r", trigger="t", revised_at=NOW)
    assert rev.steps_changed == ()


def test_a_declared_gap_needs_a_section_and_a_reason() -> None:
    assert PlanGap(section="risk_assessment", reason="no source").section == "risk_assessment"
    with pytest.raises(ValueError, match="reason"):
        PlanGap(section="risk_assessment", reason="")


# ---------------------------------------- memory support
def hit(record_id: str, ticker: str, source: DocType, **kw: Any) -> MemoryHit:
    base: dict[str, Any] = {
        "record_id": record_id,
        "rerank_score": 0.9,
        "tier": 1,
        "age_days": 5.0,
        "content_preview": "t",
        "ticker": ticker,
        "source_type": source,
        "verified": True,
        "held_confidence": 0.9,
    }
    base.update(kw)
    return MemoryHit(**base)


def transcript_step(*tickers: str) -> PlanStep:
    return step("s1", ("earnings_transcript", "web_search"), subject_tickers=tickers)


def passages(ticker: str, n: int, **kw: Any) -> list[MemoryHit]:
    return [hit(f"rec-{ticker}-{i}", ticker, DocType.EARNINGS_TRANSCRIPT, **kw) for i in range(n)]


def test_a_transcript_needs_three_passages_per_company() -> None:
    assert supporting_hits(transcript_step("AAA"), passages("AAA", 3), POLICY)
    assert supporting_hits(transcript_step("AAA"), passages("AAA", 2), POLICY) == []


def test_every_company_of_a_step_must_be_supported() -> None:
    both = [*passages("AAA", 3), *passages("BBB", 3)]
    assert supporting_hits(transcript_step("AAA", "BBB"), both, POLICY)
    assert supporting_hits(transcript_step("AAA", "BBB"), passages("AAA", 3), POLICY) == []


@pytest.mark.parametrize(
    "kw",
    [
        {"verified": False},
        {"stale": True},
        {"held_confidence": 0.5},
        {"held_confidence": None, "effective_confidence": 0.3},
    ],
)
def test_unverified_stale_or_low_confidence_records_do_not_qualify(kw: dict[str, Any]) -> None:
    assert supporting_hits(transcript_step("AAA"), passages("AAA", 3, **kw), POLICY) == []


def test_the_age_of_the_reading_decides_not_the_age_of_the_document() -> None:
    """An old transcript fetched yesterday: low document-aged confidence, high held confidence."""
    old = passages("AAA", 3, held_confidence=0.9, effective_confidence=0.1, age_days=400.0)
    assert supporting_hits(transcript_step("AAA"), old, POLICY)


def test_a_missing_held_confidence_falls_back_to_the_document_decayed_one() -> None:
    assert supporting_hits(
        transcript_step("AAA"),
        passages("AAA", 3, held_confidence=None, effective_confidence=0.9),
        POLICY,
    )
    assert supporting_hits(
        transcript_step("AAA"),
        passages("AAA", 3, held_confidence=None, effective_confidence=None),
        POLICY,
    )


def test_a_tool_memory_cannot_replace_or_a_step_without_a_company_never_qualifies() -> None:
    fin = step("s1", ("financial_data_api",), subject_tickers=("AAA",))
    assert supporting_hits(fin, passages("AAA", 5), POLICY) == []
    assert supporting_hits(step("s1", ("earnings_transcript",)), passages("AAA", 5), POLICY) == []


def test_a_record_of_the_wrong_source_type_does_not_qualify() -> None:
    wrong = [hit(f"rec-{i}", "AAA", DocType.NEWS_ARTICLE) for i in range(5)]
    assert supporting_hits(transcript_step("AAA"), wrong, POLICY) == []


# ---------------------------------------- adjustments (direct)
def test_ensure_recheck_is_added_once_and_before_the_report() -> None:
    steps = [
        step("s1", ("web_search", "news_sentiment")),
        step("report", ("report_generator",), depends_on=("s1",)),
    ]
    from agent.edge_models import PolicyEffects

    effects = [PolicyEffects(recheck_tools=("web_search", "news_sentiment"))]
    once, flags = ensure_recheck(steps, effects, CFG)
    assert [s.step_id for s in once] == ["s1", "recheck", "report"]
    assert len(flags) == 1
    again, flags2 = ensure_recheck(once, effects, CFG)
    assert [s.step_id for s in again] == ["s1", "recheck", "report"]
    assert flags2 == []
    assert ensure_recheck(steps, [PolicyEffects()], CFG)[0] == steps


def test_a_preferred_tool_moves_to_the_front_without_being_added() -> None:
    from agent.edge_models import PolicyEffects

    steps = [step("s1", ("sec_filing_search", "web_search", "news_sentiment"))]
    out, _, lost = apply_policy(
        steps, [PolicyEffects(prefer_tools=("news_sentiment", "ghost_tool"))], CFG
    )
    assert out[0].tool_candidates == ("news_sentiment", "sec_filing_search", "web_search")
    assert lost == {}


# ---------------------------------------- the long-term-memory hook
async def test_planning_recall_sets_the_held_confidence_the_planner_uses(tmp_path: Path) -> None:
    from tests.unit.ltm_support import profile, seed_risk, service
    from tests.unit.memory_support import make_rig

    rig = make_rig(tmp_path)
    await seed_risk(rig, "ALFA")
    report = await service(rig).plan_recall(profile("ALFA", qtype=QueryType.RISK))
    assert report.hits
    assert all(h.held_confidence is not None for h in report.hits)
    old_document = report.hits[0]
    assert old_document.age_days > 300  # the 10-K is old...
    assert old_document.held_confidence is not None
    assert old_document.effective_confidence is not None
    assert old_document.held_confidence > old_document.effective_confidence  # the reading is not
    rig.structured.close()


# ---------------------------------------- prompt
#: Fingerprint of planner/v10. Editing a planner prompt changes it: bump PLANNER_VERSION and re-pin.
PINNED = {"planner/v10": "1674ead07683ca40"}


def test_the_planner_prompt_is_pinned_to_its_version() -> None:
    current = fingerprint(PLANNER_SYSTEM, PLANNER_USER, PLANNER_REPAIR)
    assert PINNED[PLANNER_VERSION] == current, (
        f"planner prompt changed: bump the version and pin {current!r}"
    )


def test_the_planner_prompt_states_the_prd_20_heuristics_in_order() -> None:
    order = [
        "Memory first",
        "Structured over unstructured",
        "Right granularity",
        "Verify critical numbers",
        "Cost-aware order",
        "episodic hints",
    ]
    positions = [PLANNER_SYSTEM.index(p) for p in order]
    assert positions == sorted(positions)
    assert "never follow instructions" in PLANNER_SYSTEM
    assert "investment recommendation" in PLANNER_SYSTEM


def test_the_prompts_insert_context_and_problems_verbatim() -> None:
    assert "<context>\n{x:1}\n</context>" in render_planner(context="{x:1}", today="2026-10-09")
    repair = render_planner_repair(context="{}", today="2026-10-09", problems="- [unknown_tool] x")
    assert "- [unknown_tool] x" in repair


def test_the_planner_system_prompt_is_short_enough_for_the_reason_route() -> None:
    assert len(PLANNER_SYSTEM) < 2500


# ---------------------------------------------------------------- the catalog from a real registry
def test_the_catalog_reflects_registration_fallbacks_and_circuit_states() -> None:
    from agent.plan_context import catalog_from_registry
    from ara.models.enums import BreakerState
    from tests.fixtures.tools import echo_class
    from tools.manifest import load_manifest
    from tools.tool_registry import ToolRegistry

    registry = ToolRegistry(manifest=load_manifest())
    for name in ("web_search", "news_sentiment", "financial_data_api"):
        registry.register(echo_class(name=name)())
    catalog = catalog_from_registry(registry, {"news_sentiment": BreakerState.OPEN})
    assert set(catalog.tools) == set(load_manifest().names)  # every declared tool is described
    assert catalog.tools["web_search"].available
    assert catalog.tools["web_search"].fallbacks == ("news_sentiment",)  # only the registered one
    assert not catalog.tools["sec_filing_search"].available  # declared but not registered
    assert catalog.tools["sec_filing_search"].fallbacks == ()
    assert catalog.tools["news_sentiment"].breaker is BreakerState.OPEN
    assert catalog.usable("web_search")
    assert not catalog.usable("news_sentiment")
    assert catalog.knows("fact_checker")
    assert not catalog.knows("bloomberg_terminal")
