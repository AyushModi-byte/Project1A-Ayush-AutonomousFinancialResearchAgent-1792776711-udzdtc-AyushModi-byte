"""Known-answer tests for FA-1..FA-5 and CO-1..CO-4 on hand-built runs (P39)."""

from __future__ import annotations

from typing import Any

import pytest

from evaluation.metrics import LexicalMatcher
from evaluation.metrics_co import co_1, co_2, co_3, co_4
from evaluation.metrics_fa import fa_1, fa_2, fa_3, fa_4, fa_5
from tests.unit.eval_runs import (
    CONFIG,
    calc,
    cite,
    claim,
    evidence,
    para,
    quantity,
    run,
    section,
    spec,
    stmt,
    table,
)

TEXT_OK = "ACME revenue for FY2025 was $100.00 million."
NUMERIC = quantity("100000000")


def one(text: str, *, ev: tuple[str, ...] = ("E1",), numeric: Any = NUMERIC) -> Any:
    """A run with one statement (and its claim) citing E1, whose revenue is $100 million."""
    return run(
        evidence_records=[evidence("E1")],
        sections=[section("financial_analysis", para(stmt(text, ev=ev, claim_id="CL1")))],
        claims=[
            claim(
                "CL1", text, numeric=numeric, metric="Revenue", entity="ACME", label="FY2025", ev=ev
            )
        ],
    )


# ------------------------------------------------------------------ FA-1
def test_fa1_a_figure_that_matches_its_record_is_accurate() -> None:
    got = fa_1(CONFIG)(spec("FA-1"), one(TEXT_OK))
    assert got.value == 1.0
    assert "refetch=not taken" in (got.inputs_ref or "")


@pytest.mark.parametrize("wrong", ["$100.00 billion", "$10.00 million", "$101.00 million"])
def test_fa1_a_scale_slip_or_a_wrong_figure_is_caught(wrong: str) -> None:
    got = fa_1(CONFIG)(spec("FA-1"), one(f"ACME revenue for FY2025 was {wrong}."))
    assert got.value == 0.0
    assert "failed=CL1" in (got.inputs_ref or "")


def test_fa1_is_the_share_of_stated_figures_that_match() -> None:
    good, bad = "ACME revenue was $100.00 million.", "ACME revenue was $900.00 million."
    r = run(
        evidence_records=[evidence("E1")],
        sections=[
            section(
                "financial_analysis",
                para(stmt(good, ev=("E1",), claim_id="CL1")),
                para(stmt(bad, ev=("E1",), claim_id="CL2")),
            )
        ],
        claims=[
            claim("CL1", good, numeric=NUMERIC, ev=("E1",)),
            claim("CL2", bad, numeric=NUMERIC, ev=("E1",)),
        ],
    )
    assert fa_1(CONFIG)(spec("FA-1"), r).value == 0.5


def test_fa1_a_calculation_figure_matches_the_engines_result() -> None:
    r = run(
        evidence_records=[evidence("E1", "110000000"), evidence("E2")],
        calculations=[calc("C1", "0.1")],
        sections=[
            section(
                "financial_analysis",
                para(stmt("Revenue rose 10.0%.", "CALCULATION", ("E1", "E2"), ("C1",), "CL1")),
            )
        ],
        claims=[
            claim(
                "CL1",
                "Revenue rose 10.0%.",
                kind="CALCULATION",
                numeric=quantity("0.1", "ratio"),
                ev=("E1", "E2"),
                calcs=("C1",),
            )
        ],
    )
    assert fa_1(CONFIG)(spec("FA-1"), r).value == 1.0


def test_fa1_table_cells_are_checked_against_the_records_the_table_cites() -> None:
    ok = table("Revenue", ["Metric", "FY2025"], [["Revenue", "$100.00 million"]], ev=("E1",))
    bad = table("Revenue", ["Metric", "FY2025"], [["Revenue", "$999.00 million"]], ev=("E1",))
    held = [evidence("E1")]
    assert (
        fa_1(CONFIG)(
            spec("FA-1"), run(evidence_records=held, sections=[section("financial_analysis", ok)])
        ).value
        == 1.0
    )
    assert (
        fa_1(CONFIG)(
            spec("FA-1"), run(evidence_records=held, sections=[section("financial_analysis", bad)])
        ).value
        == 0.0
    )


