"""Tests for ResearchState and its reducers (PRD §13, Blueprint §3).

Two things matter here. First, **completeness**: every field Blueprint §3 specifies must exist, so a
later prompt cannot reach for one that was quietly dropped. Second, **idempotent merging**: a node
that runs twice must not double-count, because a replayed superstep would otherwise inflate every
metric computed from the state.
"""

from datetime import UTC, date, datetime
from decimal import Decimal

from ara.models import (
    AttemptOutcome,
    AttemptRecord,
    BreakerState,
    Budgets,
    CoverageState,
    DocType,
    ErrorClass,
    ErrorRecord,
    Evidence,
    EvidenceKind,
    FiscalConvention,
    MemoryHit,
    MetricID,
    MetricResult,
    Period,
    Provenance,
    Quantity,
    Request,
    ResearchState,
    Scale,
    StepStatus,
    Unit,
    append_memory_hits,
    append_unique,
    append_unique_by_id,
    merge_latency,
    merge_mapping,
    merge_token_usage,
    new_state,
    reducer_for,
    state_field_names,
)
from ara.usage import TokenUsage

NOW = datetime(2026, 10, 1, 12, 0, tzinfo=UTC)

#: Every field Blueprint §3's table specifies. The table's first row covers two fields.
BLUEPRINT_3_FIELDS = frozenset(
    {
        "session_id",
        "trace_id",
        "query_raw",
        "request",
        "query_profile",
        "entities",
        "ambiguity",
        "assumptions",
        "clarification",
        "memory_hits",
        "strategy_hints",
        "plan",
        "plan_history",
        "current_step",
        "step_status",
        "coverage",
        "tool_calls",
        "tool_attempts",
        "call_fingerprints",
        "circuit_state",
        "budgets",
        "gathered_raw",
        "evidence",
        "conflicts",
        "resolutions",
        "triangulations",
        "insights",
        "narrative_threads",
        "calculations",
        "draft_report",
        "claims",
        "verification_results",
        "degradation_notes",
        "errors",
        "final_report",
        "metrics",
        "token_usage",
        "latency",
        "trace_ref",
    }
)


def evidence(evidence_id: str, value: str = "1000") -> Evidence:
    """Build a valid numeric evidence record with the given id."""
    return Evidence(
        evidence_id=evidence_id,
        kind=EvidenceKind.NUMERIC,
        entity_id="MSFT",
        metric="Revenue",
        quantity=Quantity(
            value=Decimal(value), unit=Unit.CURRENCY, scale=Scale.MILLIONS, currency="USD"
        ),
        period=Period(
            start=date(2024, 1, 1),
            end=date(2024, 3, 31),
            fiscal_label="FY2024Q3",
            convention=FiscalConvention.CALENDAR_JAN_DEC,
        ),
        source=Provenance(
            tool="sec_filing_search",
            doc_type=DocType.FILING_10Q,
            tier=1,
            accession="0000320193-24-000081",
            retrieved_at=NOW,
        ),
        extraction_confidence=0.95,
    )


def starting_state() -> ResearchState:
    """Build a fresh state for a run."""
    return new_state(
        session_id="ses_abc",
        trace_id="tr_abc",
        query_raw="Profile Microsoft",
        request=Request(query="Profile Microsoft", received_at=NOW),
        budgets=Budgets(max_logical_calls=20, max_attempts=40, max_tokens=100_000),
    )


# --------------------------------------------------------------------------- completeness
def test_state_declares_every_blueprint_field() -> None:
    missing = BLUEPRINT_3_FIELDS - state_field_names()
    assert not missing, f"ResearchState is missing Blueprint §3 field(s): {sorted(missing)}"


def test_state_declares_no_unexplained_extra_fields() -> None:
    """An extra field is not wrong, but it should be a deliberate addition, not an accident."""
    assert state_field_names() - BLUEPRINT_3_FIELDS == set()


def test_new_state_populates_every_field() -> None:
    """A node must never have to distinguish "absent" from "empty"."""
    state = starting_state()
    assert set(state) == state_field_names() - {"query_profile", "ambiguity", "plan"}


def test_new_state_starts_collections_empty() -> None:
    state = starting_state()
    assert state["evidence"] == ()
    assert state["metrics"] == {}
    assert state["call_fingerprints"] == frozenset()
    assert state["draft_report"] is None


# --------------------------------------------------------------------------- reducer wiring
def test_append_fields_carry_a_reducer() -> None:
    for field in ("evidence", "tool_calls", "claims", "errors", "insights"):
        assert reducer_for(field) is append_unique_by_id, field


def test_status_mappings_use_last_write_wins_merge() -> None:
    for field in ("step_status", "coverage", "circuit_state", "metrics", "gathered_raw"):
        assert reducer_for(field) is merge_mapping, field


def test_accounting_fields_use_summing_reducers() -> None:
    assert reducer_for("token_usage") is merge_token_usage
    assert reducer_for("latency") is merge_latency


def test_pointer_fields_have_no_reducer() -> None:
    """``current_step`` and ``plan`` are replaced, not accumulated."""
    for field in ("current_step", "plan", "draft_report", "final_report", "budgets"):
        assert reducer_for(field) is None, field


# --------------------------------------------------------------------------- dedupe semantics
def test_append_unique_by_id_appends_new_records() -> None:
    merged = append_unique_by_id((evidence("E1"),), (evidence("E2"),))
    assert [item.evidence_id for item in merged] == ["E1", "E2"]


def test_append_unique_by_id_drops_a_repeated_id() -> None:
    """The replay case: a re-run node re-emits E1 and must not double it."""
    merged = append_unique_by_id((evidence("E1"),), (evidence("E1"), evidence("E2")))
    assert [item.evidence_id for item in merged] == ["E1", "E2"]


