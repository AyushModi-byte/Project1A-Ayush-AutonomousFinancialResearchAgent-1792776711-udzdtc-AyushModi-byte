"""Tests for the domain models (Blueprint §3, §5).

The emphasis is on what the models *refuse*. Each validator exists because a specific financial
research error would otherwise be representable, so the tests assert the rejection and name the
failure mode it prevents.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from ara.models import (
    AmbiguityReport,
    Assumption,
    AttemptOutcome,
    AttemptRecord,
    Budgets,
    CalcRecord,
    CalcType,
    Citation,
    Claim,
    ClaimKind,
    Clarification,
    Conflict,
    ConflictCause,
    CoverageState,
    DegradationNote,
    DocType,
    EntityKind,
    EntityRef,
    ErrorClass,
    ErrorRecord,
    Evidence,
    EvidenceKind,
    FiscalConvention,
    Hint,
    Insight,
    InsightKind,
    Interpretation,
    MemoryRecord,
    MetricID,
    MetricResult,
    Period,
    PlanStep,
    Provenance,
    Quantity,
    QueryProfile,
    QueryType,
    ReportSection,
    Request,
    ResearchPlan,
    Resolution,
    ResolutionMethod,
    Scale,
    Thread,
    ThreadNode,
    ToolResult,
    ToolStatus,
    Triangulation,
    Unit,
    Urgency,
    Verdict,
    VerifChecks,
    VerifResult,
)

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)

Q3_2024 = Period(
    start=date(2024, 1, 1),
    end=date(2024, 3, 31),
    fiscal_label="FY2024Q3",
    convention=FiscalConvention.CALENDAR_JAN_DEC,
)

FILING_SOURCE = Provenance(
    tool="sec_filing_search",
    doc_type=DocType.FILING_10Q,
    tier=1,
    accession="0000320193-24-000081",
    retrieved_at=NOW,
)


def numeric_evidence(evidence_id: str = "E1", **overrides: object) -> Evidence:
    """Build a valid numeric evidence record."""
    payload: dict[str, object] = {
        "evidence_id": evidence_id,
        "kind": EvidenceKind.NUMERIC,
        "entity_id": "MSFT",
        "metric": "Revenue",
        "quantity": Quantity(
            value=Decimal("1234"), unit=Unit.CURRENCY, scale=Scale.MILLIONS, currency="USD"
        ),
        "period": Q3_2024,
        "source": FILING_SOURCE,
        "extraction_confidence": 0.95,
    }
    payload.update(overrides)
    return Evidence(**payload)  # type: ignore[arg-type]


# --------------------------------------------------------------------------- Period
def test_period_accepts_a_canonical_quarter() -> None:
    assert Q3_2024.fiscal_year == 2024
    assert Q3_2024.is_quarter is True


@pytest.mark.parametrize(
    "label", ["2024Q3", "FY24Q3", "FY2024Q5", "Q3 2024", "FY2024-Q3", "FY2024H3"]
)
def test_period_rejects_non_canonical_labels(label: str) -> None:
    with pytest.raises(ValidationError, match="not canonical"):
        Period(
            start=date(2024, 1, 1),
            end=date(2024, 3, 31),
            fiscal_label=label,
            convention=FiscalConvention.CALENDAR_JAN_DEC,
        )


def test_period_rejects_end_before_start() -> None:
    with pytest.raises(ValidationError, match="precedes start"):
        Period(
            start=date(2024, 3, 31),
            end=date(2024, 1, 1),
            fiscal_label="FY2024Q3",
            convention=FiscalConvention.CALENDAR_JAN_DEC,
        )


def test_period_rejects_a_quarter_label_spanning_a_year() -> None:
    """Order-of-magnitude check: a year mislabelled as a quarter is the classic FA-3 bug."""
    with pytest.raises(ValidationError, match="describes a quarter"):
        Period(
            start=date(2024, 1, 1),
            end=date(2024, 12, 31),
            fiscal_label="FY2024Q1",
            convention=FiscalConvention.CALENDAR_JAN_DEC,
        )


def test_period_rejects_an_annual_label_spanning_a_quarter() -> None:
    with pytest.raises(ValidationError, match="describes a annual"):
        Period(
            start=date(2024, 1, 1),
            end=date(2024, 3, 31),
            fiscal_label="FY2024",
            convention=FiscalConvention.CALENDAR_JAN_DEC,
        )


def test_period_accepts_a_52_week_retail_quarter() -> None:
    """A 13-week retail quarter is 91 days and must not trip the span check."""
    period = Period(
        start=date(2024, 2, 4),
        end=date(2024, 5, 4),
        fiscal_label="FY2024Q1",
        convention=FiscalConvention.FISCAL_52_53_WEEK,
    )
    assert period.is_quarter


def test_period_other_convention_requires_a_note() -> None:
    with pytest.raises(ValidationError, match="convention_note is required"):
        Period(
            start=date(2024, 1, 1),
            end=date(2024, 3, 31),
            fiscal_label="FY2024Q3",
            convention=FiscalConvention.OTHER,
        )


def test_same_label_under_different_conventions_is_not_comparable() -> None:
    """The whole reason a period carries its convention (PRD §36)."""
    april_march = Period(
        start=date(2023, 10, 1),
        end=date(2023, 12, 31),
        fiscal_label="FY2024Q3",
        convention=FiscalConvention.FISCAL_APR_MAR,
    )
    assert Q3_2024.fiscal_label == april_march.fiscal_label
    assert Q3_2024.comparable_to(april_march) is False


# --------------------------------------------------------------------------- Quantity
def test_quantity_applies_its_scale() -> None:
    quantity = Quantity(
        value=Decimal("1.5"), unit=Unit.CURRENCY, scale=Scale.BILLIONS, currency="USD"
    )
    assert quantity.base_value == Decimal("1500000000.0")


def test_currency_unit_requires_a_currency() -> None:
    with pytest.raises(ValidationError, match="requires a currency"):
        Quantity(value=Decimal("1"), unit=Unit.CURRENCY)


def test_non_currency_unit_rejects_a_currency() -> None:
    with pytest.raises(ValidationError, match="must not carry a currency"):
        Quantity(value=Decimal("5"), unit=Unit.PERCENT, currency="USD")


@pytest.mark.parametrize("unit", [Unit.PERCENT, Unit.RATIO, Unit.BASIS_POINTS])
def test_dimensionless_units_cannot_be_scaled(unit: Unit) -> None:
    """A margin "in millions" is nonsense and would corrupt every comparison against it."""
    with pytest.raises(ValidationError, match="cannot be scaled"):
        Quantity(value=Decimal("5"), unit=unit, scale=Scale.MILLIONS)


@pytest.mark.parametrize("code", ["US", "usdd", "1SD", "$"])
def test_quantity_rejects_a_malformed_currency_code(code: str) -> None:
    with pytest.raises(ValidationError, match="ISO 4217"):
        Quantity(value=Decimal("1"), unit=Unit.CURRENCY, currency=code)


def test_quantity_normalises_currency_case() -> None:
    assert Quantity(value=Decimal("1"), unit=Unit.CURRENCY, currency="usd").currency == "USD"


def test_relative_difference_compares_across_scales() -> None:
    """Millions versus units: the scale must be applied before comparing (source A4.2)."""
    in_millions = Quantity(
        value=Decimal("1000"), unit=Unit.CURRENCY, scale=Scale.MILLIONS, currency="USD"
    )
    in_units = Quantity(value=Decimal("1000000000"), unit=Unit.CURRENCY, currency="USD")
    assert in_millions.relative_difference(in_units) == Decimal("0")


def test_relative_difference_refuses_mismatched_units() -> None:
    percent = Quantity(value=Decimal("5"), unit=Unit.PERCENT)
    money = Quantity(value=Decimal("5"), unit=Unit.CURRENCY, currency="USD")
    with pytest.raises(ValueError, match="cannot compare"):
        percent.relative_difference(money)


def test_relative_difference_refuses_zero_denominator() -> None:
    zero = Quantity(value=Decimal("0"), unit=Unit.CURRENCY, currency="USD")
    one = Quantity(value=Decimal("1"), unit=Unit.CURRENCY, currency="USD")
    with pytest.raises(ValueError, match="against zero"):
        one.relative_difference(zero)


# --------------------------------------------------------------------------- EntityRef
def test_entity_ref_zero_pads_a_cik() -> None:
    assert EntityRef(name="Microsoft", kind=EntityKind.COMPANY, cik="789019").cik == "0000789019"


def test_entity_ref_uppercases_a_ticker() -> None:
    assert EntityRef(name="Microsoft", kind=EntityKind.COMPANY, ticker="msft").ticker == "MSFT"


def test_fully_confident_company_needs_an_identifier() -> None:
    """A company asserted with full confidence and no identifier cannot be verified (FA-4)."""
    with pytest.raises(ValidationError, match="cannot be fully resolved"):
        EntityRef(name="Some Private Co", kind=EntityKind.COMPANY)


def test_unidentified_company_is_allowed_at_lower_confidence() -> None:
    """Private companies have no ticker or CIK; PRD §15 requires handling them, with disclosure."""
    entity = EntityRef(name="Some Private Co", kind=EntityKind.COMPANY, confidence=0.6)
    assert entity.ticker is None


def test_sector_needs_no_identifier() -> None:
    assert EntityRef(name="Technology", kind=EntityKind.SECTOR).ticker is None


# --------------------------------------------------------------------------- Provenance
def test_provenance_requires_a_locator_for_retrieved_documents() -> None:
    with pytest.raises(ValidationError, match="needs a url or an accession"):
        Provenance(tool="web_search", doc_type=DocType.NEWS_ARTICLE, tier=4, retrieved_at=NOW)


def test_provenance_allows_a_calculation_without_a_locator() -> None:
    """A derived figure was not retrieved from anywhere, so it has nothing to point at."""
    assert (
        Provenance(
            tool="calculation_engine", doc_type=DocType.CALCULATION, tier=1, retrieved_at=NOW
        ).url
        is None
    )


def test_provenance_rejects_a_naive_timestamp() -> None:
    with pytest.raises(ValidationError, match="timezone-aware"):
        Provenance(
            tool="sec_filing_search",
            doc_type=DocType.FILING_10K,
            tier=1,
            accession="x" * 12,
            retrieved_at=datetime(2026, 10, 1, 12, 0),
        )


def test_provenance_rejects_an_inverted_char_span() -> None:
    with pytest.raises(ValidationError, match=r"valid \[start, end\]"):
        Provenance(
            tool="sec_filing_search",
            doc_type=DocType.FILING_10K,
            tier=1,
            accession="x" * 12,
            retrieved_at=NOW,
            char_span=(500, 100),
        )


# --------------------------------------------------------------------------- Evidence
def test_numeric_evidence_requires_number_metric_and_period() -> None:
    with pytest.raises(ValidationError, match="missing quantity, metric, period"):
        Evidence(
            evidence_id="E1",
            kind=EvidenceKind.NUMERIC,
            source=FILING_SOURCE,
            extraction_confidence=0.9,
            as_of=NOW,
        )


def test_textual_evidence_requires_text() -> None:
    with pytest.raises(ValidationError, match="must carry text"):
        Evidence(
            evidence_id="E2",
            kind=EvidenceKind.TEXTUAL,
            source=FILING_SOURCE,
            extraction_confidence=0.9,
            as_of=NOW,
        )


def test_evidence_must_be_placeable_in_time() -> None:
    with pytest.raises(ValidationError, match="neither a period nor an as_of"):
        Evidence(
            evidence_id="E3",
            kind=EvidenceKind.TEXTUAL,
            text="Management discussed supply chain risk.",
            source=FILING_SOURCE,
            extraction_confidence=0.9,
        )


def test_restated_evidence_must_name_what_it_supersedes() -> None:
    with pytest.raises(ValidationError, match="names nothing it supersedes"):
        numeric_evidence(restated=True)


def test_evidence_origin_key_groups_by_entity_metric_period() -> None:
    assert numeric_evidence().origin_key == "MSFT|Revenue|FY2024Q3"


def test_tier_one_evidence_is_primary() -> None:
    assert numeric_evidence().is_primary is True


def test_evidence_is_frozen() -> None:
    with pytest.raises(ValidationError, match="frozen"):
        numeric_evidence().extraction_confidence = 0.1


# --------------------------------------------------------------------------- ToolResult
def test_ok_result_needs_data() -> None:
    """An empty success is a partial result; conflating them hides a gap."""
    with pytest.raises(ValidationError, match="empty success"):
        ToolResult(tool="financial_data_api", status=ToolStatus.OK)


def test_error_result_needs_a_message() -> None:
    with pytest.raises(ValidationError, match="error status with no error message"):
        ToolResult(tool="financial_data_api", status=ToolStatus.ERROR)


def test_fallback_result_must_name_its_source_and_cost_confidence() -> None:
    with pytest.raises(ValidationError, match="without naming served_by"):
        ToolResult(
            tool="earnings_transcript",
            status=ToolStatus.FALLBACK,
            data={"text": "..."},
            confidence_penalty=0.1,
        )
    with pytest.raises(ValidationError, match="applied no confidence penalty"):
        ToolResult(
            tool="earnings_transcript",
            status=ToolStatus.FALLBACK,
            data={"text": "..."},
            served_by="sec_filing_search",
        )


def test_cache_hit_cannot_have_network_attempts() -> None:
    attempt = AttemptRecord(attempt=1, tool="x", outcome=AttemptOutcome.SUCCESS)
    with pytest.raises(ValidationError, match="cache hit cannot have made network attempts"):
        ToolResult(
            tool="web_search",
            status=ToolStatus.OK,
            data={"results": []},
            cache_hit=True,
            attempts=(attempt,),
        )


def test_partial_and_fallback_both_count_as_succeeded() -> None:
    partial = ToolResult(tool="t", status=ToolStatus.PARTIAL, data={"a": 1})
    assert partial.succeeded is True
    assert ToolResult(tool="t", status=ToolStatus.ERROR, error="boom").succeeded is False


# --------------------------------------------------------------------------- AttemptRecord
def test_failed_attempt_must_carry_an_error_class() -> None:
    with pytest.raises(ValidationError, match="with no error_class"):
        AttemptRecord(attempt=1, tool="sec_filing_search", outcome=AttemptOutcome.TIMEOUT)


def test_jitter_cannot_exceed_its_delay() -> None:
    """ERR-001: jitter is part of the backoff delay, not added on top of it."""
    with pytest.raises(ValidationError, match="exceeds delay_ms"):
        AttemptRecord(
            attempt=2,
            tool="t",
            outcome=AttemptOutcome.SUCCESS,
            delay_ms=100,
            jitter_ms=500,
        )


# --------------------------------------------------------------------------- MemoryRecord
def test_memory_record_requires_a_locator() -> None:
    with pytest.raises(ValidationError, match="could not be verified"):
        MemoryRecord(
            id="rec-1",
            content="Revenue grew.",
            source_type=DocType.FILING_10K,
            date=NOW,
            confidence=0.9,
            researcher_session="session-1",
            tier=1,
            content_hash="a" * 32,
            created_at=NOW,
        )


def test_memory_record_cannot_expire_before_creation() -> None:
    with pytest.raises(ValidationError, match="expires at or before"):
        MemoryRecord(
            id="rec-2",
            content="x",
            source_type=DocType.NEWS_ARTICLE,
            date=NOW,
            confidence=0.5,
            researcher_session="session-1",
            tier=4,
            source_url="https://example.com/a",
            content_hash="b" * 32,
            created_at=NOW,
            ttl_expires_at=NOW,
        )


def test_memory_record_staleness_is_evaluated_against_an_injected_now() -> None:
    record = MemoryRecord(
        id="rec-3",
        content="x",
        source_type=DocType.NEWS_ARTICLE,
        date=NOW,
        confidence=0.5,
        researcher_session="session-1",
        tier=4,
        source_url="https://example.com/a",
        content_hash="c" * 32,
        created_at=NOW,
        ttl_expires_at=datetime(2026, 10, 8, tzinfo=UTC),
    )
    assert record.is_stale(datetime(2026, 10, 7, tzinfo=UTC)) is False
    assert record.is_stale(datetime(2026, 10, 9, tzinfo=UTC)) is True


def test_derived_hint_must_cite_its_episodes() -> None:
    with pytest.raises(ValidationError, match="names no source episodes"):
        Hint(hint_id="h1", text="Transcripts first", derived=True, support_count=3)


# --------------------------------------------------------------------------- synthesis
def test_conflict_needs_at_least_two_distinct_members() -> None:
    with pytest.raises(ValidationError, match="at least 2 items"):
        Conflict(
            conflict_id="cf1",
            entity_id="MSFT",
            metric="Revenue",
            period=Q3_2024,
            members=("E1",),
            detected_by="numeric_detector",
        )
    with pytest.raises(ValidationError, match="duplicate evidence id"):
        Conflict(
            conflict_id="cf1",
            entity_id="MSFT",
            metric="Revenue",
            period=Q3_2024,
            members=("E1", "E1"),
            detected_by="numeric_detector",
        )


def test_tier_rule_cannot_be_used_on_a_reconcilable_cause() -> None:
    """PRD §38 applies the tier rule only after unit, scope, temporal and restatement checks."""
    with pytest.raises(ValidationError, match="is reconcilable"):
        Resolution(
            conflict_id="cf1",
            method=ResolutionMethod.HIGHEST_TIER,
            cause=ConflictCause.UNIT_OR_SCALE,
            chosen_evidence=("E1",),
            rationale="preferred the filing",
            disclosure_text="Filing preferred.",
            confidence=0.9,
        )


def test_reported_range_needs_at_least_two_values() -> None:
    with pytest.raises(ValidationError, match="range needs at least two"):
        Resolution(
            conflict_id="cf1",
            method=ResolutionMethod.RANGE_REPORTED,
            cause=ConflictCause.TRUE_DISAGREEMENT,
            chosen_evidence=("E1",),
            rationale="sources disagree",
            disclosure_text="Range reported.",
            confidence=0.4,
        )


def test_restatement_resolution_must_name_superseded_evidence() -> None:
    with pytest.raises(ValidationError, match="must name the superseded evidence"):
        Resolution(
            conflict_id="cf1",
            method=ResolutionMethod.RESTATEMENT_LATEST,
            cause=ConflictCause.RESTATEMENT,
            chosen_evidence=("E2",),
            rationale="later filing restates",
            disclosure_text="Restated from X to Y.",
            confidence=0.95,
        )


def test_unresolved_conflict_must_state_residual_uncertainty() -> None:
    with pytest.raises(ValidationError, match="residual uncertainty"):
        Resolution(
            conflict_id="cf1",
            method=ResolutionMethod.UNRESOLVED,
            cause=ConflictCause.UNKNOWN,
            rationale="cannot tell",
            disclosure_text="Unresolved.",
            confidence=0.2,
        )


def test_evidence_cannot_be_both_chosen_and_rejected() -> None:
    with pytest.raises(ValidationError, match="both chosen and rejected"):
        Resolution(
            conflict_id="cf1",
            method=ResolutionMethod.HIGHEST_TIER,
            cause=ConflictCause.TRUE_DISAGREEMENT,
            chosen_evidence=("E1",),
            rejected_evidence=("E1",),
            rationale="r",
            disclosure_text="d",
            confidence=0.8,
        )


def test_triangulation_single_source_flag_must_match_origin_count() -> None:
    with pytest.raises(ValidationError, match="contradicts independent_origins"):
        Triangulation(
            triangulation_id="tri1",
            entity_id="MSFT",
            metric="Revenue",
            period=Q3_2024,
            evidence_ids=("E1",),
            independent_origins=1,
            agreeing_count=0,
            tolerance=Decimal("0.01"),
            agreed=False,
            single_source=False,
        )


def test_single_source_triangulation_requires_a_confidence_cap() -> None:
    """PRD §39: a single-source figure is flagged and its confidence capped."""
    with pytest.raises(ValidationError, match="confidence cap"):
        Triangulation(
            triangulation_id="tri1",
            entity_id="MSFT",
            metric="Revenue",
            period=Q3_2024,
            evidence_ids=("E1",),
            independent_origins=1,
            agreeing_count=0,
            tolerance=Decimal("0.01"),
            agreed=False,
            single_source=True,
        )


def test_agreement_requires_two_agreeing_sources() -> None:
    with pytest.raises(ValidationError, match="at least two agreeing"):
        Triangulation(
            triangulation_id="tri1",
            entity_id="MSFT",
            metric="Revenue",
            period=Q3_2024,
            evidence_ids=("E1", "E2"),
            independent_origins=2,
            agreeing_count=1,
            tolerance=Decimal("0.01"),
            agreed=True,
        )


def test_cross_source_insight_needs_more_than_one_source() -> None:
    with pytest.raises(ValidationError, match="cross-source synthesis from a single"):
        Insight(
            insight_id="ins1",
            kind=InsightKind.CROSS_SOURCE_SYNTHESIS,
            statement="Growth is slowing.",
            evidence_ids=("E1",),
            confidence=0.7,
        )


def test_thread_single_source_flag_must_match_its_source_types() -> None:
    node = ThreadNode(label="Q3 revenue", evidence_ids=("E1",))
    with pytest.raises(ValidationError, match="contradicts 1 distinct source types"):
        Thread(
            thread_id="th1",
            theme="Cloud growth",
            thesis="Growth is decelerating.",
            nodes=(node,),
            source_types=("10-Q",),
            single_source=False,
            confidence=0.6,
        )


def test_dcf_requires_stated_assumptions() -> None:
    """CLAUDE.md §0.7: scenario work is labelled INTERPRETATION with stated assumptions."""
    with pytest.raises(ValidationError, match="must state its assumptions"):
        CalcRecord(
            calc_id="C1",
            calc_type=CalcType.DCF,
            inputs={"fcf": Quantity(value=Decimal("100"), unit=Unit.CURRENCY, currency="USD")},
            input_evidence_ids=("E1",),
            formula="sum(fcf / (1+r)**t)",
            result=Quantity(value=Decimal("900"), unit=Unit.CURRENCY, currency="USD"),
        )


def test_calculation_requires_input_evidence() -> None:
    with pytest.raises(ValidationError, match="at least 1 item"):
        CalcRecord(
            calc_id="C2",
            calc_type=CalcType.MARGIN,
            inputs={"x": Quantity(value=Decimal("1"), unit=Unit.RATIO)},
            input_evidence_ids=(),
            formula="a/b",
            result=Quantity(value=Decimal("0.1"), unit=Unit.RATIO),
        )


# --------------------------------------------------------------------------- claims and reports
def test_numeric_claim_requires_evidence_or_a_calculation() -> None:
    """Blueprint §10's central rule, and the definition of a hallucination (FA-5)."""
    with pytest.raises(ValidationError, match="untraceable number is a hallucination"):
        Claim(
            claim_id="cl1",
            text="Revenue was $1.2bn.",
            kind=ClaimKind.FACT,
            numeric=Quantity(
                value=Decimal("1.2"), unit=Unit.CURRENCY, scale=Scale.BILLIONS, currency="USD"
            ),
            section=ReportSection.FINANCIAL_ANALYSIS,
            confidence=0.9,
        )


