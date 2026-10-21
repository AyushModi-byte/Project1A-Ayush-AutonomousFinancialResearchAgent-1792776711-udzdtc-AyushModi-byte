"""Shared helpers for the planner tests (P23).

The tool catalog is built from the REAL tool manifest (ids and fallback chains), the templates are
the real report templates, and entity resolution uses the real recorded SEC table. Only the model
is a double (:class:`~tests.unit.query_support.ScriptedLLM`).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from agent.plan_config import PlanningConfig, load_planning_config
from agent.plan_context import build_context
from agent.plan_models import PlanContext, PlanDraft, ToolCatalog, ToolInfo
from agent.planner import Planner
from agent.query_config import load_query_analysis_config
from agent.query_models import AnalysisResult
from ara.config import load_budgets_config
from ara.models.enums import BreakerState
from ara.models.memory import MemoryHit
from ara.models.planning import Budgets, PlanStep, Request, ResearchPlan
from memory.episodic_models import RankedHint
from memory.recall_policy import SubstitutionPolicy, load_recall_policy
from tests.unit.disambig_support import disambiguator
from tests.unit.query_support import FixedClock, ScriptedLLM, analyzer, request
from tools.manifest import load_manifest

CFG: PlanningConfig = load_planning_config()
POLICY: SubstitutionPolicy = load_recall_policy().substitution
NOW = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)


def catalog(
    *, unavailable: tuple[str, ...] = (), open_circuits: tuple[str, ...] = ()
) -> ToolCatalog:
    """Every manifest tool available, except those named; with chosen circuits open."""
    manifest = load_manifest()
    return ToolCatalog(
        tools={
            name: ToolInfo(
                name=name,
                available=name not in unavailable,
                fallbacks=tuple(manifest.tools[name].fallbacks or ()),
                breaker=BreakerState.OPEN if name in open_circuits else BreakerState.CLOSED,
            )
            for name in manifest.names
        }
    )


def budgets(calls: int = 40, steps: int = 30, used: int = 0) -> Budgets:
    return Budgets(
        max_logical_calls=calls,
        max_attempts=calls * 2,
        max_tokens=500_000,
        max_steps=steps,
        logical_calls_used=used,
    )


def cap_for(analysis: AnalysisResult) -> int:
    cfg = load_query_analysis_config()
    return load_budgets_config().logical_call_cap(
        cfg.intake.report_type[analysis.profile.query_type]
    )


async def context(
    query: str,
    *,
    llm: ScriptedLLM | None = None,
    calls: int | None = None,
    steps: int = 30,
    cat: ToolCatalog | None = None,
    hits: tuple[MemoryHit, ...] = (),
    hints: tuple[RankedHint, ...] = (),
    interactive: bool = False,
    **req: Any,
) -> tuple[Request, AnalysisResult, PlanContext]:
    """Analyse and disambiguate ``query`` on the rule path, then build the planning context."""
    request_ = request(query, interactive=interactive, **req)
    analysis = await analyzer(llm).analyze(request_)
    record = disambiguator().decide(request_, analysis)
    ctx = build_context(
        request=request_,
        profile=analysis.profile,
        config=CFG,
        catalog=cat or catalog(),
        budgets=budgets(calls or cap_for(analysis), steps),
        record=record,
        memory_hits=hits,
        hints=hints,
    )
    return request_, analysis, ctx


def planner(llm: ScriptedLLM | None = None, **kwargs: Any) -> Planner:
    return Planner(llm=llm, config=CFG, recall_policy=POLICY, clock=FixedClock(), **kwargs)


def llm(*replies: Any) -> ScriptedLLM:
    """A scripted planning model (task class ``reason``)."""
    return ScriptedLLM(*replies, task="reason")


def step_dict(step_id: str, tools: list[str], **kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "step_id": step_id,
        "objective": f"Do the work of {step_id}",
        "tool_candidates": tools,
        "expected_output": "Findings with sources",
        "depends_on": [],
        "success_criteria": "Findings are sourced",
        "priority": 2,
        "est_calls": 1,
        "target_sections": [],
        "tool_rationale": None,
        "subject_tickers": [],
        "satisfiable_from_memory": False,
        "memory_rationale": None,
    }
    base.update(kw)
    return base


def draft_dict(steps: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
    return {
        "rationale": kw.pop("rationale", "A scripted plan"),
        "steps": steps,
        "gaps": kw.pop("gaps", []),
    }


def plan_of(*steps: PlanStep, gaps: tuple[Any, ...] = ()) -> ResearchPlan:
    return ResearchPlan(
        plan_id="plan-test",
        steps=steps,
        created_at=NOW,
        rationale="test",
        est_total_calls=sum(s.est_calls for s in steps),
        gaps=gaps,
    )


def step(step_id: str, tools: tuple[str, ...], **kw: Any) -> PlanStep:
    base: dict[str, Any] = {
        "objective": f"Do the work of {step_id}",
        "expected_output": "Findings",
        "success_criteria": "Sourced",
        "priority": 2,
        "est_calls": 1,
    }
    base.update(kw)
    return PlanStep(step_id=step_id, tool_candidates=tools, **base)


async def valid_company_profile_draft(ticker_name: str = "Microsoft") -> dict[str, Any]:
    """A model plan for the Microsoft profile that passes validation unchanged."""
    return draft_dict(
        [
            step_dict(
                "s1",
                ["company_profile", "sec_filing_search", "web_search"],
                target_sections=["company_overview"],
                priority=1,
                est_calls=2,
            ),
            step_dict(
                "s2",
                ["financial_data_api", "sec_filing_search", "web_search"],
                target_sections=["financial_analysis"],
                priority=1,
                est_calls=2,
                depends_on=["s1"],
                tool_rationale="structured statements first",
            ),
            step_dict(
                "s3",
                ["news_sentiment", "web_search"],
                target_sections=["key_developments"],
                est_calls=2,
            ),
            step_dict("s4", ["fact_checker", "financial_data_api"], depends_on=["s2"], priority=3),
            step_dict("s5", ["report_generator"], depends_on=["s1", "s2", "s3", "s4"], priority=1),
        ]
    )


__all__ = [
    "CFG",
    "NOW",
    "POLICY",
    "PlanDraft",
    "budgets",
    "catalog",
    "context",
    "draft_dict",
    "llm",
    "plan_of",
    "planner",
    "step",
    "step_dict",
    "valid_company_profile_draft",
]
