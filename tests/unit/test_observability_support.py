"""Tests for ara.clock, ara.ids and ara.usage.

Small modules, but they underpin determinism everywhere else: the retry tests depend on an
injectable clock, the circular-reasoning guard depends on a stable fingerprint, and the budget
governor depends on token accounting that counts reasoning tokens.
"""

import uuid
from datetime import UTC, datetime

import pytest

from ara.clock import Clock, SystemClock
from ara.ids import IdFactory, args_fingerprint, content_hash
from ara.usage import TokenUsage, UsageLedger


# --------------------------------------------------------------------------- clock
def test_system_clock_satisfies_the_protocol() -> None:
    assert isinstance(SystemClock(), Clock)


def test_system_clock_returns_aware_utc() -> None:
    now = SystemClock().now()
    assert now.tzinfo is UTC or now.utcoffset() == datetime.now(UTC).utcoffset()


def test_monotonic_never_goes_backwards() -> None:
    """Durations must come from here, not from wall time, so latency cannot be negative."""
    clock = SystemClock()
    first = clock.monotonic()
    assert clock.monotonic() >= first


# --------------------------------------------------------------------------- content hashing
def test_content_hash_is_stable_across_calls() -> None:
    assert content_hash("Revenue grew 12%.") == content_hash("Revenue grew 12%.")


def test_content_hash_normalises_whitespace() -> None:
    """Two parsers wrapping the same passage differently must deduplicate (PRD §24)."""
    assert content_hash("Revenue grew\n  12%.") == content_hash("Revenue grew 12%.")


def test_content_hash_distinguishes_different_text() -> None:
    assert content_hash("Revenue grew 12%.") != content_hash("Revenue grew 13%.")


def test_content_hash_length_is_bounded_for_storage() -> None:
    assert len(content_hash("x")) == 32


# --------------------------------------------------------------------------- fingerprints
def test_fingerprint_ignores_argument_order() -> None:
    """Otherwise the guard misses a repeat whose keys happened to be ordered differently."""
    first = args_fingerprint("sec_filing_search", {"ticker": "MSFT", "year": 2024})
    second = args_fingerprint("sec_filing_search", {"year": 2024, "ticker": "MSFT"})
    assert first == second


def test_fingerprint_distinguishes_tools() -> None:
    args = {"ticker": "MSFT"}
    assert args_fingerprint("sec_filing_search", args) != args_fingerprint("company_profile", args)


def test_fingerprint_distinguishes_arguments() -> None:
    assert args_fingerprint("t", {"year": 2024}) != args_fingerprint("t", {"year": 2023})


def test_fingerprint_handles_nested_arguments() -> None:
    nested = {"filters": {"tiers": [1, 2], "metric": "Revenue"}}
    assert args_fingerprint("t", nested) == args_fingerprint("t", nested)


def test_fingerprint_rejects_unserialisable_arguments() -> None:
    """A silent repr fallback would differ between runs, breaking the cache and the guard."""
    with pytest.raises(TypeError, match="not JSON-serialisable"):
        args_fingerprint("t", {"callback": object()})


# --------------------------------------------------------------------------- id factory
def test_ids_carry_a_readable_prefix() -> None:
    ids = IdFactory()
    assert ids.trace_id().startswith("tr_")
    assert ids.span_id().startswith("sp_")
    assert ids.session_id().startswith("ses_")
    assert ids.call_id().startswith("call_")
    assert ids.error_id().startswith("err_")


def test_ids_are_unique() -> None:
    ids = IdFactory()
    assert len({ids.span_id() for _ in range(200)}) == 200


def test_id_factory_is_deterministic_with_an_injected_uuid_source() -> None:
    counter = iter(range(1, 100))

    def sequential() -> uuid.UUID:
        return uuid.UUID(int=next(counter) << 96)

    first = IdFactory(uuid_factory=sequential)
    counter2 = iter(range(1, 100))
    second = IdFactory(uuid_factory=lambda: uuid.UUID(int=next(counter2) << 96))
    assert first.trace_id() == second.trace_id()