def test_calculation_claim_must_name_a_calculation() -> None:
    with pytest.raises(ValidationError, match="names no calculation record"):
        Claim(
            claim_id="cl2",
            text="Margin improved 120bps.",
            kind=ClaimKind.CALCULATION,
            evidence_ids=("E1",),
            section=ReportSection.QUANTITATIVE_ANALYSIS,
            confidence=0.8,
        )


def test_fact_claim_must_cite_evidence() -> None:
    with pytest.raises(ValidationError, match="at best an INTERPRETATION"):
        Claim(
            claim_id="cl3",
            text="The company leads the market.",
            kind=ClaimKind.FACT,
            section=ReportSection.COMPETITIVE_POSITION,
            confidence=0.5,
        )


def test_uncertainty_claim_cannot_assert_a_figure() -> None:
    with pytest.raises(ValidationError, match="state the gap instead"):
        Claim(
            claim_id="cl4",
            text="Segment revenue is unknown.",
            kind=ClaimKind.UNCERTAINTY,
            numeric=Quantity(value=Decimal("1"), unit=Unit.CURRENCY, currency="USD"),
            evidence_ids=("E1",),
            section=ReportSection.DATA_LIMITATIONS,
            confidence=0.3,
        )


def test_interpretation_may_stand_on_evidence_without_a_number() -> None:
    claim = Claim(
        claim_id="cl5",
        text="Growth appears to be decelerating.",
        kind=ClaimKind.INTERPRETATION,
        evidence_ids=("E1", "E2"),
        section=ReportSection.OUTLOOK_SCENARIOS,
        confidence=0.6,
    )
    assert claim.is_grounded is True