def test_fa1_a_figure_quoted_from_the_cited_text_is_accurate() -> None:
    text = "ACME headquarters: 1 Acme Way, Springfield, 98052-6399."
    held = evidence(
        "E1",
        None,
        metric=None,
        label=None,
        text="ACME headquarters: 1 Acme Way, Springfield, 98052-6399",
    )
    r = run(
        evidence_records=[held],
        sections=[section("company_overview", para(stmt(text, ev=("E1",), claim_id="CL1")))],
        claims=[claim("CL1", text, ev=("E1",))],
    )
    assert fa_1(CONFIG)(spec("FA-1"), r).value == 1.0
    other = run(
        evidence_records=[evidence("E1", None, metric=None, label=None, text="no number here")],
        sections=[section("company_overview", para(stmt(text, ev=("E1",), claim_id="CL1")))],
        claims=[claim("CL1", text, ev=("E1",))],
    )
    assert fa_1(CONFIG)(spec("FA-1"), other).value == 0.0


def test_fa1_with_no_figure_there_is_nothing_to_check() -> None:
    r = run(
        sections=[
            section(
                "company_overview", para(stmt("ACME makes widgets.", claim_id="CL1", ev=("E1",)))
            )
        ]
    )
    got = fa_1(CONFIG)(spec("FA-1"), r)
    assert got.value is None
    assert "no figure" in (got.reason_if_none or "")


class Fresh:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = values

    def refetch(self, record: Any) -> Any:
        value = self._values.get(record["evidence_id"])
        return None if value is None else quantity(value)


def test_fa1_an_independent_refetch_sample_counts_agreement_and_disagreement() -> None:
    two = run(
        evidence_records=[evidence("E1"), evidence("E2", "200000000", metric="NetIncome")],
        sections=[
            section(
                "financial_analysis",
                para(stmt("ACME revenue was $100.00 million.", ev=("E1",), claim_id="CL1")),
                para(stmt("ACME net income was $200.00 million.", ev=("E2",), claim_id="CL2")),
            )
        ],
        claims=[
            claim("CL1", "ACME revenue was $100.00 million.", numeric=NUMERIC, ev=("E1",)),
            claim(
                "CL2",
                "ACME net income was $200.00 million.",
                numeric=quantity("200000000"),
                ev=("E2",),
            ),
        ],
    )
    got = fa_1(CONFIG, Fresh({"E1": "100000000", "E2": "250000000"}))(spec("FA-1"), two)
    assert got.value == pytest.approx(
        3 / 4
    )  # two figures match; of the two sampled records one agrees
    assert "refetch=1/2" in (got.inputs_ref or "")


# ------------------------------------------------------------------ FA-2
def cited_run(**over: Any) -> Any:
    base: dict[str, Any] = {
        "evidence_records": [evidence("E1")],
        "sections": [
            section("financial_analysis", para(stmt(TEXT_OK, ev=("E1",), claim_id="CL1")))
        ],
        "claims": [claim("CL1", TEXT_OK, numeric=NUMERIC, ev=("E1",))],
        "citations": [cite("E1")],
    }
    base.update(over)
    return run(**base)


def test_fa2_a_real_matching_supporting_citation_is_accurate() -> None:
    assert fa_2(CONFIG)(spec("FA-2"), cited_run()).value == 1.0


def test_fa2_an_invented_citation_a_wrong_url_and_an_unsupported_claim_are_each_caught() -> None:
    invented = cited_run(citations=[cite("E1"), cite("E99")])
    got = fa_2(CONFIG)(spec("FA-2"), invented)
    assert got.value == 0.5
    assert "E99(absent)" in (got.inputs_ref or "")
    moved = cited_run(citations=[cite("E1", url="https://elsewhere.test/x")])
    assert "E1(provenance)" in (fa_2(CONFIG)(spec("FA-2"), moved).inputs_ref or "")
    text = "ACME opened a new office in Lisbon last spring."
    unsupported = cited_run(
        evidence_records=[
            evidence("E1", None, metric=None, label=None, text="Quarterly dividend declared")
        ],
        sections=[section("key_developments", para(stmt(text, ev=("E1",), claim_id="CL1")))],
        claims=[claim("CL1", text, ev=("E1",))],
    )
    assert "E1(unsupported)" in (fa_2(CONFIG)(spec("FA-2"), unsupported).inputs_ref or "")


def test_fa2_a_quoted_passage_is_supported_by_its_source_text() -> None:
    held = evidence(
        "E1", None, metric=None, label=None, text="Acme designs widgets for small businesses"
    )
    text = "Acme designs widgets for small businesses."
    r = cited_run(
        evidence_records=[held],
        sections=[section("company_overview", para(stmt(text, ev=("E1",), claim_id="CL1")))],
        claims=[claim("CL1", text, ev=("E1",))],
    )
    assert fa_2(CONFIG)(spec("FA-2"), r).value == 1.0


