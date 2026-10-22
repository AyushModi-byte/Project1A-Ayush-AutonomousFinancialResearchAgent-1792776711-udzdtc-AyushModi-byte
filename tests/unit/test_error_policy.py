"""The error policy: every exception, status and Blueprint section 9 row is classified (P32)."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pydantic
import pytest
import yaml

import ara.errors as errors
from ara.config import project_root
from ara.error_policy import (
    Classification,
    Disclosure,
    ErrorKind,
    ErrorPolicy,
    RecoveryAction,
    default_error_policy,
    load_error_policy,
)
from ara.errors import AraError, ConfigError
from ara.models.enums import AttemptOutcome, ErrorClass

POLICY = default_error_policy()
SOURCE = project_root() / "config" / "error_policy.yaml"
BLUEPRINT = project_root() / "ARCHITECTURE_BLUEPRINT.md"


def build(cls: type[AraError]) -> AraError:
    """Instantiate any exception in the hierarchy with the arguments its constructor needs."""
    params = inspect.signature(cls.__init__).parameters
    kwargs: dict[str, Any] = {}
    if "provider" in params:
        kwargs["provider"] = "p"
    if "tool" in params and params["tool"].default is inspect.Parameter.empty:
        kwargs["tool"] = "t"
    return cls("m", **kwargs)


ALL_ERRORS = sorted(
    (
        getattr(errors, n)
        for n in errors.__all__
        if inspect.isclass(getattr(errors, n)) and issubclass(getattr(errors, n), AraError)
    ),
    key=lambda c: c.__name__,
)

#: Where every exception the project defines belongs. Adding an exception without adding it here
#: fails ``test_every_exception_type_has_an_expected_kind``, so none is ever left to a default.
EXPECTED_KIND: dict[str, ErrorKind] = {
    # Admission errors come from the run scheduler (P50): "at capacity, ask again later" is the
    # nearest of the existing kinds to a 429, transient and no tool's circuit.
    "AdmissionError": ErrorKind.RATE_LIMITED,
    "AraError": ErrorKind.UNKNOWN,
    "BudgetExhaustedError": ErrorKind.BUDGET_EXHAUSTED,
    "CacheError": ErrorKind.STORAGE_FAILURE,
    "CalcError": ErrorKind.MISSING,
    "CircuitOpenError": ErrorKind.CIRCUIT_OPEN,
    "CircularReasoningError": ErrorKind.CIRCULAR,
    "ConfigError": ErrorKind.CONFIGURATION,
    "ContextBudgetError": ErrorKind.BAD_REQUEST,
    "ContextError": ErrorKind.BAD_REQUEST,
    "DataQualityError": ErrorKind.MISSING,
    "EmbedderMismatchError": ErrorKind.CONFIGURATION,
    "EntityNotFoundError": ErrorKind.MISSING,
    "EvaluationError": ErrorKind.MISSING,
    "FilingNotFoundError": ErrorKind.MISSING,
    "GraphStateError": ErrorKind.BAD_REQUEST,
    "InvalidRequestError": ErrorKind.BAD_REQUEST,
    "LLMAuthError": ErrorKind.AUTH,
    "LLMError": ErrorKind.UNKNOWN,
    "LLMRateLimitError": ErrorKind.RATE_LIMITED,
    "LLMResponseError": ErrorKind.MALFORMED,
    "LLMTimeoutError": ErrorKind.TIMEOUT,
    "LLMUnavailableError": ErrorKind.OUTAGE,
    "MemoryStoreError": ErrorKind.STORAGE_FAILURE,
    "PlanningError": ErrorKind.PLANNING_FAILURE,
    "PrematureTerminationError": ErrorKind.PREMATURE_TERMINATION,
    "QueueFullError": ErrorKind.RATE_LIMITED,
    "QueueTimeoutError": ErrorKind.RATE_LIMITED,
    "QuotaExhaustedError": ErrorKind.QUOTA_EXHAUSTED,
    "SchemaValidationError": ErrorKind.MALFORMED,
    "StaleDataError": ErrorKind.STALE,
    "SynthesisError": ErrorKind.CONTRADICTORY,
    "ToolAuthError": ErrorKind.AUTH,
    "ToolError": ErrorKind.UNKNOWN,
    "ToolExecutionError": ErrorKind.OUTAGE,
    "ToolNotFoundError": ErrorKind.BAD_REQUEST,
    "ToolRateLimitError": ErrorKind.RATE_LIMITED,
    "ToolTimeoutError": ErrorKind.TIMEOUT,
    "ToolUnavailableError": ErrorKind.OUTAGE,
    "UngroundedClaimError": ErrorKind.HALLUCINATION,
    "VerificationError": ErrorKind.VERIFICATION_FAILED,
}


# ---------------------------------------------------------------------------- the whole hierarchy
def test_every_exception_type_has_an_expected_kind() -> None:
    assert {c.__name__ for c in ALL_ERRORS} == set(EXPECTED_KIND)


@pytest.mark.parametrize("cls", ALL_ERRORS, ids=lambda c: c.__name__)
def test_each_exception_is_classified_as_its_expected_kind(cls: type[AraError]) -> None:
    assert POLICY.classify(build(cls)).kind is EXPECTED_KIND[cls.__name__]


@pytest.mark.parametrize("cls", ALL_ERRORS, ids=lambda c: c.__name__)
def test_the_policys_class_agrees_with_the_class_the_exception_declares(
    cls: type[AraError],
) -> None:
    """Two sources of truth for 'is this retryable' must never disagree."""
    exc = build(cls)
    assert POLICY.classify(exc).error_class is exc.error_class


@pytest.mark.parametrize("cls", ALL_ERRORS, ids=lambda c: c.__name__)
def test_only_a_transient_exception_is_retryable(cls: type[AraError]) -> None:
    verdict = POLICY.classify(build(cls))
    assert verdict.retryable == (
        verdict.error_class is ErrorClass.TRANSIENT and verdict.retries > 0
    )
    if verdict.error_class is not ErrorClass.TRANSIENT:
        assert verdict.retries == 0


def test_the_exception_table_has_no_unreachable_rule_and_names_real_types() -> None:
    assert len(POLICY.config.exceptions) >= len(ALL_ERRORS) // 2  # loaded without ConfigError


# ---------------------------------------------------------------------------- statuses
STATUS_KIND: dict[int, ErrorKind] = {
    408: ErrorKind.TIMEOUT,
    504: ErrorKind.TIMEOUT,
    429: ErrorKind.RATE_LIMITED,
    401: ErrorKind.AUTH,
    403: ErrorKind.AUTH,
    404: ErrorKind.MISSING,
    410: ErrorKind.MISSING,
    400: ErrorKind.BAD_REQUEST,
    422: ErrorKind.BAD_REQUEST,
    500: ErrorKind.OUTAGE,
    502: ErrorKind.OUTAGE,
    503: ErrorKind.OUTAGE,
    599: ErrorKind.OUTAGE,
}


@pytest.mark.parametrize("status", range(100, 600))
def test_every_http_status_has_a_classification_and_the_documented_ones_the_right_one(
    status: int,
) -> None:
    verdict = POLICY.classify_status(status)
    assert verdict.status_code == status
    assert verdict.kind is STATUS_KIND.get(status, verdict.kind)
    if status < 400:
        assert verdict.kind is ErrorKind.UNKNOWN
        assert verdict.retries == 0


def test_a_status_outside_the_table_is_never_retried() -> None:
    for status in (200, 301, 418, 451):
        assert not POLICY.classify_status(status).retryable


def test_a_provider_wait_hint_is_carried_not_invented() -> None:
    assert POLICY.classify_status(429, retry_after_s=7.0).retry_after_s == 7.0
    assert POLICY.classify_status(429).retry_after_s is None


# ---------------------------------------------------------------------------- foreign exceptions
def http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://example.test/x")
    return httpx.HTTPStatusError(
        "boom", request=request, response=httpx.Response(status, request=request)
    )


FOREIGN: list[tuple[str, BaseException, ErrorKind]] = [
    ("httpx read timeout", httpx.ReadTimeout("slow"), ErrorKind.TIMEOUT),
    ("httpx connect timeout", httpx.ConnectTimeout("slow"), ErrorKind.TIMEOUT),
    ("httpx connect error", httpx.ConnectError("down"), ErrorKind.OUTAGE),
    ("httpx network error", httpx.ReadError("reset"), ErrorKind.OUTAGE),
    ("builtin timeout", TimeoutError(), ErrorKind.TIMEOUT),
    ("builtin connection error", ConnectionResetError(), ErrorKind.OUTAGE),
    ("http 429", http_error(429), ErrorKind.RATE_LIMITED),
    ("http 503", http_error(503), ErrorKind.OUTAGE),
    ("http 401", http_error(401), ErrorKind.AUTH),
    ("http 403", http_error(403), ErrorKind.AUTH),
    ("http 404", http_error(404), ErrorKind.MISSING),
    ("http 400", http_error(400), ErrorKind.BAD_REQUEST),
    ("http 504", http_error(504), ErrorKind.TIMEOUT),
    ("json decode", json.JSONDecodeError("bad", "x", 0), ErrorKind.MALFORMED),
]


@pytest.mark.parametrize(("name", "exc", "kind"), FOREIGN, ids=[f[0] for f in FOREIGN])
def test_foreign_exceptions_are_classified(name: str, exc: BaseException, kind: ErrorKind) -> None:
    assert POLICY.classify(exc).kind is kind


def test_a_failed_pydantic_validation_is_malformed() -> None:
    class Model(pydantic.BaseModel):
        n: int

    with pytest.raises(pydantic.ValidationError) as caught:
        Model(n="x")  # type: ignore[arg-type]
    assert POLICY.classify(caught.value).kind is ErrorKind.MALFORMED
    assert POLICY.classify_validation(caught.value).kind is ErrorKind.MALFORMED


@pytest.mark.parametrize("exc", [RuntimeError("x"), KeyError("k"), ValueError("v"), OSError("o")])
def test_an_unknown_exception_defaults_to_the_safe_classification(exc: BaseException) -> None:
    verdict = POLICY.classify(exc)
    assert verdict.kind is ErrorKind.UNKNOWN
    assert verdict.error_class is ErrorClass.PERMANENT
    assert not verdict.retryable
    assert verdict.retries == 0
    assert verdict.refetches == 0
    assert verdict.disclose is Disclosure.ALWAYS
    assert verdict.action is RecoveryAction.FALLBACK
    assert verdict.breaker


# ---------------------------------------------------------------------------- status refinement
def test_a_status_on_a_generic_exception_refines_it() -> None:
    assert POLICY.classify(errors.ToolExecutionError("x", tool="t", status_code=429)).kind is (
        ErrorKind.RATE_LIMITED
    )
    assert POLICY.classify(errors.ToolError("x", tool="t", status_code=401)).kind is ErrorKind.AUTH
    assert POLICY.classify(errors.LLMError("x", provider="p", status_code=503)).kind is (
        ErrorKind.OUTAGE
    )
    assert POLICY.classify(errors.ToolExecutionError("x", tool="t")).kind is ErrorKind.OUTAGE


def test_a_status_never_overrides_a_specific_exception_type() -> None:
    timeout = errors.ToolTimeoutError("slow", tool="t", status_code=500)
    assert POLICY.classify(timeout).kind is ErrorKind.TIMEOUT


def test_a_status_the_table_does_not_know_leaves_the_generic_kind() -> None:
    assert POLICY.classify(errors.ToolExecutionError("x", tool="t", status_code=418)).kind is (
        ErrorKind.OUTAGE
    )


def test_the_exceptions_own_wait_hint_reaches_the_classification() -> None:
    exc = errors.ToolRateLimitError("429", tool="t", status_code=429, retry_after_s=12.5)
    verdict = POLICY.classify(exc)
    assert verdict.retry_after_s == 12.5
    assert verdict.status_code == 429


# ---------------------------------------------------------------------------- unlisted types
@pytest.mark.parametrize(
    ("error_class", "kind"),
    [
        (ErrorClass.TRANSIENT, ErrorKind.OUTAGE),
        (ErrorClass.QUOTA, ErrorKind.QUOTA_EXHAUSTED),
        (ErrorClass.PERMANENT, ErrorKind.UNKNOWN),
        (ErrorClass.QUALITY, ErrorKind.MISSING),
        (ErrorClass.REASONING, ErrorKind.PLANNING_FAILURE),
    ],
)
def test_a_new_exception_type_is_handled_by_its_declared_class_before_anyone_lists_it(
    error_class: ErrorClass, kind: ErrorKind
) -> None:
    # AraError itself is a table row, so drop the rows: the type is then one nobody has listed
    class NewError(AraError):
        pass

    NewError.error_class = error_class
    policy = ErrorPolicy(POLICY.config.model_copy(update={"exceptions": ()}))
    verdict = policy.classify(NewError("x"))
    assert verdict.kind is kind
    assert verdict.error_class is error_class
    assert verdict.source == "class_default"


def test_classify_name_uses_a_label_a_type_name_or_the_given_class() -> None:
    assert POLICY.classify_name("IterationCap").kind is ErrorKind.MISSING
    assert POLICY.classify_name("BudgetExhaustedError").kind is ErrorKind.BUDGET_EXHAUSTED
    assert POLICY.classify_name("Nonsense").kind is ErrorKind.UNKNOWN
    assert POLICY.classify_name("Nonsense", ErrorClass.QUALITY).kind is ErrorKind.MISSING


def test_the_class_the_caller_gives_is_authoritative_over_a_name() -> None:
    # the executor records the generic name "LLMError" for a 503, with the exception's own class
    assert POLICY.classify_name("LLMError", ErrorClass.TRANSIENT).kind is ErrorKind.OUTAGE
    assert POLICY.classify_name("LLMError").kind is ErrorKind.UNKNOWN
    assert POLICY.classify_name("StepAbandoned", ErrorClass.REASONING).error_class is (
        ErrorClass.REASONING
    )


# ---------------------------------------------------------------------------- the Blueprint matrix
def blueprint_rows() -> list[str]:
    text = BLUEPRINT.read_text(encoding="utf-8")
    section = text.split("## 9. Error-Handling Architecture")[1].split("**Circuit breaker**")[0]
    rows = [
        line.split("|")[1].strip()
        for line in section.splitlines()
        if line.startswith("|") and not line.startswith("|---") and "Detection" not in line
    ]
    return [r for r in rows if r and r != "Error"]


def test_the_blueprint_matrix_has_twelve_rows_and_each_is_a_kind() -> None:
    rows = blueprint_rows()
    assert len(rows) == 12
    implemented = {r.row for r in POLICY.config.kinds.values() if r.row}
    assert implemented == set(rows)


#: Each Blueprint §9 row: how it is detected, and what the matrix says to do. The expected values
#: are read off the Blueprint table by hand; ``test_the_blueprint_matrix...`` proves the rows match.
ROW_CASES: list[dict[str, Any]] = [
    {
        "row": "Timeout",
        "detect": lambda: POLICY.classify(httpx.ReadTimeout("slow")),
        "kind": ErrorKind.TIMEOUT,
        "klass": ErrorClass.TRANSIENT,
        "retries": 5,
        "refetches": 0,
        "action": RecoveryAction.RETRY,
        "penalty": 0.05,
        "disclose": Disclosure.IF_FALLBACK,
        "breaker": True,
        "unavailable": False,
    },
    {
        "row": "Rate limit 429",
        "detect": lambda: POLICY.classify(http_error(429)),
        "kind": ErrorKind.RATE_LIMITED,
        "klass": ErrorClass.TRANSIENT,
        "retries": 5,
        "refetches": 0,
        "action": RecoveryAction.WAIT_RETRY,
        "penalty": 0.05,
        "disclose": Disclosure.IF_FALLBACK,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "API outage 5xx",
        "detect": lambda: POLICY.classify(http_error(503)),
        "kind": ErrorKind.OUTAGE,
        "klass": ErrorClass.TRANSIENT,
        "retries": 5,
        "refetches": 0,
        "action": RecoveryAction.RETRY,
        "penalty": 0.10,
        "disclose": Disclosure.ALWAYS,
        "breaker": True,
        "unavailable": False,
    },
    {
        "row": "Auth 401/403",
        "detect": lambda: POLICY.classify(http_error(403)),
        "kind": ErrorKind.AUTH,
        "klass": ErrorClass.PERMANENT,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.MARK_UNAVAILABLE,
        "penalty": 0.10,
        "disclose": Disclosure.ALWAYS,
        "breaker": False,
        "unavailable": True,
    },
    {
        "row": "Malformed response",
        "detect": lambda: POLICY.classify(errors.SchemaValidationError("bad shape")),
        "kind": ErrorKind.MALFORMED,
        "klass": ErrorClass.PERMANENT,
        "retries": 0,
        "refetches": 1,
        "action": RecoveryAction.REFETCH,
        "penalty": 0.15,
        "disclose": Disclosure.ALWAYS,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Stale data",
        "detect": lambda: POLICY.classify(errors.StaleDataError("old")),
        "kind": ErrorKind.STALE,
        "klass": ErrorClass.QUALITY,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.USE_FLAGGED,
        "penalty": 0.10,
        "penalty_max": 0.30,
        "disclose": Disclosure.ALWAYS,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Missing data",
        "detect": lambda: POLICY.classify(errors.EntityNotFoundError("none", tool="t")),
        "kind": ErrorKind.MISSING,
        "klass": ErrorClass.QUALITY,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.GAP,
        "penalty": 0.0,
        "disclose": Disclosure.DATA_LIMITATIONS,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Contradictory data",
        "detect": lambda: POLICY.classify(errors.SynthesisError("conflict")),
        "kind": ErrorKind.CONTRADICTORY,
        "klass": ErrorClass.QUALITY,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.RESOLVE,
        "penalty": 0.0,
        "disclose": Disclosure.CROSS_SOURCE,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Hallucination",
        "detect": lambda: POLICY.classify(errors.UngroundedClaimError("no source")),
        "kind": ErrorKind.HALLUCINATION,
        "klass": ErrorClass.REASONING,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.REMOVE_CLAIM,
        "penalty": 0.0,
        "disclose": Disclosure.VERIFICATION_NOTES,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Circular reasoning",
        "detect": lambda: POLICY.classify(errors.CircularReasoningError("again")),
        "kind": ErrorKind.CIRCULAR,
        "klass": ErrorClass.REASONING,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.REPLAN,
        "penalty": 0.0,
        "disclose": Disclosure.TRACE_ONLY,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Premature termination",
        "detect": lambda: POLICY.classify(errors.PrematureTerminationError("early")),
        "kind": ErrorKind.PREMATURE_TERMINATION,
        "klass": ErrorClass.REASONING,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.CONTINUE_OR_DISCLOSE,
        "penalty": 0.0,
        "disclose": Disclosure.IF_GAP,
        "breaker": False,
        "unavailable": False,
    },
    {
        "row": "Tool failure total",
        "detect": lambda: POLICY.classify_kind(ErrorKind.TOTAL_FAILURE),
        "kind": ErrorKind.TOTAL_FAILURE,
        "klass": ErrorClass.PERMANENT,
        "retries": 0,
        "refetches": 0,
        "action": RecoveryAction.DEGRADE_STEP,
        "penalty": 0.30,
        "disclose": Disclosure.ALWAYS,
        "breaker": False,
        "unavailable": False,
    },
]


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


# ---------------------------------------------------------------------------- the configuration
def raw() -> dict[str, Any]:
    loaded = yaml.safe_load(SOURCE.read_text("utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def write(tmp_path: Path, mutate: Callable[[dict[str, Any]], None]) -> Path:
    document = raw()
    mutate(document)
    (tmp_path / "error_policy.yaml").write_text(yaml.safe_dump(document), "utf-8")
    return tmp_path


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