def test_verified_verdict_cannot_override_a_failed_check() -> None:
    """ADR-008: deterministic checks are not overridable by an LLM judgement."""
    with pytest.raises(ValidationError, match="not overridable"):
        VerifResult(
            claim_id="cl1",
            verdict=Verdict.VERIFIED,
            checks=VerifChecks(numeric=False, citation=True),
            confidence=0.9,
        )


def test_corrected_verdict_needs_the_new_text() -> None:
    with pytest.raises(ValidationError, match="carries no new text"):
        VerifResult(claim_id="cl1", verdict=Verdict.CORRECTED, confidence=0.8)


@pytest.mark.parametrize("verdict", [Verdict.REMOVED, Verdict.DOWNGRADED, Verdict.UNVERIFIABLE])
def test_negative_verdicts_must_explain_themselves(verdict: Verdict) -> None:
    with pytest.raises(ValidationError, match="must explain itself"):
        VerifResult(claim_id="cl1", verdict=verdict, confidence=0.2)


def test_verif_checks_reports_which_checks_ran() -> None:
    checks = VerifChecks(numeric=True, citation=False)
    assert set(checks.applied) == {"numeric", "citation"}
    assert checks.any_failed is True


def test_citation_must_be_locatable() -> None:
    with pytest.raises(ValidationError, match="neither a url nor an accession"):
        Citation(
            marker="[E1]",
            evidence_id="E1",
            source_type="10-Q",
            retrieved_at=NOW,
            tier=1,
        )


