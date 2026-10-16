"""Known-answer tests for AD-2/3/4, CS-2/4 and AB-1/2/4/5 on hand-built runs (P39)."""

from __future__ import annotations

from typing import Any

import pytest

from ara.models.enums import SpanKind
from evaluation.metrics_ab import ab_1, ab_2, ab_4, ab_5
from evaluation.metrics_ad_cs import ad_2, ad_3, ad_4, cs_2, cs_4
from tests.unit.eval_runs import (
    CONFIG,
    calc,
    call,
    claim,
    error,
    evidence,
    para,
    quantity,
    run,
    section,
    span,
    spec,
    stmt,
    table,
)

# ------------------------------------------------------------------ AD-2
THREAD_TEXT = "ACME revenue rose 10.0% in FY2025 [C1][E1]."


def bundle(**items: Any) -> dict[str, Any]:
    return {"threads": [], "insights": [], "resolutions": [], "alignments": [], **items}


def thread(types: tuple[str, ...]) -> dict[str, Any]:
    return {
        "thread_id": "th1",
        "thesis": THREAD_TEXT,
        "nodes": [{"evidence_ids": ["E1", "E2"]}],
        "source_types": list(types),
    }


def carried_run(*, docs: tuple[str, str], shown: bool = True, **extra: Any) -> Any:
    shown_text = "ACME revenue rose 10.0% in FY2025."
    return run(
        evidence_records=[evidence("E1", doc_type=docs[0]), evidence("E2", doc_type=docs[1])],
        sections=[
            section(
                "financial_analysis",
                para(stmt(shown_text if shown else "Something else.", ev=("E1", "E2"))),
            )
        ],
        bundle=bundle(threads=[thread(("a", "b"))], **extra),
    )


def test_ad2_a_carried_thread_over_two_source_types_is_one_synthesis() -> None:
    got = ad_2(CONFIG)(spec("AD-2"), carried_run(docs=("financial_statement", "10-K")))
    assert got.value == 1.0
    assert "multi_source=th1" in (got.inputs_ref or "")


def test_ad2_one_source_type_or_a_thread_the_report_does_not_carry_is_not_counted() -> None:
    same = carried_run(docs=("financial_statement", "company_profile"))
    assert ad_2(CONFIG)(spec("AD-2"), same).value == 0.0
    dropped = carried_run(docs=("financial_statement", "10-K"), shown=False)
    assert ad_2(CONFIG)(spec("AD-2"), dropped).value == 0.0


def test_ad2_insights_resolutions_and_alignments_count_when_carried_over_two_types() -> None:
    insight = {
        "insight_id": "ins1",
        "statement": "ACME margin widened [C1][E1].",
        "evidence_ids": ["E1"],
        "premises": [{"evidence_ids": ["E2"]}],
    }
    resolution = {
        "conflict_id": "cf1",
        "disclosure_text": "FMP and the 10-K differ [E1][E2].",
        "chosen_evidence": ["E1"],
        "rejected_evidence": ["E2"],
    }
    r = run(
        evidence_records=[
            evidence("E1", doc_type="financial_statement"),
            evidence("E2", doc_type="10-K"),
        ],
        sections=[
            section(
                "cross_source_findings",
                para(
                    stmt("ACME margin widened.", "INTERPRETATION", ("E1", "E2")),
                    stmt("FMP and the 10-K differ."),
                ),
            )
        ],
        bundle=bundle(insights=[insight], resolutions=[resolution]),
    )
    assert ad_2(CONFIG)(spec("AD-2"), r).value == 2.0


def test_ad2_without_a_synthesis_stage_there_is_nothing_to_count() -> None:
    got = ad_2(CONFIG)(spec("AD-2"), run())
    assert got.value is None
    assert "no synthesis stage" in (got.reason_if_none or "")


# ------------------------------------------------------------------ AD-3
def calc_run(cited: tuple[str, ...], calculations: list[dict[str, Any]]) -> Any:
    return run(
        calculations=calculations,
        sections=[section("financial_analysis", para(stmt("t", "CALCULATION", ("E1",), cited)))],
    )


def test_ad3_counts_distinct_cited_original_calculations() -> None:
    calculations = [calc("C1"), calc("C2"), calc("C3")]
    got = ad_3(CONFIG)(spec("AD-3"), calc_run(("C1", "C2", "C2"), calculations))
    assert got.value == 2.0
    assert "calculations_in_run=3 cited=2" in (got.inputs_ref or "")


