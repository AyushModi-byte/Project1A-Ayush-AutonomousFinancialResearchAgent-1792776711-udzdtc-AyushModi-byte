"""Request intake and depth-scaled budgets (P21; PRD §7, FR-007)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from agent.intake import MAX_QUERY_CHARS, BudgetPlan, build_request, plan_budget
from ara.budget import TaskBudget
from ara.config import load_budgets_config
from ara.errors import ConfigError, InvalidRequestError
from ara.models.enums import QueryType, ReportFormat, Stakeholder, Urgency
from ara.models.planning import SLA_MINUTES, Request
from tests.unit.query_support import NOW, FixedClock, config

CFG = config()
BUDGETS = load_budgets_config()


def make(query: str = "Profile Microsoft", **kwargs: Any) -> Request:
    return build_request(query, config=CFG, budgets=BUDGETS, clock=FixedClock(), **kwargs)


def plan(query_type: QueryType, **kwargs: Any) -> tuple[TaskBudget, BudgetPlan]:
    return plan_budget(make(**kwargs), query_type, config=CFG, budgets=BUDGETS, clock=FixedClock())


# ---------------------------------------------------------------------------- build_request
@pytest.mark.parametrize(
    ("urgency", "seconds", "minutes"),
    [(Urgency.STANDARD, 4 * 3600, 240), (Urgency.URGENT, 3600, 60), (Urgency.CRITICAL, 1800, 30)],
)
def test_urgency_sets_the_sla_and_the_deadline(
    urgency: Urgency, seconds: int, minutes: int
) -> None:
    request = make(urgency=urgency)
    assert request.deadline == NOW + timedelta(seconds=seconds)
    assert request.sla_minutes == minutes == SLA_MINUTES[urgency]
    assert BUDGETS.sla_seconds(urgency.value) == seconds  # config and model agree


def test_defaults_are_standard_urgency_full_report_interactive() -> None:
    request = make()
    assert (request.urgency, request.output_format, request.interactive) == (
        Urgency.STANDARD,
        ReportFormat.FULL_REPORT,
        True,
    )
    assert request.received_at == NOW
    assert request.stakeholder is None


@pytest.mark.parametrize(
    ("stakeholder", "fmt"),
    [
        (Stakeholder.PORTFOLIO_MANAGER, ReportFormat.FULL_REPORT),
        (Stakeholder.RISK_OFFICER, ReportFormat.RISK_ALERT),
        (Stakeholder.CLIENT_RELATIONSHIP_MANAGER, ReportFormat.EXECUTIVE_BRIEF),
    ],
)
def test_the_stakeholders_usual_format_applies_only_when_none_is_given(
    stakeholder: Stakeholder, fmt: ReportFormat
) -> None:
    assert make(stakeholder=stakeholder).output_format is fmt
    explicit = make(stakeholder=stakeholder, output_format=ReportFormat.DATA_TABLE)
    assert explicit.output_format is ReportFormat.DATA_TABLE


def test_every_report_format_is_accepted() -> None:
    for fmt in ReportFormat:
        assert make(output_format=fmt).output_format is fmt


def test_non_interactive_mode_is_recorded() -> None:
    assert make(interactive=False).interactive is False


def test_the_query_is_trimmed_and_stripped_of_control_characters() -> None:
    assert make("  Profile\x00 Microsoft\x07\n ").query == "Profile  Microsoft"


def test_newlines_and_tabs_survive() -> None:
    assert make("Line one\nLine\ttwo").query == "Line one\nLine\ttwo"


@pytest.mark.parametrize("query", ["", "   ", "\x00\x01\n"])
def test_an_empty_query_is_rejected_with_advice(query: str) -> None:
    with pytest.raises(InvalidRequestError, match="empty"):
        make(query)


def test_an_oversized_query_is_rejected_with_the_limit() -> None:
    with pytest.raises(InvalidRequestError, match=str(MAX_QUERY_CHARS)):
        make("x" * (MAX_QUERY_CHARS + 1))
    assert make("x" * MAX_QUERY_CHARS).query


def test_the_limit_matches_the_request_model() -> None:
    too_long = "x" * (MAX_QUERY_CHARS + 1)
    with pytest.raises(ValueError, match="at most"):
        Request(query=too_long, received_at=NOW)
    assert Request(query="x" * MAX_QUERY_CHARS, received_at=NOW)


def test_an_urgency_with_no_sla_is_a_configuration_error() -> None:
    broken = BUDGETS.model_copy(update={"urgency_sla_seconds": {"standard": 14400}})
    with pytest.raises(ConfigError, match="urgent"):
        build_request("x", config=CFG, budgets=broken, clock=FixedClock(), urgency=Urgency.URGENT)


# ---------------------------------------------------------------------------- plan_budget
def test_a_standard_full_report_gets_the_full_configured_cap() -> None:
    task, info = plan(QueryType.FULL_REPORT)
    cap = BUDGETS.logical_call_cap("single_company_full")
    assert info.report_type == "single_company_full"
    assert info.base_logical_calls == info.logical_calls == cap
    assert info.depth_factor == 1.0
    assert task.budgets.max_logical_calls == cap
    assert task.budgets.max_tokens == BUDGETS.task_token_budget


def test_a_shorter_format_and_a_tighter_sla_each_take_a_share() -> None:
    _, standard = plan(QueryType.COMPARISON)
    _, brief = plan(QueryType.COMPARISON, output_format=ReportFormat.EXECUTIVE_BRIEF)
    _, urgent = plan(QueryType.COMPARISON, urgency=Urgency.URGENT)
    _, both = plan(
        QueryType.COMPARISON, output_format=ReportFormat.EXECUTIVE_BRIEF, urgency=Urgency.URGENT
    )
    assert standard.logical_calls > brief.logical_calls > both.logical_calls
    assert standard.logical_calls > urgent.logical_calls
    assert both.depth_factor == pytest.approx(0.6 * 0.75)
    assert both.max_tokens < brief.max_tokens < standard.max_tokens


def test_scaling_never_exceeds_the_configured_cap_or_the_token_budget() -> None:
    for query_type in QueryType:
        for fmt in ReportFormat:
            for urgency in Urgency:
                task, info = plan(query_type, output_format=fmt, urgency=urgency)
                assert 1 <= info.logical_calls <= info.base_logical_calls
                assert info.logical_calls >= min(
                    CFG.intake.min_logical_calls, info.base_logical_calls
                )
                assert CFG.intake.min_tokens <= info.max_tokens <= BUDGETS.task_token_budget
                assert info.max_attempts >= info.logical_calls
                assert task.budgets.max_logical_calls == info.logical_calls


def test_attempts_keep_the_configured_multiplier_over_calls() -> None:
    _, info = plan(QueryType.COMPARISON)
    assert info.max_attempts == int(info.logical_calls * BUDGETS.attempt_multiplier)


def test_the_deadline_is_the_requests_own() -> None:
    task, info = plan(QueryType.EARNINGS, urgency=Urgency.CRITICAL)
    assert task.budgets.deadline == NOW + timedelta(seconds=1800)
    assert info.sla_seconds == 1800


def test_the_budget_is_usable_by_the_governor() -> None:
    task, _ = plan(QueryType.COMPANY_PROFILE)
    task.begin_call()
    task.begin_attempt()
    assert task.budgets.logical_calls_used == 1
    assert task.budgets.attempts_used == 1


def test_every_query_type_maps_to_a_cap_that_exists_in_budgets_yaml() -> None:
    for query_type in QueryType:
        assert BUDGETS.logical_call_cap(CFG.intake.report_type[query_type]) >= 1


def test_a_mapped_report_type_missing_from_budgets_yaml_is_a_configuration_error() -> None:
    broken = BUDGETS.model_copy(update={"logical_call_caps": {"single_company_brief": 20}})
    with pytest.raises(ConfigError, match="single_company_full"):
        plan_budget(make(), QueryType.FULL_REPORT, config=CFG, budgets=broken, clock=FixedClock())


def test_a_cap_below_the_floor_is_still_a_ceiling() -> None:
    """The minimum-calls floor must never lift a run above its configured cap."""
    tiny = BUDGETS.model_copy(
        update={"logical_call_caps": dict.fromkeys(BUDGETS.logical_call_caps, 3)}
    )
    _, info = plan_budget(
        make(), QueryType.FULL_REPORT, config=CFG, budgets=tiny, clock=FixedClock()
    )
    assert info.logical_calls == 3 == info.base_logical_calls