def test_degradation_note_confidence_delta_cannot_be_positive() -> None:
    """A disclosed gap never increases confidence."""
    with pytest.raises(ValidationError, match="less than or equal to 0"):
        DegradationNote(
            section=ReportSection.RISK_ASSESSMENT,
            cause="SEC API unavailable",
            tried=("sec_filing_search", "efts"),
            impact="Risk factors incomplete",
            user_suggestion="Retry later",
            confidence_delta=0.1,
        )


def test_degradation_note_must_say_what_was_tried() -> None:
    with pytest.raises(ValidationError, match="at least 1 item"):
        DegradationNote(
            section=ReportSection.RISK_ASSESSMENT,
            cause="unavailable",
            tried=(),
            impact="incomplete",
            user_suggestion="retry",
        )


# --------------------------------------------------------------------------- planning
def test_request_rejects_a_deadline_before_arrival() -> None:
    with pytest.raises(ValidationError, match="at or before received_at"):
        Request(query="x", received_at=NOW, deadline=NOW)


@pytest.mark.parametrize(
    ("urgency", "minutes"), [(Urgency.STANDARD, 240), (Urgency.URGENT, 60), (Urgency.CRITICAL, 30)]
)
def test_request_sla_matches_the_urgency(urgency: Urgency, minutes: int) -> None:
    assert Request(query="x", received_at=NOW, urgency=urgency).sla_minutes == minutes


