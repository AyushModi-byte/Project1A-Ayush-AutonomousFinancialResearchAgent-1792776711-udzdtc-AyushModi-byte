"""Plan validation, PRD §20 lint and budget pruning (P23).

Every defect the validator is meant to catch is seeded into a plan that is otherwise valid, and the
test asserts the exact issue code - so a validator that goes quiet fails here.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from agent.plan_default import build_default_plan
from agent.plan_models import IssueCode, PlanContext, PlanDraft, PlanFlag
from agent.plan_validator import build_plan, covered_sections, fit_budget, validate_plan
from ara.models.enums import DocType, ReportFormat
from ara.models.memory import MemoryHit
from ara.models.planning import PlanGap, PlanStep, ResearchPlan
from tests.unit.plan_support import (
    CFG,
    NOW,
    POLICY,
    catalog,
    context,
    draft_dict,
    plan_of,
    step,
    step_dict,
)

PROFILE_QUERY = (
    "Create a comprehensive profile of Microsoft Corporation including business overview."
)


async def base() -> tuple[PlanContext, ResearchPlan]:
    _, _, ctx = await context(PROFILE_QUERY)
    return ctx, build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)


def check(plan: ResearchPlan, ctx: PlanContext) -> Any:
    return validate_plan(plan, ctx, CFG, POLICY)


def replace_steps(plan: ResearchPlan, steps: list[PlanStep], **kw: Any) -> ResearchPlan:
    return ResearchPlan(
        plan_id=plan.plan_id,
        steps=tuple(steps),
        created_at=plan.created_at,
        rationale=plan.rationale,
        est_total_calls=sum(s.est_calls for s in steps),
        gaps=kw.get("gaps", plan.gaps),
    )


def hit(record_id: str, ticker: str, **kw: Any) -> MemoryHit:
    base_kw: dict[str, Any] = {
        "record_id": record_id,
        "rerank_score": 0.9,
        "tier": 1,
        "age_days": 10.0,
        "content_preview": "text",
        "ticker": ticker,
        "source_type": DocType.COMPANY_PROFILE,
        "verified": True,
        "effective_confidence": 0.9,
    }
    base_kw.update(kw)
    return MemoryHit(**base_kw)


# ---------------------------------------- the base is clean
async def test_the_reference_plan_has_no_errors_and_no_warnings() -> None:
    ctx, plan = await base()
    report = check(plan, ctx)
    assert report.ok
    assert report.issues == ()


# ---------------------------------------- structure (build_plan)
def draft(*steps: dict[str, Any]) -> PlanDraft:
    return PlanDraft.model_validate(draft_dict(list(steps)))


def built(*steps: dict[str, Any]) -> frozenset[IssueCode]:
    plan, report = build_plan(draft(*steps), plan_id="plan-x", created_at=NOW)
    assert plan is None
    return report.codes()


def test_a_plan_with_no_steps_is_rejected() -> None:
    plan, report = build_plan(PlanDraft(rationale="x", steps=()), plan_id="plan-x", created_at=NOW)
    assert plan is None
    assert report.codes() == {IssueCode.NO_STEPS}


def test_a_repeated_step_id_is_caught() -> None:
    assert IssueCode.DUPLICATE_ID in built(
        step_dict("s1", ["web_search"]), step_dict("s1", ["web_search"])
    )


def test_a_dependency_on_a_missing_step_is_caught() -> None:
    codes = built(step_dict("s1", ["web_search"], depends_on=["s9"]))
    assert IssueCode.UNKNOWN_DEPENDENCY in codes


def test_a_step_depending_on_itself_is_caught() -> None:
    assert IssueCode.SELF_DEPENDENCY in built(step_dict("s1", ["web_search"], depends_on=["s1"]))


def test_a_cycle_is_caught_as_a_dependency_that_is_not_earlier() -> None:
    codes = built(
        step_dict("s1", ["web_search"], depends_on=["s2"]),
        step_dict("s2", ["web_search"], depends_on=["s1"]),
    )
    assert IssueCode.DEPENDENCY_ORDER in codes


def test_a_memory_claim_without_a_rationale_is_a_schema_issue() -> None:
    codes = built(step_dict("s1", ["company_profile"], satisfiable_from_memory=True))
    assert IssueCode.SCHEMA in codes


def test_a_well_formed_draft_builds_a_plan() -> None:
    plan, report = build_plan(
        draft(step_dict("s1", ["web_search"]), step_dict("s2", ["web_search"], depends_on=["s1"])),
        plan_id="plan-x",
        created_at=NOW,
    )
    assert plan is not None
    assert report.ok
    assert plan.est_total_calls == 2


# ---------------------------------------- tools
async def test_a_tool_that_does_not_exist_is_an_error() -> None:
    ctx, plan = await base()
    steps = list(plan.steps)
    steps[0] = steps[0].model_copy(update={"tool_candidates": ("bloomberg_terminal", "web_search")})
    report = check(replace_steps(plan, steps), ctx)
    assert IssueCode.UNKNOWN_TOOL in report.codes()
    assert not report.ok


async def test_a_step_whose_every_tool_is_disabled_is_an_error() -> None:
    _, _, ctx = await context(
        PROFILE_QUERY,
        cat=catalog(unavailable=("company_profile", "sec_filing_search", "web_search")),
    )
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    report = check(plan, ctx)
    errors = [i for i in report.errors if i.code is IssueCode.NO_USABLE_TOOL]
    assert errors
    assert errors[0].step_id == "s1"


async def test_one_disabled_candidate_among_usable_ones_is_only_a_warning() -> None:
    _, _, ctx = await context(PROFILE_QUERY, cat=catalog(unavailable=("web_search",)))
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    report = check(plan, ctx)
    assert IssueCode.UNAVAILABLE_TOOL in report.codes()
    assert report.ok


async def test_every_circuit_open_is_a_warning_not_an_error() -> None:
    _, _, ctx = await context(
        PROFILE_QUERY,
        cat=catalog(open_circuits=("company_profile", "sec_filing_search", "web_search")),
    )
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    report = check(plan, ctx)
    assert any(
        i.code is IssueCode.UNAVAILABLE_TOOL and "circuit" in i.message for i in report.warnings
    )
    assert report.ok


# ---------------------------------------- budget
async def test_a_plan_over_the_call_budget_is_an_error_naming_both_numbers() -> None:
    _, _, ctx = await context(PROFILE_QUERY, calls=5)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    [issue] = [i for i in check(plan, ctx).errors if i.code is IssueCode.BUDGET_CALLS]
    assert "expects 8" in issue.message
    assert "5 remain" in issue.message


async def test_the_call_budget_boundary_is_inclusive() -> None:
    _, _, ctx = await context(PROFILE_QUERY, calls=8)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    assert plan.est_total_calls == 8
    assert IssueCode.BUDGET_CALLS not in check(plan, ctx).codes()


async def test_a_plan_over_the_step_limit_is_an_error() -> None:
    _, _, ctx = await context(PROFILE_QUERY, steps=3)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    assert IssueCode.BUDGET_STEPS in check(plan, ctx).codes()


async def test_a_step_memory_can_answer_costs_no_calls() -> None:
    _, _, ctx = await context(PROFILE_QUERY, calls=8, hits=(hit("rec-aaaa", "MSFT"),))
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    steps = [s.model_copy(update={"est_calls": 6}) if s.step_id == "s1" else s for s in plan.steps]
    heavy = replace_steps(plan, steps)
    assert IssueCode.BUDGET_CALLS in check(heavy, ctx).codes()
    steps[0] = steps[0].model_copy(
        update={"satisfiable_from_memory": True, "memory_rationale": "memory holds rec-aaaa"}
    )
    assert IssueCode.BUDGET_CALLS not in check(replace_steps(plan, steps), ctx).codes()


# ---------------------------------------- report step and coverage
async def test_a_plan_without_a_report_step_is_an_error() -> None:
    ctx, plan = await base()
    report = check(replace_steps(plan, [s for s in plan.steps if s.step_id != "report"]), ctx)
    assert IssueCode.NO_REPORT_STEP in report.codes()


async def test_the_report_step_must_be_last() -> None:
    ctx, plan = await base()
    steps = list(plan.steps)
    steps[-2], steps[-1] = steps[-1], steps[-2]
    steps = [s.model_copy(update={"depends_on": ()}) for s in steps]
    assert IssueCode.REPORT_NOT_LAST in check(replace_steps(plan, steps), ctx).codes()


async def test_a_required_section_nobody_produces_is_an_error() -> None:
    ctx, plan = await base()
    steps = [s for s in plan.steps if "financial_analysis" not in s.target_sections]
    steps = [
        s.model_copy(
            update={"depends_on": tuple(d for d in s.depends_on if d in {x.step_id for x in steps})}
        )
        for s in steps
    ]
    report = check(replace_steps(plan, steps), ctx)
    [issue] = [i for i in report.errors if i.code is IssueCode.SECTION_UNCOVERED]
    assert "financial_analysis" in issue.message


async def test_a_declared_gap_satisfies_coverage() -> None:
    ctx, plan = await base()
    steps = [s for s in plan.steps if "financial_analysis" not in s.target_sections]
    steps = [
        s.model_copy(
            update={"depends_on": tuple(d for d in s.depends_on if d in {x.step_id for x in steps})}
        )
        for s in steps
    ]
    gap = PlanGap(section="financial_analysis", reason="no structured source for this company")
    assert (
        IssueCode.SECTION_UNCOVERED
        not in check(replace_steps(plan, steps, gaps=(gap,)), ctx).codes()
    )


async def test_a_step_whose_tools_cannot_produce_its_section_does_not_cover_it() -> None:
    ctx, plan = await base()
    steps = [
        s.model_copy(update={"tool_candidates": ("calculation_engine",)})
        if s.step_id == "s1"
        else s
        for s in plan.steps
    ]
    report = check(replace_steps(plan, steps), ctx)
    assert IssueCode.SECTION_UNPRODUCIBLE in report.codes()
    assert "company_overview" not in covered_sections(replace_steps(plan, steps), CFG)
    assert IssueCode.SECTION_UNCOVERED in report.codes()


async def test_composed_sections_count_as_covered_when_a_report_step_exists() -> None:
    _, plan = await base()
    covered = covered_sections(plan, CFG)
    assert {"executive_summary", "scope_and_assumptions", "sources"} <= covered


# ---------------------------------------- memory
async def test_a_memory_claim_with_no_recalled_record_is_an_error() -> None:
    ctx, plan = await base()
    steps = [
        s.model_copy(
            update={
                "satisfiable_from_memory": True,
                "memory_rationale": "we researched it before",
                "subject_tickers": ("MSFT",),
            }
        )
        if s.step_id == "s1"
        else s
        for s in plan.steps
    ]
    report = check(replace_steps(plan, steps), ctx)
    assert IssueCode.MEMORY_UNSUPPORTED in report.codes()


async def test_a_memory_claim_for_a_tool_memory_cannot_replace_is_an_error() -> None:
    ctx, plan = await base()
    steps = [
        s.model_copy(
            update={
                "satisfiable_from_memory": True,
                "memory_rationale": "rec-aaaa",
                "subject_tickers": ("MSFT",),
            }
        )
        if s.step_id == "s2"
        else s
        for s in plan.steps
    ]
    report = check(replace_steps(plan, steps), ctx)
    assert IssueCode.MEMORY_NOT_SUBSTITUTABLE in report.codes()


async def test_a_memory_claim_must_cite_a_qualifying_record() -> None:
    _, _, ctx = await context(PROFILE_QUERY, hits=(hit("rec-aaaa", "MSFT"),))
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)

    def claim(rationale: str) -> ResearchPlan:
        steps = [
            s.model_copy(update={"satisfiable_from_memory": True, "memory_rationale": rationale})
            if s.step_id == "s1"
            else s
            for s in plan.steps
        ]
        return replace_steps(plan, steps)

    assert IssueCode.MEMORY_UNSUPPORTED in check(claim("memory has it"), ctx).codes()
    assert IssueCode.MEMORY_UNSUPPORTED not in check(claim("rec-aaaa is on file"), ctx).codes()


# ---------------------------------------- duplicates
async def test_an_exact_duplicate_step_is_an_error_and_a_near_duplicate_a_warning() -> None:
    ctx, plan = await base()
    first = plan.steps[1]
    twin = first.model_copy(update={"step_id": "s9", "depends_on": ()})
    near = first.model_copy(
        update={"step_id": "s8", "depends_on": (), "objective": first.objective + " now"}
    )
    steps = [*plan.steps[:-1], near, twin, plan.steps[-1]]
    report = check(replace_steps(plan, steps), ctx)
    assert any(
        i.code is IssueCode.DUPLICATE_STEP and i.step_id in {"s8", "s9"} for i in report.errors
    )
    assert IssueCode.NEAR_DUPLICATE in report.codes()


# ---------------------------------------- PRD §20 lint
def numeric_web_plan(**kw: Any) -> ResearchPlan:
    return plan_of(
        step(
            "s1",
            ("web_search", "financial_data_api"),
            objective="Find the company's revenue and operating margin for the last year",
            **kw,
        ),
        step("s2", ("report_generator",), depends_on=("s1",)),
    )


async def test_web_search_first_for_numbers_a_structured_tool_supplies_is_flagged() -> None:
    ctx, _ = await base()
    report = check(numeric_web_plan(), ctx)
    [issue] = [i for i in report.warnings if i.code is IssueCode.WEB_FOR_STRUCTURED]
    assert "financial_data_api" in issue.message


async def test_a_tool_rationale_justifies_web_search_for_numbers() -> None:
    ctx, _ = await base()
    report = check(numeric_web_plan(tool_rationale="consensus is not in filings"), ctx)
    assert IssueCode.WEB_FOR_STRUCTURED not in report.codes()


async def test_numeric_claims_without_a_verifying_step_are_flagged() -> None:
    ctx, _ = await base()
    plan = plan_of(
        step(
            "s1",
            ("financial_data_api", "sec_filing_search"),
            objective="Retrieve revenue and net income",
        ),
        step("s2", ("report_generator",), depends_on=("s1",)),
    )
    assert IssueCode.NO_VERIFICATION in check(plan, ctx).codes()
    verified = plan_of(
        plan.steps[0],
        step("s2", ("fact_checker", "financial_data_api"), depends_on=("s1",)),
        step("s3", ("report_generator",), depends_on=("s1", "s2")),
    )
    assert IssueCode.NO_VERIFICATION not in check(verified, ctx).codes()


async def test_too_many_web_first_steps_is_over_reliance() -> None:
    ctx, _ = await base()
    plan = plan_of(
        step(
            "s1",
            ("web_search", "news_sentiment"),
            objective="Search the web for background on the company",
        ),
        step("s2", ("web_search", "news_sentiment"), objective="Search the web for recent events"),
        step(
            "s3", ("web_search", "news_sentiment"), objective="Search the web for competitor news"
        ),
        step("s4", ("company_profile", "sec_filing_search"), objective="Establish the profile"),
        step("s5", ("report_generator",), depends_on=("s1",)),
    )
    assert IssueCode.WEB_OVERRELIANCE in check(plan, ctx).codes()


async def test_pulling_a_single_ratio_where_statements_are_needed_is_flagged() -> None:
    ctx, _ = await base()
    plan = plan_of(
        step(
            "s1",
            ("financial_data_api", "sec_filing_search"),
            objective="Fetch just the P/E ratio for the company",
        ),
        step("s2", ("report_generator",), depends_on=("s1",)),
    )
    [issue] = [i for i in check(plan, ctx).warnings if i.code is IssueCode.WRONG_GRANULARITY]
    assert issue.step_id == "s1"


async def test_ignoring_a_qualifying_memory_record_is_flagged() -> None:
    _, _, ctx = await context(PROFILE_QUERY, hits=(hit("rec-aaaa", "MSFT"),))
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    report = check(plan, ctx)
    assert any(i.code is IssueCode.IGNORED_MEMORY and i.step_id == "s1" for i in report.warnings)


async def test_a_step_with_a_single_usable_tool_is_flagged() -> None:
    ctx, _ = await base()
    plan = plan_of(
        step("s1", ("web_search",), objective="Find background on the company"),
        step("s2", ("report_generator",), depends_on=("s1",)),
    )
    assert IssueCode.FEW_CANDIDATES in check(plan, ctx).codes()


# ---------------------------------------- pruning
async def test_a_plan_that_fits_is_returned_unchanged() -> None:
    _, _, ctx = await context("Compare Apple and Microsoft", calls=45)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    again, pruned = fit_budget(plan, ctx, CFG)
    assert again is plan
    assert pruned == ()


async def test_pruning_removes_the_lowest_priority_steps_first() -> None:
    _, _, ctx = await context("Compare Apple and Microsoft", calls=18)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    assert plan.est_total_calls > 18
    fitted, pruned = fit_budget(plan, ctx, CFG)
    assert pruned
    assert sum(s.est_calls for s in fitted.steps) <= 18
    removed = {p.step_id: plan.step(p.step_id) for p in pruned}
    kept_priorities = [s.priority for s in fitted.steps if s.step_id != "report"]
    assert max(s.priority for s in removed.values()) >= max(kept_priorities)
    assert all(s.priority >= 2 for s in removed.values()) or min(
        s.priority for s in removed.values()
    ) >= min(kept_priorities)


async def test_the_report_step_is_never_pruned_and_loses_only_the_edges() -> None:
    _, _, ctx = await context("Compare Apple and Microsoft", calls=6)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    fitted, pruned = fit_budget(plan, ctx, CFG)
    assert fitted.steps[-1].step_id == "report"
    alive = {s.step_id for s in fitted.steps}
    assert set(fitted.steps[-1].depends_on) <= alive
    assert "report" not in {p.step_id for p in pruned}


async def test_pruned_dependents_go_with_their_dependency() -> None:
    _, _, ctx = await context("Create a comprehensive profile of Microsoft Corporation", calls=6)
    plan = plan_of(
        step(
            "s1",
            ("financial_data_api", "sec_filing_search"),
            priority=5,
            est_calls=4,
            target_sections=("financial_analysis",),
        ),
        step("s2", ("calculation_engine",), priority=1, est_calls=1, depends_on=("s1",)),
        step(
            "s3",
            ("company_profile", "sec_filing_search"),
            priority=1,
            est_calls=2,
            target_sections=("company_overview",),
        ),
        step(
            "s4",
            ("news_sentiment", "web_search"),
            priority=2,
            est_calls=2,
            target_sections=("key_developments",),
        ),
        # a second producer of financial_analysis, so s1 is not the only one and is not protected
        step(
            "s5",
            ("sec_filing_search", "web_search"),
            priority=1,
            est_calls=2,
            target_sections=("financial_analysis",),
        ),
        step(
            "report",
            ("report_generator",),
            priority=1,
            est_calls=1,
            depends_on=("s1", "s2", "s3", "s4", "s5"),
        ),
    )
    _, pruned = fit_budget(plan, ctx, CFG)
    ids = {p.step_id for p in pruned}
    assert {"s1", "s2"} <= ids  # s2 cannot run without s1
    assert any("depended on s1" in p.reason for p in pruned if p.step_id == "s2")


async def test_the_only_producer_of_a_required_section_is_pruned_last_and_the_gap_is_declared() -> (
    None
):
    _, _, ctx = await context("Create a comprehensive profile of Microsoft Corporation", calls=4)
    plan = plan_of(
        step(
            "s1",
            ("company_profile", "sec_filing_search"),
            priority=1,
            est_calls=2,
            target_sections=("company_overview",),
        ),
        step(
            "s2",
            ("financial_data_api", "sec_filing_search"),
            priority=1,
            est_calls=2,
            target_sections=("financial_analysis",),
        ),
        step(
            "s3",
            ("news_sentiment", "web_search"),
            priority=3,
            est_calls=2,
            target_sections=("key_developments",),
        ),
        step(
            "report", ("report_generator",), priority=1, est_calls=1, depends_on=("s1", "s2", "s3")
        ),
    )
    fitted, pruned = fit_budget(plan, ctx, CFG)
    # all three research steps are sole producers of required sections; the lowest priority goes
    assert next(p.step_id for p in pruned) == "s3"
    assert {g.section for g in fitted.gaps} >= {"key_developments"}
    assert all("call budget" in g.reason for g in fitted.gaps)


async def test_the_step_limit_prunes_too() -> None:
    _, _, ctx = await context("Compare Apple and Microsoft", calls=45, steps=6)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    fitted, pruned = fit_budget(plan, ctx, CFG)
    assert len(fitted.steps) <= 6
    assert all("step limit" in p.reason or "depended" in p.reason for p in pruned)


async def test_steps_already_done_are_never_pruned_and_cost_nothing() -> None:
    _, _, ctx = await context("Create a comprehensive profile of Microsoft Corporation", calls=3)
    plan = plan_of(
        step(
            "s1",
            ("company_profile", "sec_filing_search"),
            priority=5,
            est_calls=6,
            target_sections=("company_overview",),
        ),
        step(
            "s2",
            ("news_sentiment", "web_search"),
            priority=2,
            est_calls=2,
            target_sections=("key_developments",),
        ),
        step("report", ("report_generator",), est_calls=1, depends_on=("s1", "s2")),
    )
    fitted, pruned = fit_budget(plan, ctx, CFG, done=frozenset({"s1"}))
    assert "s1" in {s.step_id for s in fitted.steps}
    assert "s1" not in {p.step_id for p in pruned}


@pytest.mark.parametrize("calls", [40, 30, 24, 20, 16, 12, 9, 6, 3])
async def test_a_pruned_plan_always_validates_within_the_budget(calls: int) -> None:
    """Whatever the budget, pruning yields a valid plan whose gaps account for the loss."""
    _, _, ctx = await context("What's happening with the banks?", calls=calls)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    fitted, _ = fit_budget(plan, ctx, CFG)
    report = check(fitted, ctx)
    assert (
        IssueCode.BUDGET_CALLS not in report.codes() or sum(s.est_calls for s in fitted.steps) == 1
    )
    assert IssueCode.SECTION_UNCOVERED not in report.codes()
    assert fitted.steps[-1].step_id == "report"


def test_flags_are_plain_records() -> None:
    assert PlanFlag.model_fields["detail"].is_required()
    _ = Callable


# ---------------------------------------- boundaries and rules
STATEMENTS = ("financial_data_api", "sec_filing_search")


async def test_a_plan_with_exactly_the_step_limit_is_valid() -> None:
    _, _, ctx = await context(PROFILE_QUERY, steps=5)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    assert len(plan.steps) == 5
    assert IssueCode.BUDGET_STEPS not in check(plan, ctx).codes()


def twin_plan(first: str, second: str) -> ResearchPlan:
    return plan_of(
        step("s1", STATEMENTS, objective="Retrieve the statements", subject_tickers=(first,)),
        step("s2", STATEMENTS, objective="Retrieve the statements", subject_tickers=(second,)),
        step("s3", ("report_generator",), depends_on=("s1", "s2")),
    )


async def test_the_same_objective_for_different_companies_is_not_a_duplicate() -> None:
    ctx, _ = await base()
    assert IssueCode.DUPLICATE_STEP not in check(twin_plan("AAA", "BBB"), ctx).codes()
    assert IssueCode.DUPLICATE_STEP in check(twin_plan("AAA", "AAA"), ctx).codes()


def web_mix(web_first: int) -> ResearchPlan:
    steps = [
        step(
            f"s{i}",
            ("web_search", "news_sentiment")
            if i <= web_first
            else ("company_profile", "sec_filing_search"),
            objective=f"Background research number {i} on a different topic",
        )
        for i in range(1, 5)
    ]
    return plan_of(*steps, step("s5", ("report_generator",)))


async def test_web_over_reliance_needs_more_than_the_threshold_share() -> None:
    ctx, _ = await base()
    assert IssueCode.WEB_OVERRELIANCE not in check(web_mix(2), ctx).codes()  # exactly 50 %
    assert IssueCode.WEB_OVERRELIANCE in check(web_mix(3), ctx).codes()


async def test_a_sole_producer_is_kept_even_when_a_more_important_step_could_go() -> None:
    """Protection beats priority: the priority-5 sole producer stays, a priority-1 spare goes."""
    _, _, ctx = await context("Create a comprehensive profile of Microsoft Corporation", calls=8)
    plan = plan_of(
        step(
            "s1",
            ("company_profile", "sec_filing_search"),
            priority=5,
            est_calls=2,
            target_sections=("company_overview",),
        ),
        step("s2", STATEMENTS, priority=1, est_calls=2, target_sections=("financial_analysis",)),
        step(
            "s3",
            ("sec_filing_search", "web_search"),
            priority=1,
            est_calls=2,
            target_sections=("financial_analysis",),
        ),
        step(
            "s4",
            ("news_sentiment", "web_search"),
            priority=5,
            est_calls=2,
            target_sections=("key_developments",),
        ),
        step("report", ("report_generator",), est_calls=1, depends_on=("s1", "s2", "s3", "s4")),
    )
    fitted, pruned = fit_budget(plan, ctx, CFG)
    assert next(p.step_id for p in pruned) in {"s2", "s3"}  # a spare producer of financial_analysis
    assert {"s1", "s4"} <= {s.step_id for s in fitted.steps}


async def test_a_short_format_template_trims_the_default_plan_to_what_it_renders() -> None:
    _, _, full = await context(PROFILE_QUERY)
    _, _, brief = await context(PROFILE_QUERY, output_format=ReportFormat.EXECUTIVE_BRIEF)
    full_plan = build_default_plan(full, CFG, plan_id="plan-full", created_at=NOW)
    brief_plan = build_default_plan(brief, CFG, plan_id="plan-brief", created_at=NOW)
    rendered = {s.value for s in brief.template.section_names}
    for s in brief_plan.steps:
        sections = set(s.target_sections)
        assert not sections or sections & rendered, f"{s.step_id} targets nothing the brief renders"
    assert len(brief_plan.steps) < len(full_plan.steps)


async def test_a_per_company_step_depends_on_the_same_companys_step_not_all_of_them() -> None:
    _, _, ctx = await context("Produce a comprehensive risk assessment for Tesla and Apple")
    plan = build_default_plan(ctx, CFG, plan_id="plan-risk", created_at=NOW)
    by_id = {s.step_id: s for s in plan.steps}
    quantify = [
        s for s in plan.steps if s.objective.startswith("Quantify") and "risks" in s.objective
    ]
    assert len(quantify) == 2
    for s in quantify:
        [dep] = s.depends_on
        assert by_id[dep].subject_tickers == s.subject_tickers


async def test_declared_gaps_count_toward_accounted_sections_but_not_covered_ones() -> None:
    from agent.plan_models import ValidationReport
    from agent.plan_quality import assess_plan

    _, _, ctx = await context(PROFILE_QUERY)
    plan = build_default_plan(ctx, CFG, plan_id="plan-gap", created_at=NOW)
    steps = [s for s in plan.steps if "financial_analysis" not in s.target_sections]
    alive = {x.step_id for x in steps}
    steps = [
        s.model_copy(update={"depends_on": tuple(d for d in s.depends_on if d in alive)})
        for s in steps
    ]
    gap = PlanGap(section="financial_analysis", reason="declared")
    gapped = replace_steps(plan, steps, gaps=(gap,))
    quality = assess_plan(gapped, ValidationReport(), ctx, CFG, method="default", repairs=0)
    assert quality.declared_gaps == 1
    assert quality.covered_sections == quality.required_sections - 1
    assert quality.section_coverage == 1.0


# ---------------------------------------------------------------------------- entity coverage (P47)
BANKS = "What's happening with the banks?"


async def banks() -> tuple[PlanContext, ResearchPlan]:
    _, _, ctx = await context(BANKS)
    return ctx, build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)


async def test_the_template_plan_gives_every_bank_a_financial_step() -> None:
    ctx, plan = await banks()
    assert len([e for e in ctx.scope_entities if e.ticker]) == 6
    assert IssueCode.ENTITY_UNCOVERED not in check(plan, ctx).codes()


async def test_one_step_for_all_six_banks_is_an_error() -> None:
    ctx, plan = await banks()
    tickers = tuple(e.ticker for e in ctx.scope_entities if e.ticker)
    steps = [
        s.model_copy(update={"subject_tickers": tickers[:6]})
        if "financial_analysis" in s.target_sections
        else s
        for s in plan.steps
    ]
    issues = list(check(replace_steps(plan, steps), ctx).errors)
    assert any(i.code is IssueCode.ENTITY_UNCOVERED and "own" in i.message for i in issues)


async def test_a_step_the_gap_checker_added_may_name_every_bank() -> None:
    ctx, plan = await banks()
    tickers = tuple(e.ticker for e in ctx.scope_entities if e.ticker)
    added = plan.steps[0].model_copy(
        update={
            "step_id": "sig_restatement",
            "target_sections": ("financial_analysis",),
            "subject_tickers": tickers,
            "depends_on": (),
        }
    )
    report = check(replace_steps(plan, [*plan.steps, added]), ctx)
    assert not [i for i in report.errors if i.code is IssueCode.ENTITY_UNCOVERED]


async def test_a_bank_with_no_step_of_its_own_is_a_named_warning() -> None:
    ctx, plan = await banks()
    dropped = next(e for e in ctx.scope_entities if e.ticker)
    steps = [
        s
        for s in plan.steps
        if not (
            "financial_analysis" in s.target_sections and s.subject_tickers == (dropped.ticker,)
        )
    ]
    steps = [
        s.model_copy(
            update={"depends_on": tuple(d for d in s.depends_on if d in {x.step_id for x in steps})}
        )
        for s in steps
    ]
    report = check(replace_steps(plan, steps), ctx)
    assert IssueCode.ENTITY_UNCOVERED not in {i.code for i in report.errors}
    [issue] = [i for i in report.warnings if i.code is IssueCode.ENTITY_UNCOVERED]
    assert dropped.ticker in issue.message


async def test_a_comparison_is_not_held_to_one_step_per_company() -> None:
    _, _, ctx = await context("Compare Microsoft and Apple revenue growth")
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    assert IssueCode.ENTITY_UNCOVERED not in check(plan, ctx).codes()


# ---------------------------------------------------------------------------- token fitting (P47)
def with_tokens(ctx: PlanContext, tokens: int | None) -> PlanContext:
    return ctx.model_copy(
        update={"budget": ctx.budget.model_copy(update={"tokens_remaining": tokens})}
    )


async def test_a_plan_that_fits_the_token_allowance_is_left_alone() -> None:
    ctx, plan = await banks()
    kept, pruned = fit_budget(plan, with_tokens(ctx, 200_000), CFG)
    assert not pruned
    assert kept == plan


async def test_without_a_token_figure_the_plan_is_not_fitted_to_tokens() -> None:
    ctx, plan = await banks()
    _, pruned = fit_budget(plan, with_tokens(ctx, None), CFG)
    assert not pruned


async def test_a_small_token_allowance_removes_the_least_important_steps_and_names_them() -> None:
    ctx, plan = await banks()
    _, pruned = fit_budget(plan, with_tokens(ctx, 90_000), CFG)
    assert pruned
    assert all("token budget" in p.reason for p in pruned)
    assert any("Retrieve" in p.objective for p in pruned)
    first = pruned[0]
    assert first.step_id == next(s.step_id for s in plan.steps if "verify" in s.objective.lower())


async def test_the_last_banks_go_first_so_the_first_banks_keep_their_steps() -> None:
    ctx, plan = await banks()
    kept, pruned = fit_budget(plan, with_tokens(ctx, 80_000), CFG)
    kept_tickers = [t for s in kept.steps for t in s.subject_tickers]
    assert kept_tickers[:2] == ["JPM", "BAC"]
    assert len(pruned) >= 3
    assert "MS" not in kept_tickers