def test_evidence_ids_are_sequential_for_citation_markers() -> None:
    """A reader follows ``[E12]``; a random hex string in a bibliography is unusable (PRD §45)."""
    ids = IdFactory()
    assert [ids.next_evidence_id() for _ in range(3)] == ["E1", "E2", "E3"]
    assert ids.evidence_count == 3


def test_calc_ids_are_sequential_and_independent_of_evidence() -> None:
    ids = IdFactory()
    ids.next_evidence_id()
    assert ids.next_calc_id() == "C1"
    assert ids.calc_count == 1


def test_citation_counters_are_per_run() -> None:
    """Markers are scoped to the report they appear in, so two runs both start at E1."""
    assert IdFactory().next_evidence_id() == IdFactory().next_evidence_id() == "E1"


# --------------------------------------------------------------------------- token usage
def test_billed_tokens_prefers_the_provider_total() -> None:
    usage = TokenUsage(input_tokens=10, output_tokens=5, reasoning_tokens=3, total_tokens=18)
    assert usage.billed_tokens == 18


def test_billed_tokens_includes_reasoning_when_no_total_is_given() -> None:
    """Groq's gpt-oss reasoning tokens count against the 8000 TPM free-tier ceiling."""
    assert TokenUsage(input_tokens=10, output_tokens=5, reasoning_tokens=3).billed_tokens == 18


def test_usage_addition_is_elementwise() -> None:
    total = TokenUsage(input_tokens=1, total_tokens=1) + TokenUsage(
        input_tokens=10, reasoning_tokens=5, total_tokens=15
    )
    assert (total.input_tokens, total.reasoning_tokens, total.total_tokens) == (11, 5, 16)


def test_usage_is_frozen() -> None:
    with pytest.raises(ValueError, match="frozen"):
        TokenUsage().input_tokens = 1


def test_usage_rejects_negative_counts() -> None:
    with pytest.raises(ValueError, match="greater than or equal to 0"):
        TokenUsage(input_tokens=-1)


# --------------------------------------------------------------------------- usage ledger
def test_ledger_accumulates_tokens_per_node() -> None:
    ledger = UsageLedger()
    ledger.record_tokens("planner", TokenUsage(total_tokens=100))
    ledger.record_tokens("planner", TokenUsage(total_tokens=50))
    assert ledger.node_usage["planner"].total_tokens == 150


def test_ledger_tracks_usage_per_model_for_the_cost_analysis() -> None:
    ledger = UsageLedger()
    ledger.record_tokens("planner", TokenUsage(total_tokens=100), model="gemini-3.5-flash-lite")
    ledger.record_tokens("verifier", TokenUsage(total_tokens=20), model="openai/gpt-oss-20b")
    assert set(ledger.model_usage) == {"gemini-3.5-flash-lite", "openai/gpt-oss-20b"}
    assert ledger.total_tokens == 120


def test_ledger_sums_latency_and_reports_a_mean() -> None:
    ledger = UsageLedger()
    ledger.record_latency("executor", 1000)
    ledger.record_latency("executor", 500)
    assert ledger.node_latency_ms["executor"] == 1500
    assert ledger.mean_latency_ms("executor") == 750.0
    assert ledger.total_latency_ms == 1500


def test_ledger_mean_latency_for_an_unseen_node_is_zero() -> None:
    assert UsageLedger().mean_latency_ms("nope") == 0.0


def test_ledger_rejects_negative_latency() -> None:
    """A negative duration means wall time was used across an NTP correction."""
    with pytest.raises(ValueError, match=r"measure durations with Clock.monotonic"):
        UsageLedger().record_latency("x", -1)


def test_ledger_can_resume_from_a_snapshot() -> None:
    ledger = UsageLedger({"planner": TokenUsage(total_tokens=10)})
    ledger.record_tokens("planner", TokenUsage(total_tokens=5))
    assert ledger.node_usage["planner"].total_tokens == 15


def test_ledger_snapshots_are_copies() -> None:
    """A caller must not be able to mutate the ledger through a returned mapping."""
    ledger = UsageLedger()
    ledger.record_tokens("a", TokenUsage(total_tokens=1))
    snapshot = ledger.node_usage
    snapshot["a"] = TokenUsage(total_tokens=999)
    assert ledger.node_usage["a"].total_tokens == 1