def test_ad3_a_calculation_that_only_repeats_its_input_is_not_original() -> None:
    echo = calc("C1", "100", inputs=("100",))
    echo["result"] = quantity("100")
    assert ad_3(CONFIG)(spec("AD-3"), calc_run(("C1",), [echo])).value == 0.0


def test_ad3_a_table_citation_counts_and_no_calculation_is_zero_with_the_reason() -> None:
    grid = table("T", ["A"], [["1"]], calcs=("C1", "C2"))
    r = run(
        calculations=[calc("C1"), calc("C2")], sections=[section("quantitative_analysis", grid)]
    )
    assert ad_3(CONFIG)(spec("AD-3"), r).value == 2.0
    none = ad_3(CONFIG)(spec("AD-3"), run())
    assert none.value == 0.0
    assert "calculations_in_run=0" in (none.inputs_ref or "")


# ------------------------------------------------------------------ AD-4
def scenario(assumptions: tuple[str, ...] = ("rates persist",)) -> Any:
    return section(
        "outlook_scenarios",
        para(stmt("If rates persist, ...", "INTERPRETATION", ("E1",), (), None, assumptions)),
    )


def test_ad4_counts_sections_with_assumption_bearing_interpretations() -> None:
    r = run(
        sections=[
            scenario(),
            section(
                "risk_assessment",
                para(stmt("Reading.", "INTERPRETATION", ("E1",), (), None, ("x",))),
            ),
        ]
    )
    assert ad_4(CONFIG)(spec("AD-4"), r).value == 2.0


def test_ad4_an_interpretation_without_assumptions_is_not_forward_looking() -> None:
    template = {"sections": [{"section": "outlook_scenarios", "required": False}]}
    r = run(sections=[scenario(())], template=template)
    assert ad_4(CONFIG)(spec("AD-4"), r).value == 0.0


def test_ad4_a_template_with_no_outlook_and_no_scenario_has_none_to_count() -> None:
    template = {"sections": [{"section": "executive_summary", "required": True}]}
    got = ad_4(CONFIG)(spec("AD-4"), run(template=template))
    assert got.value is None
    assert "no forward-looking section" in (got.reason_if_none or "")


# ------------------------------------------------------------------ CS-2
def numeric_claim(
    claim_id: str, value: str, metric: str = "Revenue", label: str = "FY2025"
) -> dict[str, Any]:
    return claim(
        claim_id,
        f"{metric} was {value}.",
        numeric=quantity(value),
        metric=metric,
        entity="ACME",
        label=label,
        ev=("E1",),
    )


def report_of(*claims: dict[str, Any], extra: list[Any] | None = None) -> Any:
    statements = [stmt(c["text"], ev=("E1",), claim_id=c["claim_id"]) for c in claims]
    return run(
        evidence_records=[evidence("E1")],
        sections=[section("financial_analysis", para(*statements), *(extra or []))],
        claims=list(claims),
    )


def test_cs2_two_different_figures_for_the_same_entity_metric_and_period_contradict() -> None:
    got = cs_2(CONFIG)(
        spec("CS-2"), report_of(numeric_claim("CL1", "100"), numeric_claim("CL2", "130"))
    )
    assert got.value == 1.0
    assert "CL1~CL2" in (got.inputs_ref or "")


def test_cs2_agreeing_figures_other_periods_and_rounding_are_not_contradictions() -> None:
    agree = report_of(numeric_claim("CL1", "100"), numeric_claim("CL2", "100.5"))
    assert cs_2(CONFIG)(spec("CS-2"), agree).value == 0.0
    other = report_of(numeric_claim("CL1", "100"), numeric_claim("CL2", "130", label="FY2024"))
    assert cs_2(CONFIG)(spec("CS-2"), other).value == 0.0


def test_cs2_a_trend_word_against_the_sign_of_its_calculation_is_a_contradiction() -> None:
    growing = calc("C1", "0.1")
    r = run(
        evidence_records=[evidence("E1")],
        calculations=[growing],
        sections=[
            section(
                "financial_analysis",
                para(
                    stmt("Revenue fell 10.0% in FY2025.", "CALCULATION", ("E1",), ("C1",), "CL1"),
                    stmt("Revenue rose 10.0% in FY2025.", "CALCULATION", ("E1",), ("C1",), "CL2"),
                ),
            )
        ],
    )
    got = cs_2(CONFIG)(spec("CS-2"), r)
    assert got.value == 1.0
    assert "CL1" in (got.inputs_ref or "")


