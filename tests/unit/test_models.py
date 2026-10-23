"""Tests for the domain models (Blueprint §3, §5).

The emphasis is on what the models *refuse*. Each validator exists because a specific financial
research error would otherwise be representable, so the tests assert the rejection and name the
failure mode it prevents.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from ara.models import (
    AttemptOutcome,
    AttemptRecord,
    Conflict,
    ConflictCause,
    DocType,
    EntityKind,
    EntityRef,
    Evidence,
    EvidenceKind,
    FiscalConvention,
    Hint,
    MemoryRecord,
    Period,
    Provenance,
    Quantity,
    Resolution,
    ResolutionMethod,
    Scale,
    ToolResult,
    ToolStatus,
    Triangulation,
    Unit,
)
from tests.unit.test_models_support import (
    FILING_SOURCE,
    NOW,
    Q3_2024,
    numeric_evidence,
)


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