def test_first_occurrence_wins_on_a_repeated_id() -> None:
    """Keeping the first makes the merge order-independent for a replay."""
    merged = append_unique_by_id((evidence("E1", "1000"),), (evidence("E1", "9999"),))
    assert merged[0].quantity is not None
    assert merged[0].quantity.value == Decimal("1000")


def test_append_unique_by_id_is_idempotent() -> None:
    first = append_unique_by_id((), (evidence("E1"), evidence("E2")))
    assert append_unique_by_id(first, first) == first


def test_append_unique_by_id_handles_empty_inputs() -> None:
    assert append_unique_by_id(None, None) == ()
    assert append_unique_by_id(None, (evidence("E1"),))[0].evidence_id == "E1"
    assert append_unique_by_id((evidence("E1"),), None)[0].evidence_id == "E1"


def test_append_unique_dedupes_whole_values() -> None:
    """Attempt records have no id, so identity is the record itself."""
    attempt = AttemptRecord(attempt=1, tool="sec_filing_search", outcome=AttemptOutcome.SUCCESS)
    merged = append_unique((attempt,), (attempt,))
    assert len(merged) == 1


def test_append_unique_keeps_genuinely_different_attempts() -> None:
    first = AttemptRecord(
        attempt=1, tool="t", outcome=AttemptOutcome.TIMEOUT, error_class="transient"
    )
    second = AttemptRecord(attempt=2, tool="t", outcome=AttemptOutcome.SUCCESS)
    assert len(append_unique((first,), (second,))) == 2


def test_error_records_dedupe_by_error_id() -> None:
    record = ErrorRecord(
        error_id="err1",
        error_class=ErrorClass.TRANSIENT,
        exception_type="LLMTimeoutError",
        message="timed out",
        component="tool_runner",
        occurred_at=NOW,
        recovered=True,
        recovery_method="retry",
    )
    assert len(append_unique_by_id((record,), (record,))) == 1


# --------------------------------------------------------------------------- mapping reducers
def test_merge_mapping_lets_the_newer_status_win() -> None:
    merged = merge_mapping(
        {"s1": StepStatus.IN_PROGRESS, "s2": StepStatus.PENDING},
        {"s1": StepStatus.DONE},
    )
    assert merged == {"s1": StepStatus.DONE, "s2": StepStatus.PENDING}


def test_merge_mapping_handles_breaker_transitions() -> None:
    merged = merge_mapping({"fmp": BreakerState.OPEN}, {"fmp": BreakerState.HALF_OPEN})
    assert merged["fmp"] is BreakerState.HALF_OPEN


def test_merge_mapping_replaces_coverage_state() -> None:
    merged = merge_mapping(
        {"risk_assessment": CoverageState.PARTIAL},
        {"risk_assessment": CoverageState.COMPLETE},
    )
    assert merged["risk_assessment"] is CoverageState.COMPLETE


def test_merge_mapping_accepts_metric_results() -> None:
    result = MetricResult(metric_id=MetricID.AB_1, value=0.8, method="auto")
    merged = merge_mapping({}, {MetricID.AB_1: result})
    assert merged[MetricID.AB_1].value == 0.8


def test_merge_mapping_handles_empty_inputs() -> None:
    assert merge_mapping(None, None) == {}


# --------------------------------------------------------------------------- accounting reducers
def test_token_usage_sums_rather_than_replaces() -> None:
    """Usage accumulates: a node visited twice spent both lots of tokens."""
    merged = merge_token_usage(
        {"planner": TokenUsage(input_tokens=100, output_tokens=50, total_tokens=150)},
        {"planner": TokenUsage(input_tokens=10, output_tokens=5, total_tokens=15)},
    )
    assert merged["planner"].total_tokens == 165


def test_token_usage_merge_adds_new_nodes() -> None:
    merged = merge_token_usage(
        {"planner": TokenUsage(total_tokens=10)}, {"verifier": TokenUsage(total_tokens=5)}
    )
    assert set(merged) == {"planner", "verifier"}


def test_latency_sums_per_node() -> None:
    assert merge_latency({"executor": 1200}, {"executor": 800})["executor"] == 2000


def test_latency_merge_handles_empty_inputs() -> None:
    assert merge_latency(None, {"a": 1}) == {"a": 1}
    assert merge_latency({"a": 1}, None) == {"a": 1}


# --------------------------------------------------------------------------- fingerprints
def test_call_fingerprints_union() -> None:
    """The circular-reasoning guard needs a set union, not an append."""
    from ara.models import union_set

    merged = union_set(frozenset({"abc"}), frozenset({"abc", "def"}))
    assert merged == frozenset({"abc", "def"})


def test_union_set_handles_empty_inputs() -> None:
    from ara.models import union_set

    assert union_set(None, None) == frozenset()


def _hit(record_id: str, step: str | None = None) -> MemoryHit:
    return MemoryHit(
        record_id=record_id,
        rerank_score=0.5,
        tier=1,
        age_days=1.0,
        content_preview="x",
        satisfied_step=step,
    )


def test_a_memory_hit_that_replaced_a_call_supersedes_the_planning_recall() -> None:
    planned = (_hit("mem_aaaa"),)
    merged = append_memory_hits(planned, (_hit("mem_aaaa", "s1"), _hit("mem_bbbb")))
    assert [(h.record_id, h.satisfied_step) for h in merged] == [
        ("mem_aaaa", "s1"),
        ("mem_bbbb", None),
    ]
    # replay is idempotent, and a later plain recall never erases the substitution
    assert append_memory_hits(merged, (_hit("mem_aaaa"),)) == merged
    assert reducer_for("memory_hits") is append_memory_hits