def test_cs2_with_fewer_than_two_comparable_statements_the_count_is_zero_and_says_why() -> None:
    got = cs_2(CONFIG)(spec("CS-2"), report_of(numeric_claim("CL1", "100")))
    assert got.value == 0.0
    assert "fewer than two" in (got.inputs_ref or "")


# ------------------------------------------------------------------ CS-4
TEMPLATE = {
    "id": "t",
    "min_pages": 1,
    "max_pages": 2,
    "sections": [
        {"section": "executive_summary", "required": True},
        {"section": "financial_analysis", "required": True},
    ],
}
BODY = "word " * 600


def good_markdown(words: str = BODY) -> str:
    return (
        "# Title\n\n> This is not investment advice.\n\n**Statement tags.** FACT is x.\n\n"
        f"## Executive Summary\n\n{words}\n\n## Financial Analysis\n\n"
        "| a | b |\n| --- | --- |\n| 1 | 2 |\n"
    )


def test_cs4_a_conforming_report_passes_every_check() -> None:
    got = cs_4(CONFIG)(spec("CS-4"), run(template=TEMPLATE, markdown=good_markdown()))
    assert got.value == 1.0
    assert "failed=none" in (got.inputs_ref or "")


@pytest.mark.parametrize(
    ("markdown", "failed"),
    [
        (good_markdown().replace("# Title\n\n", ""), "title"),
        (good_markdown().replace("## Executive Summary", "## Wrong"), "headings"),
        (good_markdown().replace("not investment advice", "fine"), "disclaimer"),
        (good_markdown().replace("**Statement tags.**", "Tags."), "legend"),
        (good_markdown().replace("---", "xxx"), "figures"),
        (good_markdown("word " * 50), "length"),
        (good_markdown("word " * 2000), "length"),
    ],
)
def test_cs4_each_formatting_failure_is_named_and_lowers_the_share(
    markdown: str, failed: str
) -> None:
    got = cs_4(CONFIG)(spec("CS-4"), run(template=TEMPLATE, markdown=markdown))
    assert failed in (got.inputs_ref or "")
    assert got.value is not None
    assert got.value < 1.0


def test_cs4_headings_out_of_template_order_fail_and_a_missing_template_is_a_gap() -> None:
    swapped = (
        good_markdown()
        .replace("## Executive Summary", "## TMP")
        .replace("## Financial Analysis", "## Executive Summary")
        .replace("## TMP", "## Financial Analysis")
    )
    assert "headings" in (
        cs_4(CONFIG)(spec("CS-4"), run(template=TEMPLATE, markdown=swapped)).inputs_ref or ""
    )
    assert cs_4(CONFIG)(spec("CS-4"), run()).value is None


# ------------------------------------------------------------------ AB-1
def efficiency_run(calls: list[Any], cited_tools: tuple[str, ...]) -> Any:
    records = [evidence(f"E{n}", tool=t) for n, t in enumerate(cited_tools, 1)]
    ids = tuple(r["evidence_id"] for r in records)
    return run(
        evidence_records=records,
        tool_calls=calls,
        sections=[section("financial_analysis", para(stmt("t", ev=ids)))] if ids else [],
    )


def test_ab1_is_useful_calls_over_all_calls() -> None:
    calls = [
        call("financial_data_api"),
        call("company_profile"),
        call("web_search"),
        call("news_sentiment"),
    ]
    got = ab_1(CONFIG)(
        spec("AB-1"), efficiency_run(calls, ("financial_data_api", "company_profile"))
    )
    assert got.value == 0.5
    assert "idle=web_search,news_sentiment" in (got.inputs_ref or "")


def test_ab1_citing_more_of_what_was_fetched_raises_the_ratio() -> None:
    calls = [call("financial_data_api"), call("company_profile"), call("web_search")]
    low = ab_1(CONFIG)(spec("AB-1"), efficiency_run(calls, ("financial_data_api",))).value
    high = ab_1(CONFIG)(
        spec("AB-1"), efficiency_run(calls, ("financial_data_api", "company_profile", "web_search"))
    ).value
    assert low is not None
    assert high is not None
    assert low < high == 1.0


def test_ab1_a_failed_call_is_never_useful_and_no_call_is_a_gap() -> None:
    failed = efficiency_run([call("web_search", "error")], ("web_search",))
    assert ab_1(CONFIG)(spec("AB-1"), failed).value == 0.0
    assert ab_1(CONFIG)(spec("AB-1"), run()).value is None


def test_ab1_a_calculation_call_is_useful_when_a_calculation_is_cited() -> None:
    r = run(
        tool_calls=[call("calculation_engine")],
        calculations=[calc("C1")],
        sections=[section("financial_analysis", para(stmt("t", "CALCULATION", (), ("C1",))))],
    )
    assert ab_1(CONFIG)(spec("AB-1"), r).value == 1.0