def test_fa2_a_citation_in_a_table_only_is_accepted_but_an_orphan_is_not() -> None:
    held = [evidence("E1"), evidence("E2")]
    grid = table("Revenue", ["Metric", "FY2025"], [["Revenue", "$100.00 million"]], ev=("E1",))
    r = run(
        evidence_records=held,
        sections=[section("financial_analysis", grid)],
        citations=[cite("E1"), cite("E2")],
    )
    got = fa_2(CONFIG)(spec("FA-2"), r)
    assert got.value == 0.5
    assert "E2(uncited)" in (got.inputs_ref or "")


def test_fa2_a_report_that_cites_nothing_has_nothing_to_check() -> None:
    got = fa_2(CONFIG)(spec("FA-2"), run())
    assert got.value is None
    assert "cites nothing" in (got.reason_if_none or "")


# ------------------------------------------------------------------ FA-3
def test_fa3_a_period_that_matches_its_evidence_is_accurate_and_a_mislabel_is_not() -> None:
    assert fa_3(CONFIG)(spec("FA-3"), one(TEXT_OK)).value == 1.0
    wrong = one("ACME revenue for FY2024 was $100.00 million.")
    got = fa_3(CONFIG)(spec("FA-3"), wrong)
    assert got.value == 0.0
    assert "wrong=CL1" in (got.inputs_ref or "")


def test_fa3_a_quarter_taken_from_the_wrong_year_is_caught() -> None:
    r = run(
        evidence_records=[evidence("E1", label="FY2024Q3")],
        sections=[
            section(
                "financial_analysis",
                para(stmt("Revenue in FY2025Q3 was $100.00 million.", ev=("E1",))),
            )
        ],
    )
    assert fa_3(CONFIG)(spec("FA-3"), r).value == 0.0


def test_fa3_table_columns_must_be_periods_of_the_records_the_table_cites() -> None:
    grid = table("T", ["Metric", "FY2025", "FY2024"], [["Revenue", "$1", "$2"]], ev=("E1",))
    r = run(evidence_records=[evidence("E1")], sections=[section("financial_analysis", grid)])
    assert fa_3(CONFIG)(spec("FA-3"), r).value == 0.0  # FY2024 has no record
    both = run(
        evidence_records=[evidence("E1"), evidence("E2", label="FY2024")],
        sections=[
            section(
                "financial_analysis",
                table("T", ["Metric", "FY2025", "FY2024"], [["R", "1", "2"]], ev=("E1", "E2")),
            )
        ],
    )
    assert fa_3(CONFIG)(spec("FA-3"), both).value == 1.0


def test_fa3_without_a_stated_period_there_is_nothing_to_check() -> None:
    r = run(sections=[section("company_overview", para(stmt("ACME makes widgets.", ev=("E1",))))])
    assert fa_3(CONFIG)(spec("FA-3"), r).value is None


# ------------------------------------------------------------------ FA-4
def test_fa4_entities_must_be_in_the_run_table_and_in_their_sources() -> None:
    assert fa_4(CONFIG)(spec("FA-4"), one(TEXT_OK)).value == 1.0
    contaminated = run(
        evidence_records=[evidence("E1", entity="OTHER")],
        sections=[section("financial_analysis", para(stmt(TEXT_OK, ev=("E1",), claim_id="CL1")))],
        claims=[claim("CL1", TEXT_OK, numeric=NUMERIC, entity="ACME", ev=("E1",))],
    )
    got = fa_4(CONFIG)(spec("FA-4"), contaminated)
    assert got.value == 0.0
    assert "wrong=CL1" in (got.inputs_ref or "")
    unknown = run(
        evidence_records=[evidence("E1", entity="ZZZ")],
        sections=[section("financial_analysis", para(stmt(TEXT_OK, ev=("E1",), claim_id="CL1")))],
        claims=[claim("CL1", TEXT_OK, entity="ZZZ", ev=("E1",))],
    )
    assert fa_4(CONFIG)(spec("FA-4"), unknown).value == 0.0


def test_fa4_a_claim_with_no_entity_leaves_nothing_to_check() -> None:
    r = run(
        sections=[
            section("company_overview", para(stmt("It makes widgets.", ev=("E1",), claim_id="CL1")))
        ],
        claims=[claim("CL1", "It makes widgets.", ev=("E1",))],
    )
    assert fa_4(CONFIG)(spec("FA-4"), r).value is None


