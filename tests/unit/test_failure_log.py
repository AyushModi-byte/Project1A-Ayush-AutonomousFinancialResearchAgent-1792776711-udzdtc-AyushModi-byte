"""The failure log counts attempts, faults and recoveries from trace spans (P49; ADR-136)."""

from __future__ import annotations

from typing import Any

import pytest

from evaluation.failure_log import aggregate, build_run_log, wilson_interval


def span(kind: str, name: str, **attrs: Any) -> dict[str, Any]:
    return {"kind": kind, "name": name, "attrs": attrs, "ts_start": "t"}


SPANS = [
    span("attempt", "tool.financial_data_api#1", outcome="server_error"),
    span("injected_fault", "financial_data_api", fault_kind="server_error"),
    span("attempt", "tool.financial_data_api#2", outcome="success"),
    span("tool_call", "financial_data_api", attempts=2, status="ok"),
    span("attempt", "tool.sec_filing_search#1", outcome="timeout"),
    span("tool_call", "sec_filing_search", attempts=1, status="error"),
    span("fallback", "sec_filing_search", outcome="skipped"),
]


def test_a_retried_call_counts_every_attempt_and_one_recovery() -> None:
    row = build_run_log(SPANS, seed=1)["tools"]["financial_data_api"]
    assert (row["attempts"], row["failed_attempts"], row["injected_faults"]) == (2, 1, 1)
    assert row["real_failures"] == 0
    assert row["measured_failure_rate"] == 0.5
    assert row["logical_calls"]["recovered_by_retry"] == 1
    assert row["fault_kinds"] == {"server_error": 1}


def test_a_failure_with_no_injected_span_is_a_real_failure_and_a_lost_call() -> None:
    log = build_run_log(SPANS, seed=1)
    row = log["tools"]["sec_filing_search"]
    assert (row["injected_faults"], row["real_failures"]) == (0, 1)
    assert row["logical_calls"]["lost"] == 1
    assert [e["primary"] for e in log["fallback_events"]] == ["sec_filing_search"]


def test_the_aggregate_pools_counts_across_seeds() -> None:
    runs = [build_run_log(SPANS, seed=1), build_run_log(SPANS, seed=2)]
    pooled = aggregate(runs, ["financial_data_api"])
    row = pooled["targets"]["financial_data_api"]
    assert (row["attempts"], row["failed_attempts"], row["recovered_by_retry"]) == (4, 2, 2)
    assert pooled["seeds"] == [1, 2]


def test_the_interval_is_none_without_trials_and_brackets_the_rate() -> None:
    assert wilson_interval(0, 0) is None
    low, high = wilson_interval(5, 10) or (0, 0)
    assert low < 0.5 < high
    assert wilson_interval(0, 10) == pytest.approx((0.0, 0.2775), abs=1e-3)
