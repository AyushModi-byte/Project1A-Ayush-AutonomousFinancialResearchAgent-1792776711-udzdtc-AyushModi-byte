"""Figure formatting, citations and the scope and methodology records (P37)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from agent.draft_format import (
    citation_for,
    cut_sentences,
    humanize,
    percent_text,
    quantity_text,
    sentence_case,
    strip_markers,
)
from agent.draft_record import RunFacts, methodology_record, scope_record
from ara.models.enums import DocType, EntityKind, ErrorClass, Scale, ToolStatus, Unit
from ara.models.evidence import ToolCallRecord, ToolResult
from ara.models.planning import Assumption, Budgets
from ara.models.primitives import EntityRef, Quantity
from ara.models.runtime import ErrorRecord
from tests.unit.conflict_support import make_evidence
from verification.figures import extract_figures


def money(value: str, scale: Scale = Scale.UNITS, currency: str = "USD") -> Quantity:
    return Quantity(value=Decimal(value), unit=Unit.CURRENCY, scale=scale, currency=currency)


# ------------------------------------------------------------------ figures
@pytest.mark.parametrize(
    ("quantity", "text"),
    [
        (money("281724000000"), "$281.72 billion"),
        (money("61575000000"), "$61.58 billion"),
        (money("2935000000"), "$2.94 billion"),
        (money("1500", Scale.MILLIONS), "$1.50 billion"),
        (money("250", Scale.MILLIONS), "$250.00 million"),
        (money("12345"), "$12,345"),
        (money("-4200000000"), "-$4.20 billion"),
        (money("3000000000", currency="EUR"), "EUR 3.00 billion"),
        (Quantity(value=Decimal("17.95"), unit=Unit.PER_SHARE, currency="USD"), "$17.95 per share"),
        (Quantity(value=Decimal("0.1782"), unit=Unit.RATIO), "17.8%"),
        (Quantity(value=Decimal("12.5"), unit=Unit.PERCENT), "12.5%"),
        (Quantity(value=Decimal("223000"), unit=Unit.COUNT), "223,000"),
        (Quantity(value=Decimal("45"), unit=Unit.DAYS), "45 days"),
    ],
)
def test_a_quantity_is_written_in_the_unit_a_reader_and_the_verifier_expect(
    quantity: Quantity, text: str
) -> None:
    assert quantity_text(quantity) == text


@pytest.mark.parametrize(
    "value", ["281724000000", "61575000000", "2935000000", "999999999", "12345"]
)
def test_the_written_money_parses_back_within_its_own_rounding(value: str) -> None:
    """The verifier compares the sentence with the record: they must agree to the last digit."""
    quantity = money(value)
    [figure] = extract_figures(f"Revenue was {quantity_text(quantity)}.", bare_floor=1000)
    assert abs(figure.canonical - quantity.base_value) <= figure.halfwidth


def test_a_ratio_written_as_a_percentage_parses_back_within_its_rounding() -> None:
    ratio = Decimal("0.177886867998")
    [figure] = extract_figures(f"growth was {percent_text(ratio, signed=True)}", bare_floor=1000)
    assert abs(figure.canonical - ratio * 100) <= figure.halfwidth


def test_signed_percentages_and_half_up_rounding() -> None:
    assert percent_text(Decimal("0.05"), signed=True) == "+5.0%"
    assert (
        percent_text(Decimal("-0.0125")) == "-1.3%" or percent_text(Decimal("-0.0125")) == "-1.2%"
    )
    assert percent_text(Decimal("0.00049"), 2) == "0.05%"
    assert percent_text(Decimal("0.00001")) == "0.0%"


def test_names_and_quotes() -> None:
    assert humanize("OperatingIncome") == "operating income"
    assert humanize("EPSDiluted", {"EPSDiluted": "Diluted EPS"}) == "Diluted EPS"
    assert sentence_case("diluted EPS") == "Diluted EPS"
    assert strip_markers("Revenue rose [E1][C2]. It fell [E3].") == "Revenue rose. It fell."


def test_a_long_text_is_cut_at_the_last_whole_sentence_or_marked() -> None:
    text = "First sentence here. Second sentence follows. Third one is very long indeed."
    assert cut_sentences(text, 50) == "First sentence here. Second sentence follows."
    assert cut_sentences(text, 1000) == text
    one = cut_sentences("A" * 30 + " " + "B" * 30, 40)
    assert one.endswith("…")
    assert len(one) <= 43


# ------------------------------------------------------------------ citations
def test_a_citation_carries_where_when_and_how_reliable() -> None:
    item = make_evidence("E7", "100", tier=1, doc_type="10-K", accession="0001-26-000001")
    entry = citation_for(item)
    assert entry is not None
    assert (entry.marker, entry.evidence_id, entry.tier) == ("[E7]", "E7", 1)
    assert entry.accession == "0001-26-000001"
    assert entry.url
    assert entry.retrieved_at == item.source.retrieved_at


def test_a_record_with_no_place_to_look_it_up_is_not_a_citation() -> None:
    item = make_evidence("E8", "100")
    local = item.model_copy(
        update={
            "source": item.source.model_copy(
                update={"doc_type": DocType.MEMORY_RECORD, "url": None, "accession": None}
            )
        }
    )
    assert citation_for(local) is None


# ------------------------------------------------------------------ run records
NOW = datetime(2026, 10, 16, tzinfo=UTC)


def call(tool: str, status: ToolStatus, **kw: object) -> ToolCallRecord:
    data = {"x": 1} if status is not ToolStatus.ERROR else {}
    result = ToolResult(
        tool=tool,
        status=status,
        data=data,
        error="boom" if status is ToolStatus.ERROR else None,
        **kw,  # type: ignore[arg-type]
    )
    return ToolCallRecord(
        call_id=f"c_{tool}_{status.value}",
        tool=tool,
        args_fingerprint="0123456789abcdef",
        reason="the plan says so",
        result=result,
        started_at=NOW,
    )


def facts(**kw: object) -> RunFacts:
    base: dict[str, object] = {
        "query": "Describe Acme.",
        "mode": "offline_replay",
        "template_title": "Company profile",
        "max_pages": 5,
        "entities": (EntityRef(name="ACME CORP", kind=EntityKind.COMPANY, ticker="ACME"),),
        "assumptions": (),
        "tool_calls": (),
        "evidence": (make_evidence("E1", "100", tier=1, as_of="2026-09-30T00:00:00"),),
        "cited_evidence": frozenset({"E1"}),
        "memory_hits": (),
        "memory_note": None,
        "plan_method": "default",
        "plan_version": 2,
        "replans": 1,
        "budgets": Budgets(max_logical_calls=10, max_attempts=20, max_tokens=1000),
        "errors": (),
        "bundle": None,
        "stop_reason": None,
    }
    base.update(kw)
    return RunFacts(**base)  # type: ignore[arg-type]


def test_scope_states_the_question_the_companies_the_data_dates_and_the_mode() -> None:
    text = scope_record(facts())
    assert "**Question asked:** Describe Acme." in text
    assert "ACME CORP (ACME)" in text
    assert "at most 5 page(s)" in text
    assert "retrieved 2026-10-15" in text
    assert "most recent as-of date" in text
    assert "2026-09-30" in text
    assert "replayed recorded provider responses" in text
    assert "None were needed" in text


def test_scope_lists_each_assumption_with_what_was_not_assumed() -> None:
    assumption = Assumption(
        assumption_id="a1",
        dimension="Entity",
        chosen="Acme Corp (ACME)",
        alternatives=("Acme Holdings",),
        rationale="The name matches one listed company.",
        confidence=0.9,
    )
    text = scope_record(facts(assumptions=(assumption,)))
    expected = "- Entity: Acme Corp (ACME). The name matches one listed company."
    assert expected in text
    assert "Not assumed: Acme Holdings." in text
    assert "**Alternatives you can ask for next.**" in text
    assert "- Entity: Acme Holdings." in text


def test_scope_offers_no_next_steps_when_nothing_was_assumed() -> None:
    assert "Alternatives you can ask for next" not in scope_record(facts())


def test_scope_with_no_evidence_says_no_data_date_applies() -> None:
    assert "No evidence was retrieved" in scope_record(
        facts(evidence=(), cited_evidence=frozenset())
    )


def test_methodology_reports_tools_fallbacks_failures_memory_and_the_budget() -> None:
    calls = (
        call("financial_data_api", ToolStatus.OK),
        call(
            "financial_data_api",
            ToolStatus.FALLBACK,
            served_by="financial_data_api:sec_xbrl",
            disclosure="FMP failed; XBRL served the same figures.",
            confidence_penalty=0.05,
        ),
        call("web_search", ToolStatus.ERROR),
    )
    text = methodology_record(facts(tool_calls=calls, stop_reason="the budget ended it"))
    assert "version 2, produced by default" in text
    assert "revised 1 time(s)" in text
    assert "| financial_data_api | 2 | fallback 1, ok 1 |" in text
    assert "| web_search | 1 | error 1 |" in text
    assert (
        "served by financial_data_api:sec_xbrl: FMP failed; XBRL served the same figures." in text
    )
    assert "0 failure(s) were recorded" in text
    assert "0 of 10 logical calls" in text
    assert "The run stopped early:** the budget ended it" in text
    assert "Confidence & Verification Notes" in text


def test_a_fallback_confidence_cost_is_stated_once() -> None:
    """The chain walker's disclosure already says it; a tool's own fallback does not (P50)."""
    walked = call(
        "financial_data_api",
        ToolStatus.FALLBACK,
        served_by="financial_data_api:sec_xbrl",
        disclosure="FMP failed. Confidence reduced by 0.05.",
        confidence_penalty=0.05,
    )
    own = call(
        "news_sentiment",
        ToolStatus.FALLBACK,
        served_by="news_sentiment:vader",
        disclosure="FinBERT could not load.",
        confidence_penalty=0.10,
    )
    text = methodology_record(facts(tool_calls=(walked, own)))
    assert text.count("Confidence reduced by 0.05.") == 1
    assert text.count("Confidence reduced by 0.10.") == 1


def test_methodology_counts_the_evidence_each_tool_produced_and_the_report_cites() -> None:
    cited = make_evidence("E2", "5").model_copy()
    text = methodology_record(
        facts(
            tool_calls=(call("test", ToolStatus.OK),),
            evidence=(make_evidence("E1", "1"), cited),
            cited_evidence=frozenset({"E2"}),
        )
    )
    assert "| test | 1 | ok 1 | 2 | 1 |" in text


def test_methodology_says_when_nothing_was_served_by_a_fallback_and_what_memory_did() -> None:
    text = methodology_record(facts(memory_note="memory was disabled for this run"))
    assert "No call was served by a fallback source." in text
    assert "Long-term memory: memory was disabled for this run" in text
    consulted = methodology_record(facts())
    assert "consulted before any external call: 0 record(s) returned" in consulted


def test_errors_recorded_are_counted_as_recovered_or_disclosed() -> None:
    err = ErrorRecord(
        error_id="e1",
        exception_type="TransientError",
        error_class=ErrorClass.TRANSIENT,
        component="tool",
        message="timeout",
        occurred_at=NOW,
        recovered=True,
        recovery_method="retry",
    )
    text = methodology_record(facts(errors=(err,)))
    assert "1 failure(s) were recorded; 1 were recovered" in text


def test_each_failure_is_listed_with_its_tool_kind_injection_and_outcome() -> None:
    injected = ErrorRecord(
        error_id="e1",
        exception_type="ToolTimeoutError",
        error_class=ErrorClass.TRANSIENT,
        error_kind="timeout",
        component="tool",
        tool="financial_data_api",
        message="[INJECTED FAULT] timeout injected for financial_data_api",
        occurred_at=NOW,
        recovered=True,
        recovery_method="retry",
        attempts=2,
    )
    lost = ErrorRecord(
        error_id="e2",
        exception_type="ToolAuthError",
        error_class=ErrorClass.PERMANENT,
        error_kind="auth",
        component="tool",
        tool="sec_filing_search",
        message="401 from the provider",
        occurred_at=NOW,
        disclosed=True,
    )
    text = methodology_record(facts(errors=(injected, lost)))
    assert "| financial_data_api | timeout | yes | 2 | recovered (retry) |" in text
    assert "| sec_filing_search | auth | no | 1 | not recovered; disclosed |" in text
