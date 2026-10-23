"""Shared helpers and fixtures for test_plan_validator and its parts (split in P57)."""

from __future__ import annotations

from typing import Any

from agent.plan_default import build_default_plan
from agent.plan_models import IssueCode, PlanContext, PlanDraft
from agent.plan_validator import build_plan, validate_plan
from ara.models.enums import DocType
from ara.models.memory import MemoryHit
from ara.models.planning import PlanStep, ResearchPlan
from tests.unit.plan_support import (
    CFG,
    NOW,
    POLICY,
    context,
    draft_dict,
    plan_of,
    step,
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


# ---------------------------------------- structure (build_plan)
def draft(*steps: dict[str, Any]) -> PlanDraft:
    return PlanDraft.model_validate(draft_dict(list(steps)))


def built(*steps: dict[str, Any]) -> frozenset[IssueCode]:
    plan, report = build_plan(draft(*steps), plan_id="plan-x", created_at=NOW)
    assert plan is None
    return report.codes()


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


# ---------------------------------------- boundaries and rules
STATEMENTS = ("financial_data_api", "sec_filing_search")


def twin_plan(first: str, second: str) -> ResearchPlan:
    return plan_of(
        step("s1", STATEMENTS, objective="Retrieve the statements", subject_tickers=(first,)),
        step("s2", STATEMENTS, objective="Retrieve the statements", subject_tickers=(second,)),
        step("s3", ("report_generator",), depends_on=("s1", "s2")),
    )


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


# ---------------------------------------------------------------------------- entity coverage (P47)
BANKS = "What's happening with the banks?"


async def banks() -> tuple[PlanContext, ResearchPlan]:
    _, _, ctx = await context(BANKS)
    return ctx, build_default_plan(ctx, CFG, plan_id="plan-test", created_at=NOW)


# ---------------------------------------------------------------------------- token fitting (P47)
def with_tokens(ctx: PlanContext, tokens: int | None) -> PlanContext:
    return ctx.model_copy(
        update={"budget": ctx.budget.model_copy(update={"tokens_remaining": tokens})}
    )


__all__ = [
    "BANKS",
    "PROFILE_QUERY",
    "STATEMENTS",
    "banks",
    "base",
    "built",
    "check",
    "draft",
    "hit",
    "numeric_web_plan",
    "replace_steps",
    "twin_plan",
    "web_mix",
    "with_tokens",
]