def test_high_ambiguity_must_name_what_is_missing() -> None:
    with pytest.raises(ValidationError, match="no missing_dimensions are named"):
        QueryProfile(query_type=QueryType.AMBIGUOUS_MARKET, complexity=4, ambiguity=0.9)


def test_asking_requires_high_ambiguity_and_diverging_plans() -> None:
    """PRD §15's ask-or-assume rule, enforced in the model."""
    interpretations = (
        Interpretation(label="US large-cap banks", probability=0.6),
        Interpretation(label="Regional banks", probability=0.4),
    )
    with pytest.raises(ValidationError, match=r"requires ambiguity >= 0.75"):
        AmbiguityReport(
            ambiguity=0.5,
            interpretations=interpretations,
            missing_dimensions=("entity set",),
            decision="ask",
            plans_diverge=True,
            rationale="unclear",
        )
    with pytest.raises(ValidationError, match=r"requires ambiguity >= 0.75"):
        AmbiguityReport(
            ambiguity=0.9,
            interpretations=interpretations,
            missing_dimensions=("entity set",),
            decision="ask",
            plans_diverge=False,
            rationale="unclear",
        )


def test_assume_decision_is_allowed_at_high_ambiguity() -> None:
    report = AmbiguityReport(
        ambiguity=0.9,
        interpretations=(Interpretation(label="US large-cap banks", probability=1.0),),
        missing_dimensions=("entity set",),
        decision="assume",
        plans_diverge=False,
        rationale="single plausible reading dominates",
    )
    assert report.decision == "assume"


