"""The error policy: every exception, status and Blueprint section 9 row is classified (P32)."""

from __future__ import annotations

import pydantic
import pytest

import ara.errors as errors
from ara.error_policy import (
    Disclosure,
    ErrorKind,
    ErrorPolicy,
    RecoveryAction,
)
from ara.errors import AraError
from ara.models.enums import ErrorClass
from tests.unit.test_error_policy_support import (
    ALL_ERRORS,
    EXPECTED_KIND,
    FOREIGN,
    POLICY,
    STATUS_KIND,
    build,
)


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
