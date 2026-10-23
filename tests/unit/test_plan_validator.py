"""Plan validation, PRD §20 lint and budget pruning (P23).

Every defect the validator is meant to catch is seeded into a plan that is otherwise valid, and the
test asserts the exact issue code - so a validator that goes quiet fails here.
"""

from __future__ import annotations

from agent.plan_default import build_default_plan
from agent.plan_fit import fit_budget
from agent.plan_models import IssueCode, PlanDraft
from agent.plan_validator import build_plan, covered_sections
from ara.models.planning import PlanGap, ResearchPlan
from tests.unit.plan_support import (
    CFG,
    NOW,
    catalog,
    context,
    plan_of,
    step,
    step_dict,
)
from tests.unit.test_plan_validator_support import (
    PROFILE_QUERY,
    base,
    built,
    check,
    draft,
    hit,
    numeric_web_plan,
    replace_steps,
)


# ---------------------------------------- the base is clean
async def test_the_reference_plan_has_no_errors_and_no_warnings() -> None:
    ctx, plan = await base()
    report = check(plan, ctx)
    assert report.ok
    assert report.issues == ()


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