def test_unambiguous_cannot_have_missing_dimensions() -> None:
    with pytest.raises(ValidationError, match="not unambiguous"):
        AmbiguityReport(
            ambiguity=0.1,
            missing_dimensions=("time window",),
            decision="unambiguous",
            rationale="clear",
        )


def test_clarification_answer_and_timestamp_are_paired() -> None:
    with pytest.raises(ValidationError, match="must be set together"):
        Clarification(question="Which banks?", asked_at=NOW, answer="US large-cap")


def test_memory_substitution_needs_a_rationale() -> None:
    with pytest.raises(ValidationError, match=r"gives no\s+rationale"):
        PlanStep(
            step_id="s1",
            objective="Get revenue",
            tool_candidates=("financial_data_api",),
            expected_output="statements",
            success_criteria="revenue found",
            priority=1,
            est_calls=1,
            satisfiable_from_memory=True,
        )


def test_plan_rejects_a_dependency_cycle() -> None:
    steps = (
        PlanStep(
            step_id="s1",
            objective="a",
            tool_candidates=("t",),
            expected_output="o",
            success_criteria="c",
            priority=1,
            est_calls=1,
            depends_on=("s2",),
        ),
        PlanStep(
            step_id="s2",
            objective="b",
            tool_candidates=("t",),
            expected_output="o",
            success_criteria="c",
            priority=1,
            est_calls=1,
        ),
    )
    with pytest.raises(ValidationError, match="must form a DAG"):
        ResearchPlan(plan_id="p1", steps=steps, created_at=NOW, rationale="r", est_total_calls=2)


