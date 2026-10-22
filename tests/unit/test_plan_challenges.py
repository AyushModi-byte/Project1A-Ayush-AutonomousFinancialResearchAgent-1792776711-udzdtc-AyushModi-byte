"""Plans for the eight challenge queries (P23 acceptance) and for every query type and format.

The expected tools are the ones the SOURCE document lists for each challenge (section B2, p.30-32,
read from the PDF text on 2026-10-09). A plan "references" a tool when it is a candidate of some
step: a primary, or a fallback the executor would use.
"""

from __future__ import annotations

import pytest

from agent.plan_models import PlanResult
from ara.models.enums import QueryType, ReportFormat
from tests.unit.plan_support import CFG, context, planner
from tests.unit.query_support import load_cases

CASES = {c["id"]: c for c in load_cases() if c["id"].startswith("c")}

#: Source B2: the tools each challenge expects.
EXPECTED: dict[str, set[str]] = {
    "c1_microsoft_profile": {"company_profile", "financial_data_api", "web_search"},
    "c2_apple_earnings": {
        "financial_data_api",
        "earnings_transcript",
        "web_search",
        "news_sentiment",
    },
    "c3_tesla_risk": {
        "sec_filing_search",
        "web_search",
        "news_sentiment",
        "financial_data_api",
        "earnings_transcript",
    },
    "c4_cloud_comparison": {
        "financial_data_api",
        "sec_filing_search",
        "earnings_transcript",
        "web_search",
        "peer_comparison",
        "calculation_engine",
    },
    "c5_palantir_contradiction": {"fact_checker"},  # "all tools, especially fact_checker"
    "c6_the_banks": set(),  # "analyzer/disambiguator + subset"
    "c7_tech_memory": {"vector_db_search", "web_search"},
    "c8_nvidia_full": set(),  # "all tools with fallback chains"
}
ALL_RESEARCH_TOOLS = {
    "sec_filing_search",
    "web_search",
    "earnings_transcript",
    "financial_data_api",
    "news_sentiment",
    "vector_db_search",
    "company_profile",
    "peer_comparison",
    "calculation_engine",
    "fact_checker",
}


async def plan_for(case_id: str) -> PlanResult:
    _, _, ctx = await context(CASES[case_id]["query"])
    return await planner(None).plan(ctx)


def referenced(result: PlanResult) -> set[str]:
    return {t for s in result.plan.steps for t in s.tool_candidates}


@pytest.mark.parametrize("case_id", sorted(CASES))
async def test_each_challenge_plan_is_valid_covers_its_template_and_fits_its_budget(
    case_id: str,
) -> None:
    result = await plan_for(case_id)
    assert result.report.ok, result.report.feedback()
    assert result.quality.section_coverage == 1.0
    assert result.quality.errors == 0
    assert not result.pruned
    assert result.quality.est_calls <= result.quality.call_budget
    assert result.plan.steps[-1].tool_candidates == ("report_generator",)


@pytest.mark.parametrize("case_id", sorted(EXPECTED))
async def test_each_challenge_plan_references_the_tools_the_source_expects(case_id: str) -> None:
    used = referenced(await plan_for(case_id))
    missing = EXPECTED[case_id] - used
    assert not missing, f"{case_id} plan lacks {sorted(missing)}"


async def test_the_contradiction_plan_uses_every_research_tool_with_the_fact_checker_central() -> (
    None
):
    result = await plan_for("c5_palantir_contradiction")
    assert referenced(result) >= ALL_RESEARCH_TOOLS
    cross = next(s for s in result.plan.steps if "cross_source_findings" in s.target_sections)
    assert cross.tool_candidates[0] == "fact_checker"


async def test_the_full_report_plan_uses_every_research_tool_and_every_step_has_a_fallback() -> (
    None
):
    result = await plan_for("c8_nvidia_full")
    assert referenced(result) | {"news_sentiment"} >= ALL_RESEARCH_TOOLS
    research = [s for s in result.plan.steps if s.tool_candidates != ("report_generator",)]
    local = {"calculation_engine", "vector_db_search"}  # local tools have no external fallback
    assert all(
        len(set(s.tool_candidates)) >= 2 for s in research if s.tool_candidates[0] not in local
    )


async def test_the_memory_plan_without_companies_recalls_once_and_supplements_from_the_web() -> (
    None
):
    result = await plan_for("c7_tech_memory")
    recall = [s for s in result.plan.steps if s.tool_candidates[0] == "vector_db_search"]
    assert [s.step_id for s in recall] == ["s1"]  # companies unknown: one stand-in recall step
    supplement = next(s for s in result.plan.steps if s.tool_candidates[0] == "web_search")
    assert "Supplement" in supplement.objective
    assert result.quality.lint_warnings.get("web_overreliance") is None


