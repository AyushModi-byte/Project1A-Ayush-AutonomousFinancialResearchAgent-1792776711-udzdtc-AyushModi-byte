"""Further tests, split from the module of the same name in P57."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import ara.errors as errors
from ara.error_policy import (
    Classification,
    ErrorKind,
    RecoveryAction,
    load_error_policy,
)
from ara.errors import ConfigError
from ara.models.enums import AttemptOutcome, ErrorClass
from tests.unit.test_error_policy_support import (
    POLICY,
    ROW_CASES,
    blueprint_rows,
    write,
)


def test_the_blueprint_matrix_has_twelve_rows_and_each_is_a_kind() -> None:
    rows = blueprint_rows()
    assert len(rows) == 12
    implemented = {r.row for r in POLICY.config.kinds.values() if r.row}
    assert implemented == set(rows)


@pytest.mark.parametrize("case", ROW_CASES, ids=[c["row"] for c in ROW_CASES])
def test_each_blueprint_row_is_detected_and_classified_as_the_matrix_says(
    case: dict[str, Any],
) -> None:
    detect: Callable[[], Classification] = case["detect"]
    verdict = detect()
    assert verdict.kind is case["kind"]
    assert verdict.error_class is case["klass"]
    assert verdict.retries == case["retries"]
    assert verdict.refetches == case["refetches"]
    assert verdict.action is case["action"]
    assert verdict.penalty == case["penalty"]
    assert verdict.penalty_max == case.get("penalty_max")
    assert verdict.disclose is case["disclose"]
    assert verdict.breaker is case["breaker"]
    assert verdict.unavailable is case["unavailable"]
    assert POLICY.rule(case["kind"]).row == case["row"]


def test_the_row_cases_cover_every_blueprint_row_exactly_once() -> None:
    assert sorted(c["row"] for c in ROW_CASES) == sorted(blueprint_rows())


def test_a_rate_limit_whose_quota_is_spent_skips_the_tool_instead_of_waiting() -> None:
    """Blueprint §9: 'wait then retry; quota exhausted -> skip'."""
    spent = POLICY.classify(errors.QuotaExhaustedError("daily allowance spent", tool="t"))
    assert spent.kind is ErrorKind.QUOTA_EXHAUSTED
    assert spent.action is RecoveryAction.SKIP_TOOL
    assert not spent.retryable


def test_an_outage_counts_toward_the_breaker_and_a_rate_limit_does_not() -> None:
    assert POLICY.classify_kind(ErrorKind.OUTAGE).breaker
    assert POLICY.classify_kind(ErrorKind.TIMEOUT).breaker
    assert not POLICY.classify_kind(ErrorKind.RATE_LIMITED).breaker


def test_every_attempt_outcome_the_old_executor_table_produced_is_preserved() -> None:
    cases = {
        errors.ToolTimeoutError("s", tool="t"): AttemptOutcome.TIMEOUT,
        errors.ToolRateLimitError("s", tool="t"): AttemptOutcome.RATE_LIMITED,
        errors.ToolAuthError("s", tool="t"): AttemptOutcome.AUTH_ERROR,
        errors.ToolUnavailableError("s", tool="t"): AttemptOutcome.SERVER_ERROR,
        errors.CircuitOpenError("s", tool="t"): AttemptOutcome.CIRCUIT_OPEN,
        errors.QuotaExhaustedError("s", tool="t"): AttemptOutcome.BUDGET_EXHAUSTED,
        errors.BudgetExhaustedError("s"): AttemptOutcome.BUDGET_EXHAUSTED,
        errors.SchemaValidationError("s"): AttemptOutcome.MALFORMED,
        errors.StaleDataError("s"): AttemptOutcome.DATA_QUALITY,
        errors.DataQualityError("s"): AttemptOutcome.DATA_QUALITY,
        errors.EntityNotFoundError("s", tool="t"): AttemptOutcome.DATA_QUALITY,
        errors.FilingNotFoundError("s", tool="t"): AttemptOutcome.DATA_QUALITY,
        TimeoutError(): AttemptOutcome.TIMEOUT,
    }
    for exc, outcome in cases.items():
        assert POLICY.classify(exc).outcome is outcome, type(exc).__name__


def test_the_shipped_policy_loads_and_covers_every_kind_and_class() -> None:
    assert set(POLICY.config.kinds) == set(ErrorKind)
    assert set(POLICY.config.class_defaults) == set(ErrorClass)


@pytest.mark.parametrize(
    ("label", "mutate", "message"),
    [
        ("missing kind", lambda d: d["kinds"].pop("auth"), "auth"),
        (
            "unknown exception name",
            lambda d: d["exceptions"].append({"type": "NoSuchError", "kind": "unknown"}),
            "do not exist",
        ),
        (
            "unreachable rule",
            lambda d: d["exceptions"].append({"type": "ToolTimeoutError", "kind": "timeout"}),
            "can never match",
        ),
        (
            "class default of another class",
            lambda d: d["class_defaults"].update(transient="auth"),
            "another class",
        ),
        (
            "overlapping statuses",
            lambda d: d["statuses"].append({"codes": [429], "kind": "outage"}),
            "more than one rule",
        ),
        ("retrying a permanent kind", lambda d: d["kinds"]["auth"].update(retries=2), "transient"),
        (
            "penalty range inverted",
            lambda d: d["kinds"]["stale"].update(penalty_max=0.01),
            "penalty_max",
        ),
        (
            "unavailable without its action",
            lambda d: d["kinds"]["auth"].update(action="fallback"),
            "unavailable",
        ),
        (
            "duplicate blueprint row",
            lambda d: d["kinds"]["circular"].update(row="Timeout"),
            "same Blueprint row",
        ),
        ("unknown field", lambda d: d.update(surprise=1), "surprise"),
        (
            "status out of range",
            lambda d: d["statuses"].append({"codes": [99], "kind": "outage"}),
            "100-599",
        ),
    ],
)
def test_a_bad_policy_is_refused_at_load(
    tmp_path: Path, label: str, mutate: Callable[[dict[str, Any]], None], message: str
) -> None:
    folder = write(tmp_path, mutate)
    with pytest.raises(ConfigError, match=message):
        load_error_policy(folder)


def test_a_missing_policy_file_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="cannot read"):
        load_error_policy(tmp_path)


def test_every_number_is_a_probability_or_a_small_count() -> None:
    for kind, rule in POLICY.config.kinds.items():
        assert 0.0 <= rule.penalty <= 1.0, kind
        assert rule.retries <= 5, kind


def test_the_retry_bound_is_the_prds_five() -> None:
    """PRD §48: max 5 retries. The delay schedule is P33's; the bound is read from here."""
    assert POLICY.rule(ErrorKind.TIMEOUT).retries == 5
    assert max(r.retries for r in POLICY.config.kinds.values()) == 5


def test_the_error_class_sections_match_the_prd_taxonomy() -> None:
    assert re.fullmatch(r"[a-z_]+", ErrorKind.TIMEOUT.value)
    assert {r.error_class for r in POLICY.config.kinds.values()} == set(ErrorClass)