# ------------------------------------------------------------------ FA-5
def test_fa5_a_fully_traced_report_has_no_hallucination() -> None:
    got = fa_5(CONFIG)(spec("FA-5"), one(TEXT_OK))
    assert got.value == 0.0


def test_fa5_an_injected_uncited_claim_is_counted() -> None:
    r = run(
        evidence_records=[evidence("E1")],
        sections=[
            section(
                "financial_analysis",
                para(
                    stmt(TEXT_OK, ev=("E1",), claim_id="CL1"),
                    stmt("ACME will triple its sales.", claim_id="CL2"),
                ),
            )
        ],
        claims=[claim("CL1", TEXT_OK, numeric=NUMERIC, ev=("E1",))],
    )
    got = fa_5(CONFIG)(spec("FA-5"), r)
    assert got.value == 1.0
    assert "untraceable=CL2" in (got.inputs_ref or "")


def test_fa5_a_citation_to_a_record_the_run_does_not_hold_is_untraceable() -> None:
    r = run(
        sections=[
            section("financial_analysis", para(stmt("ACME grew.", ev=("E404",), claim_id="CL1")))
        ],
        claims=[claim("CL1", "ACME grew.", ev=("E404",))],  # registered, but its source is unknown
    )
    assert fa_5(CONFIG)(spec("FA-5"), r).value == 1.0


def test_fa5_a_stated_gap_is_not_a_claim_and_a_dangling_marker_is_one() -> None:
    gap = run(
        sections=[
            section("key_developments", para(stmt("No news could be retrieved.", "UNCERTAINTY")))
        ]
    )
    assert fa_5(CONFIG)(spec("FA-5"), gap).value == 0.0
    marker = run(
        markdown=(
            "# R\n\n**Statement tags.** Markers such as [E12] and [C3] are examples.\n\n"
            "ACME grew [E999].\n"
        )
    )
    got = fa_5(CONFIG)(spec("FA-5"), marker)
    assert got.value == 1.0
    assert "[E999]" in (got.inputs_ref or "")


def test_fa5_an_empty_report_has_zero_untraceable_claims_not_a_missing_value() -> None:
    got = fa_5(CONFIG)(spec("FA-5"), run())
    assert got.value == 0.0
    assert "statements=0" in (got.inputs_ref or "")


# ------------------------------------------------------------------ CO-1
TEMPLATE = {
    "id": "t",
    "min_pages": 1,
    "max_pages": 3,
    "sections": [
        {"section": "executive_summary", "required": True},
        {"section": "company_overview", "required": True},
        {"section": "key_developments", "required": True},
        {"section": "risk_assessment", "required": False},
    ],
}


def test_co1_is_the_share_of_required_sections_present() -> None:
    r = run(template=TEMPLATE, sections=[section("executive_summary"), section("company_overview")])
    got = co_1(CONFIG)(spec("CO-1"), r)
    assert got.value == pytest.approx(2 / 3)
    assert "missing=key_developments" in (got.inputs_ref or "")


def test_co1_a_disclosed_gap_counts_as_present_and_is_named() -> None:
    r = run(
        template=TEMPLATE,
        sections=[
            section("executive_summary"),
            section("company_overview"),
            section("key_developments", coverage="disclosed_gap"),
        ],
    )
    got = co_1(CONFIG)(spec("CO-1"), r)
    assert got.value == 1.0
    assert "disclosed_gap=key_developments" in (got.inputs_ref or "")


def test_co1_without_a_recorded_template_there_is_no_section_list() -> None:
    got = co_1(CONFIG)(spec("CO-1"), run())
    assert got.value is None
    assert "no report template" in (got.reason_if_none or "")


# ------------------------------------------------------------------ CO-2 and CO-3
def cited(*records: dict[str, Any]) -> Any:
    ids = tuple(r["evidence_id"] for r in records)
    return run(
        evidence_records=list(records),
        sections=[section("financial_analysis", para(stmt("ACME grew.", ev=ids, claim_id="CL1")))],
    )


def test_co2_counts_distinct_source_types_among_cited_evidence() -> None:
    r = cited(
        evidence("E1", doc_type="financial_statement"),
        evidence("E2", doc_type="10-K"),
        evidence("E3", doc_type="news_article"),
        evidence("E4", doc_type="8-K"),
    )
    got = co_2(CONFIG)(spec("CO-2"), r)
    assert got.value == 3.0
    assert "financial_data,news,sec_filings" in (got.inputs_ref or "")