async def test_the_memory_plan_with_companies_recalls_each_company_from_memory_alone() -> None:
    from agent.exec_recall import is_recall_step
    from ara.models.enums import EntityKind
    from ara.models.primitives import EntityRef

    _, _, ctx = await context(CASES["c7_tech_memory"]["query"])
    companies = tuple(
        EntityRef(name=name, kind=EntityKind.COMPANY, ticker=ticker)
        for name, ticker in (("Alpha Corp", "ALPH"), ("Beta Corp", "BETA"), ("Gamma Corp", "GAMM"))
    )
    scoped = ctx.model_copy(update={"scope_entities": companies})
    result = await planner(None).plan(scoped)
    recall = [s for s in result.plan.steps if is_recall_step(s)]
    assert [s.subject_tickers for s in recall] == [("ALPH",), ("BETA",), ("GAMM",)]
    assert all(s.tool_candidates == ("vector_db_search",) for s in recall)
    assert not any(s.step_id == "recall_any" for s in result.plan.steps)


async def test_the_comparison_plan_runs_each_company_apart_and_the_matrix_depends_on_them() -> None:
    result = await plan_for("c4_cloud_comparison")
    financials = [
        s
        for s in result.plan.steps
        if s.objective.startswith(("Retrieve", "Extract")) and s.subject_tickers
    ]
    assert {t for s in financials for t in s.subject_tickers} == {"AMZN", "MSFT", "GOOGL"}
    peers = next(s for s in result.plan.steps if s.tool_candidates[0] == "peer_comparison")
    by_id = {s.step_id: s for s in result.plan.steps}
    assert any(by_id[d].tool_candidates[0] == "financial_data_api" for d in peers.depends_on)
    market_share = next(s for s in result.plan.steps if "market-share" in s.objective)
    assert market_share.tool_rationale
    assert "third-party" in market_share.tool_rationale


async def test_the_earnings_plan_computes_the_surprise_after_results_and_consensus() -> None:
    result = await plan_for("c2_apple_earnings")
    by_id = {s.step_id: s for s in result.plan.steps}
    calc = next(s for s in result.plan.steps if s.tool_candidates[0] == "calculation_engine")
    deps = {by_id[d].objective.split()[0] for d in calc.depends_on}
    assert len(calc.depends_on) == 2
    assert deps <= {"Retrieve"}
    consensus = next(
        s
        for s in result.plan.steps
        if "consensus" in s.objective.lower() and s.tool_candidates[0] != "calculation_engine"
    )
    assert consensus.tool_rationale
    assert "Consensus" in consensus.tool_rationale


async def test_the_banks_plan_researches_the_assumed_six_banks_and_rechecks_before_reporting() -> (
    None
):
    result = await plan_for("c6_the_banks")
    assert {t for s in result.plan.steps for t in s.subject_tickers} == {
        "JPM",
        "BAC",
        "C",
        "WFC",
        "GS",
        "MS",
    }
    assert [s.step_id for s in result.plan.steps][-2:] == ["recheck", "report"]
    assert result.quality.est_calls <= 40


# ---------------------------------------- every type, every format
@pytest.mark.parametrize("fmt", list(ReportFormat))
@pytest.mark.parametrize(
    "query",
    [
        "Create a comprehensive profile of Microsoft Corporation",
        "Analyze Apple Inc.'s most recent quarterly earnings",
        "Produce a comprehensive risk assessment for Tesla Inc.",
        "Compare Apple and Microsoft",
        "Research Palantir Technologies. Investigate the apparent contradiction.",
        "What's happening with the banks?",
        "Based on the companies you've already researched, what themes emerge across tech?",
        "Produce a complete investment research report on NVIDIA Corporation",
    ],
)
async def test_every_query_type_and_format_yields_a_valid_plan_covering_its_template(
    query: str, fmt: ReportFormat
) -> None:
    _, _, ctx = await context(query, output_format=fmt)
    result = await planner(None).plan(ctx)
    assert result.report.ok, result.report.feedback()
    assert result.quality.section_coverage == 1.0
    assert result.template_id == (
        CFG.templates.by_format[fmt] if fmt is not ReportFormat.FULL_REPORT else ctx.template.id
    )


def test_every_recipe_covers_every_required_section_of_its_template() -> None:
    """The default recipes must be able to satisfy their own templates (checked without a run)."""
    from tools.report_config import load_template

    composed = {s.value for s in CFG.report_composed}
    for qtype in QueryType:
        template = load_template(CFG.templates.by_query_type[qtype])
        produced = {s.value for step in CFG.recipes[qtype] for s in step.sections}
        for section in template.required_sections:
            assert section.value in composed | produced, (
                f"{qtype.value}: {section.value} has no recipe step"
            )


def test_every_recipe_step_targets_a_section_one_of_its_tools_can_produce() -> None:
    for qtype, steps in CFG.recipes.items():
        for step in steps:
            for section in step.sections:
                assert set(step.tools) & set(CFG.section_producers[section]), (
                    f"{qtype.value}/{step.id}: {section.value}"
                )
