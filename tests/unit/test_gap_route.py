"""The gap checker's routing table, signal responses and temporal selection (P26; PRD §57).

Every branch of :func:`graph.routing.decide_gap_route` and of :func:`graph.routing.after_gap_check`
is a row below; the replan bound and the order of replan reasons are tested on
:func:`graph.gap.check_gaps`, where they are applied.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from agent.exec_models import StepRun
from ara.models.enums import CoverageState, StepStatus
from graph.config import RoutingConfig
from graph.gap import check_gaps
from graph.gap_signals import ChangeSignal
from graph.gap_steps import respond_to_signals
from graph.gap_temporal import latest_volatile, payload_digest, select_due
from graph.routing import GapRoute, after_gap_check, decide_gap_route
from graph.state import GraphState
from tests.unit.gap_support import CFG, company, record
from tests.unit.plan_support import NOW, catalog, plan_of, step

REPORT = "report_generator"
ROUTING = RoutingConfig(max_replans=3, max_plan_repairs=1, max_corrections=2, recursion_limit=400)
DONE, PENDING = StepStatus.DONE, StepStatus.PENDING
PRODUCERS = {
    "financial_analysis": ("financial_data_api", "sec_filing_search"),
    "company_overview": ("company_profile", "sec_filing_search", "web_search"),
}


# ---------------------------------------------------------------------------- decide_gap_route
@pytest.mark.parametrize(
    ("kw", "route"),
    [
        ({"degrade_reason": "calls spent", "replan_reason": "x", "pending": 3}, GapRoute.DEGRADE),
        ({"degrade_reason": "calls spent", "temporal_due": True}, GapRoute.DEGRADE),
        ({"replan_reason": "segment change", "pending": 3, "temporal_due": True}, GapRoute.REPLAN),
        ({"replan_reason": "retry s2"}, GapRoute.REPLAN),
        ({"pending": 2, "temporal_due": True}, GapRoute.CONTINUE),
        ({"pending": 1}, GapRoute.CONTINUE),
        ({"temporal_due": True}, GapRoute.REFRESH),
        ({}, GapRoute.SYNTHESIZE),
    ],
)
def test_the_first_applicable_rule_decides_the_route(kw: dict[str, Any], route: GapRoute) -> None:
    args: dict[str, Any] = {
        "degrade_reason": None,
        "replan_reason": None,
        "pending": 0,
        "temporal_due": False,
    }
    args.update(kw)
    decision = decide_gap_route(**args)
    assert decision.route is route
    assert decision.reason


# ---------------------------------------------------------------------------- after_gap_check
PLAN = plan_of(step("s1", ("web_search",)), step("report", (REPORT,)))


def gap_state(**kw: Any) -> GraphState:
    base: dict[str, Any] = {
        "plan": PLAN,
        "step_status": {"s1": PENDING, "report": PENDING},
        "route": "continue",
    }
    base.update(kw)
    return base  # type: ignore[return-value]


@pytest.mark.parametrize(
    ("kw", "target"),
    [
        ({"route": "continue"}, "step_selector"),
        ({"route": "replan", "replan_reason": "r"}, "planner"),
        ({"route": "refresh", "step_status": {"s1": DONE}}, "temporal_recheck"),
        ({"route": "synthesize", "step_status": {"s1": DONE}}, "synthesizer"),
        ({"route": "degrade", "degrade_reason": "budget"}, "synthesizer"),
        ({"route": "degrade"}, "synthesizer"),
        ({"route": "synthesize"}, "synthesizer"),  # the recorded route wins over pending steps
        ({"route": "refresh"}, "temporal_recheck"),
        ({"degrade_reason": "budget", "route": "refresh"}, "synthesizer"),
        ({"replan_reason": "r", "route": "refresh"}, "planner"),
    ],
)
def test_the_edge_follows_the_recorded_route(kw: dict[str, Any], target: str) -> None:
    assert after_gap_check(gap_state(**kw), REPORT) == target


def test_an_unrecorded_or_unknown_route_is_derived_from_what_remains() -> None:
    pending = gap_state()
    del pending["route"]
    assert after_gap_check(pending, REPORT) == "step_selector"
    assert after_gap_check(gap_state(route="bogus"), REPORT) == "step_selector"
    finished = gap_state(route="bogus", step_status={"s1": DONE, "report": PENDING})
    assert after_gap_check(finished, REPORT) == "synthesizer"


# ---------------------------------------------------------------------------- check_gaps bounds
GPLAN = plan_of(
    step("s1", ("company_profile", "web_search"), target_sections=("company_overview",)),
    step("s2", ("financial_data_api",), target_sections=("financial_analysis",)),
    step("report", (REPORT,)),
)
REQUIRED = ["executive_summary", "company_overview", "financial_analysis"]


def run_of(step_id: str, **kw: Any) -> StepRun:
    return StepRun(step_id=step_id, status=DONE, iterations=1, observations=1, **kw)


def check(**kw: Any) -> Any:
    runs = [run_of("s1"), run_of("s2")]
    args: dict[str, Any] = {
        "plan": GPLAN,
        "required": REQUIRED,
        "composed": ["executive_summary"],
        "report_tool": REPORT,
        "status": {"s1": DONE, "s2": DONE, "report": PENDING},
        "runs": runs,
        "calls": (),
        "last": runs[-1],
        "replans": 0,
        "routing": ROUTING,
        "budget_reason": None,
        "steps_left": 10,
    }
    args.update(kw)
    return check_gaps(**args)


def test_an_extra_replan_reason_is_granted_while_the_bound_allows() -> None:
    d = check(extra_replan="segment change cue", replans=2)
    assert d.replan_reason == "segment change cue"
    assert d.degrade_reason is None


def test_the_third_revision_is_the_last() -> None:
    assert check(extra_replan="r", replans=ROUTING.max_replans - 1).replan_reason == "r"
    bounded = check(extra_replan="r", replans=ROUTING.max_replans)
    assert bounded.replan_reason is None
    assert (bounded.degrade_reason or "").startswith("replan bound reached (3): r")


def test_the_executor_request_outranks_an_extra_reason() -> None:
    last = run_of("s2", replan_requested=True, replan_reason="going in circles")
    d = check(extra_replan="segment change cue", last=last)
    assert d.replan_reason == "going in circles"


def test_an_extra_reason_is_ignored_once_the_run_is_degraded() -> None:
    d = check(extra_replan="r", budget_reason="calls spent")
    assert d.replan_reason is None
    assert d.degrade_reason == "calls spent"


def test_a_degraded_run_marks_uncovered_sections_gap_disclosed_with_a_note() -> None:
    d = check(
        status={"s1": DONE, "s2": PENDING, "report": PENDING},
        runs=[run_of("s1")],
        budget_reason="the logical-call budget is spent (40 of 40)",
    )
    assert d.coverage["financial_analysis"] is CoverageState.DISCLOSED_GAP
    assert d.coverage["company_overview"] is CoverageState.COMPLETE
    sections = {n.section.value for n in d.notes}
    assert {"financial_analysis", "data_limitations"} <= sections


# ---------------------------------------------------------------------------- signal responses
def signal(kind: str, call_id: str = "call_1", **kw: Any) -> ChangeSignal:
    return ChangeSignal(kind=kind, call_id=call_id, tool="sec_filing_search", cue="cue", **kw)  # type: ignore[arg-type]


def respond(signals: list[ChangeSignal], **kw: Any) -> Any:
    args: dict[str, Any] = {
        "handled": frozenset(),
        "plan": GPLAN,
        "catalog": catalog(),
        "producers": PRODUCERS,
        "config": CFG,
        "subject": "Microsoft",
        "tickers": ("MSFT",),
    }
    args.update(kw)
    return respond_to_signals(signals, **args)


def test_a_segment_change_adds_one_step_that_re_establishes_the_segments() -> None:
    out = respond([signal("segment_change")])
    (added,) = out.steps
    assert added.step_id == "sig_segment_change"
    assert added.target_sections == ("company_overview",)
    assert "Microsoft" in added.objective
    assert added.tool_candidates[0] == "sec_filing_search"
    assert out.reasons
    assert out.handled


def test_a_restatement_adds_a_confirm_against_the_filing_step() -> None:
    (added,) = respond([signal("restatement")]).steps
    assert added.step_id == "sig_restatement"
    assert added.target_sections == ("financial_analysis",)
    assert added.priority == 1


def test_a_handled_signal_is_not_acted_on_twice() -> None:
    first = signal("segment_change")
    out = respond([first], handled=frozenset({first.key}))
    assert (out.steps, out.notes, out.reasons) == ((), (), ())


def test_a_step_already_in_the_plan_is_not_added_again() -> None:
    plan = plan_of(
        step("sig_segment_change", ("sec_filing_search",), target_sections=("company_overview",)),
        step("report", (REPORT,)),
    )
    assert respond([signal("segment_change")], plan=plan).steps == ()


def test_a_cue_with_no_usable_tool_is_disclosed_not_dropped() -> None:
    cat = catalog(unavailable=("sec_filing_search", "financial_data_api"))
    out = respond([signal("restatement")], catalog=cat)
    assert out.steps == ()
    (note,) = out.notes
    assert note.section.value == "data_limitations"
    assert "no suitable tool" in note.cause
    assert out.handled


def test_a_circuit_open_tool_is_left_out_of_the_candidates() -> None:
    out = respond([signal("segment_change")], catalog=catalog(open_circuits=("sec_filing_search",)))
    assert out.steps[0].tool_candidates == ("company_profile", "web_search")


def test_a_discovered_company_gets_its_own_step_up_to_the_limit() -> None:
    nws = company("NWS", "Northwind Systems Inc")
    other = company("OTH", "Other Corp")
    out = respond(
        [signal("new_entity", entity=nws), signal("new_entity", call_id="call_2", entity=other)]
    )
    assert [s.step_id for s in out.steps] == ["sig_entity_nws"]
    assert out.steps[0].subject_tickers == ("NWS",)
    assert "limit on discovered companies" in out.notes[0].cause


def test_segment_changes_are_handled_before_restatements_before_entities() -> None:
    out = respond(
        [
            signal("new_entity", entity=company("NWS", "Northwind")),
            signal("restatement", call_id="call_2"),
            signal("segment_change", call_id="call_3"),
        ],
        config=CFG.model_copy(
            update={"signals": CFG.signals.model_copy(update={"max_new_entities": 3})}
        ),
    )
    assert [s.step_id for s in out.steps] == [
        "sig_segment_change",
        "sig_restatement",
        "sig_entity_nws",
    ]


# ---------------------------------------------------------------------------- temporal selection
TCFG = CFG.temporal


def test_only_volatile_successful_calls_are_candidates_latest_first_wins() -> None:
    older = record("news_sentiment", call_id="c1", started=NOW - timedelta(minutes=9))
    newer = record("news_sentiment", call_id="c2", started=NOW - timedelta(minutes=2))
    other = record("news_sentiment", call_id="c3", fingerprint="a" * 16, started=NOW)
    static = record("financial_data_api", call_id="c4")
    got = latest_volatile([older, newer, other, static], TCFG)
    assert {c.call_id for c in got} == {"c2", "c3"}


def test_a_call_is_due_when_old_enough_or_served_from_cache() -> None:
    old = record("web_search", call_id="old", started=NOW - timedelta(minutes=5))
    fresh = record("web_search", call_id="new", fingerprint="b" * 16, started=NOW)
    cached = record("web_search", call_id="hit", fingerprint="c" * 16, started=NOW, cache_hit=True)
    due = select_due([fresh, cached, old], TCFG, now=NOW)
    assert [c.call_id for c in due] == ["old", "hit"] or {c.call_id for c in due} == {"old", "hit"}
    assert "new" not in {c.call_id for c in due}


def test_the_number_of_refreshes_is_capped() -> None:
    calls = [
        record(
            "web_search",
            call_id=f"c{i}",
            fingerprint=f"{i:016d}",
            started=NOW - timedelta(hours=i + 1),
        )
        for i in range(6)
    ]
    assert len(select_due(calls, TCFG, now=NOW)) == TCFG.max_refreshes


def test_a_payload_digest_changes_only_when_the_data_does() -> None:
    a = record("news_sentiment", {"items": [1, 2]}, call_id="ca")
    same = record(
        "news_sentiment", {"items": [1, 2]}, call_id="cb", started=NOW + timedelta(minutes=3)
    )
    different = record("news_sentiment", {"items": [1, 2, 3]}, call_id="cc")
    assert payload_digest(a) == payload_digest(same)
    assert payload_digest(a) != payload_digest(different)