def test_co2_evidence_that_is_not_cited_does_not_count_and_no_citation_is_a_gap() -> None:
    r = run(
        evidence_records=[evidence("E1", doc_type="news_article")],
        sections=[section("x", para(stmt("t", ev=("E2",))))],
    )
    assert co_2(CONFIG)(spec("CO-2"), r).value is None
    assert co_2(CONFIG)(spec("CO-2"), run()).value is None


def test_co3_counts_distinct_fiscal_years_of_cited_records() -> None:
    r = cited(
        evidence("E1", label="FY2023"),
        evidence("E2", label="FY2024"),
        evidence("E3", label="FY2024Q2"),
    )
    got = co_3(CONFIG)(spec("CO-3"), r)
    assert got.value == 2.0
    assert "span=2023-2024" in (got.inputs_ref or "")
    five = cited(*[evidence(f"E{n}", label=f"FY{2020 + n}") for n in range(5)])
    assert co_3(CONFIG)(spec("CO-3"), five).value == 5.0


def test_co3_records_without_a_period_cover_no_years() -> None:
    got = co_3(CONFIG)(spec("CO-3"), cited(evidence("E1", None, metric=None, label=None, text="x")))
    assert got.value is None


# ------------------------------------------------------------------ CO-4
def factor(evidence_id: str, text: str) -> dict[str, Any]:
    return evidence(
        evidence_id,
        None,
        metric=None,
        label=None,
        doc_type="10-K",
        tool="sec_filing_search",
        text=text,
    )


RISKS = [
    factor(
        "E1",
        "Intense competition from larger rivals could adversely affect our market share "
        "and pricing",
    ),
    factor(
        "E2",
        "A cybersecurity breach of our cloud systems could expose customer data "
        "and trigger litigation",
    ),
]


def test_co4_is_the_share_of_ten_k_risk_factors_a_risk_statement_covers() -> None:
    covering = "Competition from larger rivals could adversely affect market share and pricing."
    r = run(
        evidence_records=RISKS,
        sections=[section("risk_assessment", para(stmt(covering, ev=("E1",))))],
    )
    got = co_4(CONFIG)(spec("CO-4"), r)
    assert got.value == 0.5
    assert "method=lexical" in (got.inputs_ref or "")


def test_co4_no_ten_k_risk_text_means_nothing_to_compare_with() -> None:
    got = co_4(CONFIG)(spec("CO-4"), run(evidence_records=[evidence("E1")]))
    assert got.value is None
    assert "risk-factor text" in (got.reason_if_none or "")


def test_co4_a_report_with_no_risk_statement_covers_none_of_them() -> None:
    assert co_4(CONFIG)(spec("CO-4"), run(evidence_records=RISKS)).value == 0.0


def test_co4_an_injected_matcher_replaces_the_lexical_one_and_is_named() -> None:
    class Always:
        name = "embedding"

        def covers(self, factor: str, statements: list[str]) -> bool:
            return True

    got = co_4(CONFIG, Always())(spec("CO-4"), run(evidence_records=RISKS))
    assert got.value == 1.0
    assert "method=embedding" in (got.inputs_ref or "")


def test_the_lexical_matcher_threshold_is_the_configured_one() -> None:
    matcher = LexicalMatcher(0.9)
    assert matcher.covers("alpha beta gamma delta", ["alpha beta gamma delta epsilon"]) is True
    assert matcher.covers("alpha beta gamma delta", ["alpha unrelated words only"]) is False


def test_co4_a_risk_register_row_covers_a_factor_like_a_statement_does() -> None:
    row = [
        "R1",
        "Competitive",
        "Competition from larger rivals could adversely affect market share and pricing. [E1]",
    ]
    r = run(
        evidence_records=RISKS,
        sections=[
            section("risk_assessment", table("Risk register", ["ID", "Category", "Risk"], [row]))
        ],
    )
    assert co_4(CONFIG)(spec("CO-4"), r).value == 0.5


def test_co4_counts_only_the_stamped_risk_factor_chunks_when_the_run_has_them() -> None:
    stamped = {**factor("E1", RISKS[0]["text"]), "scope": "risk_factors"}
    other = factor("E3", "Audit procedures covered litigation risk reserves in the notes")
    covering = "Competition from larger rivals could adversely affect market share and pricing."
    r = run(
        evidence_records=[stamped, other],
        sections=[section("risk_assessment", para(stmt(covering, ev=("E1",))))],
    )
    assert co_4(CONFIG)(spec("CO-4"), r).value == 1.0