def test_plan_rejects_an_unknown_dependency() -> None:
    step = PlanStep(
        step_id="s1",
        objective="a",
        tool_candidates=("t",),
        expected_output="o",
        success_criteria="c",
        priority=1,
        est_calls=1,
        depends_on=("nope",),
    )
    with pytest.raises(ValidationError, match="unknown step"):
        ResearchPlan(plan_id="p1", steps=(step,), created_at=NOW, rationale="r", est_total_calls=1)


def test_plan_total_must_cover_its_steps() -> None:
    step = PlanStep(
        step_id="s1",
        objective="a",
        tool_candidates=("t",),
        expected_output="o",
        success_criteria="c",
        priority=1,
        est_calls=5,
    )
    with pytest.raises(ValidationError, match="below the sum of"):
        ResearchPlan(plan_id="p1", steps=(step,), created_at=NOW, rationale="r", est_total_calls=1)


def test_plan_step_lookup_raises_for_an_unknown_id() -> None:
    step = PlanStep(
        step_id="s1",
        objective="a",
        tool_candidates=("t",),
        expected_output="o",
        success_criteria="c",
        priority=1,
        est_calls=1,
    )
    plan = ResearchPlan(
        plan_id="p1", steps=(step,), created_at=NOW, rationale="r", est_total_calls=1
    )
    assert plan.step("s1").objective == "a"
    with pytest.raises(KeyError, match="has no step"):
        plan.step("s9")


