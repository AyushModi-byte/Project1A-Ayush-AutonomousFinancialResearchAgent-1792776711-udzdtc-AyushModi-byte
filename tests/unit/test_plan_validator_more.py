"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from agent.plan_default import build_default_plan
from agent.plan_fit import fit_budget
from agent.plan_models import IssueCode, PlanFlag
from ara.models.enums import ReportFormat
from ara.models.planning import PlanGap
from tests.unit.plan_support import (
    CFG,
    NOW,
    context,
    plan_of,
    step,
)
from tests.unit.test_plan_validator_support import (
    PROFILE_QUERY,
    STATEMENTS,
    banks,
    base,
    check,
    replace_steps,
    twin_plan,
    web_mix,
    with_tokens,
)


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


async def test_a_plan_with_exactly_the_step_limit_is_valid() -> None:
    _, _, ctx = await context(PROFILE_QUERY, steps=5)
    plan = build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)
    assert len(plan.steps) == 5
    assert IssueCode.BUDGET_STEPS not in check(plan, ctx).codes()


async def test_the_same_objective_for_different_companies_is_not_a_duplicate() -> None:
    ctx, _ = await base()
    assert IssueCode.DUPLICATE_STEP not in check(twin_plan("AAA", "BBB"), ctx).codes()
    assert IssueCode.DUPLICATE_STEP in check(twin_plan("AAA", "AAA"), ctx).codes()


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