# ------------------------------------------------------------------ AB-2
def test_ab2_is_recovered_errors_over_tool_errors() -> None:
    errors = [
        error("web_search", True, "retry"),
        error("financial_data_api", True, "fallback"),
        error("x", False),
    ]
    errors.append(error("news_sentiment", False))
    got = ab_2(CONFIG)(spec("AB-2"), run(errors=errors))
    assert got.value == 0.5
    assert "methods=fallback,retry" in (got.inputs_ref or "")


def test_ab2_errors_with_no_tool_are_not_tool_errors_and_none_means_not_exercised() -> None:
    assert ab_2(CONFIG)(spec("AB-2"), run(errors=[error(None, False)])).value is None
    got = ab_2(CONFIG)(spec("AB-2"), run())
    assert got.value is None
    assert "not exercised" in (got.reason_if_none or "")


# ------------------------------------------------------------------ AB-4
def hit(satisfied: str | None) -> dict[str, Any]:
    return {"record_id": "rec1", "satisfied_step": satisfied}


def test_ab4_is_a_ratio_of_memory_hits_to_external_calls_not_a_product() -> None:
    calls = [call("financial_data_api")] * 4
    got = ab_4(CONFIG)(spec("AB-4"), run(tool_calls=calls, memory_hits=[hit("s1")]))
    assert got.value == 0.25
    # the counterexample that settles Error Audit E1: 1 hit in 100 calls is 0.01, not 100
    many = ab_4(CONFIG)(
        spec("AB-4"), run(tool_calls=[call("web_search")] * 100, memory_hits=[hit("s1")])
    )
    assert many.value == pytest.approx(0.01)


def test_ab4_more_memory_hits_raise_it_and_a_returned_but_unused_hit_does_not_count() -> None:
    calls = [call("financial_data_api")] * 4
    values = [
        ab_4(CONFIG)(spec("AB-4"), run(tool_calls=calls, memory_hits=[hit("s1")] * n)).value
        for n in range(4)
    ]
    assert values == sorted(values, key=lambda v: -1 if v is None else v)
    assert values[0] == 0.0
    assert values[3] == 0.75
    unused = ab_4(CONFIG)(spec("AB-4"), run(tool_calls=calls, memory_hits=[hit(None)]))
    assert unused.value == 0.0
    assert "returned=1" in (unused.inputs_ref or "")


def test_ab4_local_tools_and_cache_hits_are_not_external_calls() -> None:
    calls = [
        call("calculation_engine"),
        call("vector_db_search"),
        call("web_search", cache_hit=True),
        call("web_search"),
    ]
    got = ab_4(CONFIG)(spec("AB-4"), run(tool_calls=calls, memory_hits=[hit("s1")]))
    assert got.value == 1.0
    assert "external_calls=1" in (got.inputs_ref or "")


def test_ab4_with_no_external_call_the_ratio_is_undefined_and_a_disabled_memory_is_said() -> None:
    notes = [{"cause": "long-term memory is not available: disabled"}]
    got = ab_4(CONFIG)(spec("AB-4"), run(tool_calls=[call("calculation_engine")], notes=notes))
    assert got.value is None
    assert "undefined" in (got.reason_if_none or "")
    assert "memory=off" in (got.inputs_ref or "")


# ------------------------------------------------------------------ AB-5
def test_ab5_is_seconds_from_the_query_span_to_the_end_of_report_rendering() -> None:
    spans = (
        span(SpanKind.QUERY, "query", 0, 1),
        span(SpanKind.REPORT, "report_render", 200, 215.5),
        span(SpanKind.REPORT, "draft", 150, 160),
    )
    got = ab_5(CONFIG)(spec("AB-5"), run(spans=spans))
    assert got.value == 215.5
    assert "spans=3" in (got.inputs_ref or "")


def test_ab5_falls_back_to_the_reporter_node_and_a_missing_span_is_a_gap() -> None:
    spans = (span(SpanKind.QUERY, "query", 10, 11), span(SpanKind.REPORT, "reporter", 30, 70))
    assert ab_5(CONFIG)(spec("AB-5"), run(spans=spans)).value == 60.0
    assert (
        ab_5(CONFIG)(spec("AB-5"), run(spans=(span(SpanKind.QUERY, "query", 0, 1),))).value is None
    )
    assert ab_5(CONFIG)(spec("AB-5"), run()).value is None