# --------------------------------------------------------------------------- budgets
def test_budget_attempts_must_cover_its_calls() -> None:
    with pytest.raises(ValidationError, match="below max_logical_calls"):
        Budgets(max_logical_calls=20, max_attempts=5, max_tokens=100_000)


def test_budget_tracks_what_remains() -> None:
    budgets = Budgets(max_logical_calls=20, max_attempts=40, max_tokens=1000)
    budgets.logical_calls_used = 20
    assert budgets.calls_remaining == 0
    assert budgets.exhausted() is True


def test_budget_deadline_exhaustion_uses_an_injected_now() -> None:
    budgets = Budgets(max_logical_calls=20, max_attempts=40, max_tokens=1000, deadline=NOW)
    assert budgets.exhausted(datetime(2026, 10, 1, 11, 0, tzinfo=UTC)) is False
    assert budgets.exhausted(datetime(2026, 10, 1, 13, 0, tzinfo=UTC)) is True


def test_budget_is_mutable_unlike_the_records_of_fact() -> None:
    budgets = Budgets(max_logical_calls=5, max_attempts=10, max_tokens=100)
    budgets.tokens_used = 40
    assert budgets.tokens_remaining == 60


# --------------------------------------------------------------------------- runtime
def test_unrecovered_error_must_be_disclosed() -> None:
    with pytest.raises(ValidationError, match="silent gap"):
        ErrorRecord(
            error_id="err1",
            error_class=ErrorClass.TRANSIENT,
            exception_type="LLMTimeoutError",
            message="timed out",
            component="tool_runner",
            occurred_at=NOW,
        )


def test_recovered_error_must_name_its_method() -> None:
    with pytest.raises(ValidationError, match="names no recovery_method"):
        ErrorRecord(
            error_id="err2",
            error_class=ErrorClass.TRANSIENT,
            exception_type="LLMTimeoutError",
            message="timed out",
            component="tool_runner",
            occurred_at=NOW,
            recovered=True,
        )


def test_error_record_retryability_follows_its_class() -> None:
    record = ErrorRecord(
        error_id="err3",
        error_class=ErrorClass.QUOTA,
        exception_type="QuotaExhaustedError",
        message="daily limit",
        component="tool_runner",
        occurred_at=NOW,
        disclosed=True,
    )
    assert record.retryable is False


def test_metric_without_a_value_must_say_why() -> None:
    with pytest.raises(ValidationError, match="report the gap, not a silent zero"):
        MetricResult(metric_id=MetricID.CO_4, method="auto")


def test_metric_cannot_carry_both_value_and_reason() -> None:
    with pytest.raises(ValidationError, match="both a value and a reason"):
        MetricResult(metric_id=MetricID.AB_1, value=0.8, method="auto", reason_if_none="n/a")


def test_judged_metric_must_name_its_judge() -> None:
    """Blueprint §11: judge attribution is required so bias stays auditable (R8)."""
    with pytest.raises(ValidationError, match="names no judge_model"):
        MetricResult(metric_id=MetricID.AD_1, value=3.0, method="judge")


def test_missing_metric_cannot_claim_a_target_outcome() -> None:
    with pytest.raises(ValidationError, match="met_target cannot be determined"):
        MetricResult(
            metric_id=MetricID.CO_4,
            method="auto",
            reason_if_none="10-K risk factors unavailable",
            met_target=False,
        )


def test_metric_result_accepts_an_honest_gap() -> None:
    result = MetricResult(
        metric_id=MetricID.CO_4,
        method="auto",
        reason_if_none="10-K risk factors unavailable; disclosed in Data Limitations",
    )
    assert result.value is None


# --------------------------------------------------------------------------- misc invariants
def test_unknown_fields_are_rejected_everywhere() -> None:
    """A renamed provider field must fail loudly rather than vanish."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Assumption(
            assumption_id="a1",
            dimension="entity set",
            chosen="US large-cap banks",
            rationale="most common reading",
            confidence=0.7,
            typo_field="oops",  # type: ignore[call-arg]
        )


def test_report_section_coverage_default_is_complete() -> None:
    assert CoverageState.COMPLETE.value == "complete"
