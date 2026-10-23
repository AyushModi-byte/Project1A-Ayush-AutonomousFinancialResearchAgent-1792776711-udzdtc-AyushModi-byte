"""Shared helpers and fixtures for test_error_policy and its parts (split in P57)."""

from __future__ import annotations

import inspect
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import yaml

import ara.errors as errors
from ara.config import project_root
from ara.error_policy import (
    Disclosure,
    ErrorKind,
    RecoveryAction,
    default_error_policy,
)
from ara.errors import AraError
from ara.models.enums import ErrorClass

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


__all__ = [
    "ALL_ERRORS",
    "BLUEPRINT",
    "EXPECTED_KIND",
    "FOREIGN",
    "POLICY",
    "ROW_CASES",
    "SOURCE",
    "STATUS_KIND",
    "blueprint_rows",
    "build",
    "http_error",
    "raw",
    "write",
]
