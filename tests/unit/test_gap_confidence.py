"""Which sections rest on weak evidence (P26; PRD §57)."""

from __future__ import annotations

from ara.models.enums import StepStatus, ToolStatus
from graph.gap_confidence import call_is_weak, evidence_by_section, low_confidence_sections
from tests.unit.gap_support import CFG, record
from tests.unit.plan_support import plan_of, step

CONF = CFG.confidence
PLAN = plan_of(
    step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
    step("s2", ("financial_data_api",), target_sections=("financial_analysis", "company_overview")),
    step("s3", ("news_sentiment",), target_sections=("key_developments",)),
)
DONE = {"s1": StepStatus.DONE, "s2": StepStatus.DONE, "s3": StepStatus.PENDING}


def test_a_penalised_result_is_weak_and_a_clean_one_is_not() -> None:
    assert call_is_weak(record(penalty=0.3), CONF) is not None
    assert call_is_weak(record(penalty=0.0), CONF) is None


def test_a_penalty_below_the_floor_is_not_weak() -> None:
    assert call_is_weak(record(penalty=CONF.penalty_floor / 2), CONF) is None


def test_an_answer_from_a_different_tool_is_weak() -> None:
    why = call_is_weak(record("web_search", served_by="search_ddg"), CONF)
    assert why is not None
    assert "search_ddg" in why


def test_a_same_tool_variant_below_the_floor_is_not_weak_but_a_material_one_is() -> None:
    cheap = record(
        "financial_data_api",
        penalty=0.05,
        served_by="financial_data_api:sec_xbrl",
        status=ToolStatus.FALLBACK,
    )
    assert call_is_weak(cheap, CONF) is None
    note = "financial_data_api failed (outage); the answer comes from the Yahoo step."
    material = record(
        "financial_data_api",
        penalty=0.05,
        served_by="financial_data_api:yahoo",
        status=ToolStatus.FALLBACK,
        material=True,
        disclosure=note,
    )
    assert call_is_weak(material, CONF) == note


def test_evidence_maps_to_sections_through_finished_steps_only() -> None:
    calls = [
        record("company_profile", step_id="s1", call_id="c1"),
        record("financial_data_api", step_id="s2", call_id="c2"),
        record("news_sentiment", step_id="s3", call_id="c3"),
    ]
    by_section = evidence_by_section(PLAN, calls, DONE)
    assert {c.call_id for c in by_section["company_overview"]} == {"c1", "c2"}
    assert {c.call_id for c in by_section["financial_analysis"]} == {"c2"}
    assert "key_developments" not in by_section


def test_no_plan_means_no_evidence() -> None:
    assert evidence_by_section(None, [record()], DONE) == {}


def test_a_section_is_low_confidence_only_when_every_call_behind_it_was_weak() -> None:
    weak = record("company_profile", step_id="s1", call_id="c1", penalty=0.4)
    strong = record("financial_data_api", step_id="s2", call_id="c2")
    found = low_confidence_sections(PLAN, [weak, strong], DONE, CONF)
    assert set(found) == set()  # company_overview has a clean call from s2
    only_weak = low_confidence_sections(PLAN, [weak], {"s1": StepStatus.DONE}, CONF)
    assert set(only_weak) == {"company_overview"}
    assert "penalty" in only_weak["company_overview"]


def test_a_failed_call_is_not_evidence_and_a_section_without_calls_is_not_reported() -> None:
    from ara.models.enums import ToolStatus

    failed = record("company_profile", step_id="s1", status=ToolStatus.ERROR)
    assert low_confidence_sections(PLAN, [failed], DONE, CONF) == {}


def test_a_lower_share_threshold_reports_a_mostly_weak_section() -> None:
    cfg = CONF.model_copy(update={"low_share": 0.5})
    weak = record("company_profile", step_id="s1", call_id="c1", penalty=0.4)
    strong = record("financial_data_api", step_id="s2", call_id="c2")
    assert "company_overview" in low_confidence_sections(PLAN, [weak, strong], DONE, cfg)
