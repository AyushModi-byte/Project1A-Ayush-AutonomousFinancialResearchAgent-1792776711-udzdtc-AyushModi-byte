"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from ara.models import (
    AmbiguityReport,
    Assumption,
    Budgets,
    CalcRecord,
    CalcType,
    Citation,
    Claim,
    ClaimKind,
    Clarification,
    CoverageState,
    DegradationNote,
    ErrorClass,
    ErrorRecord,
    Insight,
    InsightKind,
    Interpretation,
    MetricID,
    MetricResult,
    PlanStep,
    Quantity,
    QueryProfile,
    QueryType,
    ReportSection,
    Request,
    ResearchPlan,
    Scale,
    Thread,
    ThreadNode,
    Triangulation,
    Unit,
    Urgency,
    Verdict,
    VerifChecks,
    VerifResult,
)
from tests.unit.test_models_support import (
    NOW,
    Q3_2024,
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
