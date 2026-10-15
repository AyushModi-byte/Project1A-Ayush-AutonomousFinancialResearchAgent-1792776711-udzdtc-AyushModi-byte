"""Error classification: one table that says what every failure is and what to do about it (P32).

PRD §46 and Blueprint §9 give the taxonomy and the recovery matrix; before P32 the knowledge was
spread over exception classes, a type table in the tool executor and per-call guesses. This module
is the single place that turns *a failure* - an exception, an HTTP status, a validation failure or
a signal raised by the agent itself - into a :class:`Classification`, using the table in
``config/error_policy.yaml``.

**Kind versus class.** :class:`~ara.models.enums.ErrorClass` is the coarse PRD §46 taxonomy (five
values) and decides whether the retry policy may act. :class:`ErrorKind` is finer, one value per
row of the Blueprint §9 matrix plus the extensions the code needs; it decides the recovery. Every
kind belongs to exactly one class, so the two can never disagree.

**Safe by default.** Anything the table does not recognise is the ``unknown`` kind: permanent, never
retried, counted against the breaker, disclosed and sent down the fallback chain. An exception that
never declared itself retryable is not retried on a guess (CLAUDE.md section 0.2).

**Classification is by type and status, never by message text**, so a provider rewording its error
body cannot silently turn a rate limit into a server error.

This module lives in ``ara`` because the tool executor (``tools``) consults it and may not import
``agent`` (Blueprint §13); the dispatcher that acts on a classification is
:mod:`agent.error_handler`.
"""

from __future__ import annotations

import builtins
import json
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Any, Final, Self

import httpx
import pydantic
import yaml
from pydantic import Field, ValidationError, model_validator

import ara.errors as ara_errors
from ara.config import project_root
from ara.errors import AraError, ConfigError
from ara.models.base import AraModel
from ara.models.enums import AttemptOutcome, ErrorClass

__all__ = [
    "Classification",
    "Disclosure",
    "ErrorKind",
    "ErrorPolicy",
    "ErrorPolicyConfig",
    "KindRule",
    "RecoveryAction",
    "default_error_policy",
    "load_error_policy",
]

ERROR_POLICY_FILE: Final[str] = "error_policy.yaml"


class ErrorKind(StrEnum):
    """What kind of failure this is (one per Blueprint §9 row, plus extensions)."""

    TIMEOUT = "timeout"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXHAUSTED = "quota_exhausted"
    BUDGET_EXHAUSTED = "budget_exhausted"
    OUTAGE = "outage"
    CIRCUIT_OPEN = "circuit_open"
    AUTH = "auth"
    BAD_REQUEST = "bad_request"
    CONFIGURATION = "configuration"
    MALFORMED = "malformed"
    STALE = "stale"
    MISSING = "missing"
    CONTRADICTORY = "contradictory"
    HALLUCINATION = "hallucination"
    CIRCULAR = "circular"
    PREMATURE_TERMINATION = "premature_termination"
    PLANNING_FAILURE = "planning_failure"
    VERIFICATION_FAILED = "verification_failed"
    STORAGE_FAILURE = "storage_failure"
    TOTAL_FAILURE = "total_failure"
    UNKNOWN = "unknown"


class RecoveryAction(StrEnum):
    """What the dispatcher does about a failure."""

    RETRY = "retry"
    WAIT_RETRY = "wait_retry"
    SKIP_TOOL = "skip_tool"
    MARK_UNAVAILABLE = "mark_unavailable"
    REFETCH = "refetch"
    FALLBACK = "fallback"
    USE_FLAGGED = "use_flagged"
    GAP = "gap"
    RESOLVE = "resolve"
    REMOVE_CLAIM = "remove_claim"
    REPLAN = "replan"
    CONTINUE_OR_DISCLOSE = "continue_or_disclose"
    DEGRADE_STEP = "degrade_step"
    MEMORY_ONLY = "memory_only"
    STOP_RUN = "stop_run"
    IGNORE = "ignore"


class Disclosure(StrEnum):
    """When a failure reaches the reader (Blueprint §9 "Disclosure" column)."""

    ALWAYS = "always"
    IF_FALLBACK = "if_fallback"
    IF_GAP = "if_gap"
    TRACE_ONLY = "trace_only"
    DATA_LIMITATIONS = "data_limitations"
    CROSS_SOURCE = "cross_source"
    VERIFICATION_NOTES = "verification_notes"


class KindRule(AraModel):
    """One row of ``config/error_policy.yaml``'s ``kinds`` table."""

    row: str | None = Field(default=None, max_length=60)
    error_class: ErrorClass
    outcome: AttemptOutcome
    retries: int = Field(ge=0, le=10)
    refetches: int = Field(ge=0, le=3)
    action: RecoveryAction
    breaker: bool
    unavailable: bool
    penalty: float = Field(ge=0.0, le=1.0)
    penalty_max: float | None = Field(default=None, ge=0.0, le=1.0)
    disclose: Disclosure

    @model_validator(mode="after")
    def _coherent(self) -> Self:
        if self.penalty_max is not None and self.penalty_max < self.penalty:
            raise ValueError("penalty_max must not be below penalty")
        if self.retries and self.error_class is not ErrorClass.TRANSIENT:
            raise ValueError("only a transient kind may be retried (PRD §47)")
        if self.unavailable and self.action is not RecoveryAction.MARK_UNAVAILABLE:
            raise ValueError("a kind that makes a tool unavailable must say so as its action")
        return self


class StatusRule(AraModel):
    """HTTP status codes (or an inclusive range) that mean a kind."""

    codes: tuple[int, ...] = ()
    range: tuple[int, int] | None = None
    kind: ErrorKind

    @model_validator(mode="after")
    def _one_form(self) -> Self:
        if bool(self.codes) == (self.range is not None):
            raise ValueError("give either codes or range")
        every = self.codes if self.range is None else self.range
        if any(not 100 <= c <= 599 for c in every):
            raise ValueError("status codes must lie in 100-599")
        if self.range is not None and self.range[0] > self.range[1]:
            raise ValueError("range must be low to high")
        return self

    def covers(self, status: int) -> bool:
        """Return True when ``status`` is one of this rule's codes."""
        if self.range is not None:
            return self.range[0] <= status <= self.range[1]
        return status in self.codes


class ExceptionRule(AraModel):
    """An exception type (by name) and the kind it means."""

    type: str = Field(min_length=1, max_length=80)
    kind: ErrorKind
    refine: bool = False
    """Let a status code carried by the exception override this kind."""


class ErrorPolicyConfig(AraModel):
    """``config/error_policy.yaml``."""

    version: int
    kinds: dict[ErrorKind, KindRule]
    statuses: tuple[StatusRule, ...]
    exceptions: tuple[ExceptionRule, ...]
    labels: dict[str, ErrorKind] = Field(default_factory=dict)
    """Names the step executor records for failures that are not exceptions (``IterationCap``)."""
    class_defaults: dict[ErrorClass, ErrorKind]

    @model_validator(mode="after")
    def _complete(self) -> Self:
        missing = sorted(k.value for k in ErrorKind if k not in self.kinds)
        if missing:
            raise ValueError(f"kinds has no entry for: {', '.join(missing)}")
        if set(self.class_defaults) != set(ErrorClass):
            raise ValueError("class_defaults must cover every ErrorClass")
        for rule in self.statuses:
            if rule.kind not in self.kinds:
                raise ValueError(f"status rule names unknown kind {rule.kind}")
        for status in range(100, 600):
            hits = [r for r in self.statuses if r.covers(status)]
            if len(hits) > 1:
                raise ValueError(f"status {status} is claimed by more than one rule")
        for klass, kind in self.class_defaults.items():
            if self.kinds[kind].error_class is not klass:
                raise ValueError(f"class_defaults maps {klass.value} to a kind of another class")
        rows = [r.row for r in self.kinds.values() if r.row]
        if len(rows) != len(set(rows)):
            raise ValueError("two kinds claim the same Blueprint row")
        return self


class Classification(AraModel):
    """What a failure is and what policy says to do about it."""

    kind: ErrorKind
    error_class: ErrorClass
    outcome: AttemptOutcome
    retries: int = Field(ge=0)
    refetches: int = Field(ge=0)
    action: RecoveryAction
    breaker: bool
    unavailable: bool
    penalty: float = Field(ge=0.0, le=1.0)
    penalty_max: float | None = None
    disclose: Disclosure
    source: str = Field(pattern=r"^(exception|status|class_default|default|signal|name)$")
    status_code: int | None = None
    retry_after_s: float | None = None

    @property
    def retryable(self) -> bool:
        """Return True when the identical request may be retried (transient kinds only)."""
        return self.retries > 0 and self.error_class is ErrorClass.TRANSIENT


def _namespace() -> dict[str, type[BaseException]]:
    """Return the exception types the configuration may name."""
    names: dict[str, type[BaseException]] = {
        n: getattr(ara_errors, n)
        for n in ara_errors.__all__
        if isinstance(getattr(ara_errors, n), type)
    }
    names.update(
        {
            "TimeoutError": builtins.TimeoutError,
            "ConnectionError": builtins.ConnectionError,
            "httpx.TimeoutException": httpx.TimeoutException,
            "httpx.TransportError": httpx.TransportError,
            "httpx.HTTPStatusError": httpx.HTTPStatusError,
            "pydantic.ValidationError": pydantic.ValidationError,
            "json.JSONDecodeError": json.JSONDecodeError,
        }
    )
    return names


class ErrorPolicy:
    """Classifies failures with the table in ``config/error_policy.yaml``."""

    def __init__(self, config: ErrorPolicyConfig) -> None:
        self._config = config
        namespace = _namespace()
        unknown = sorted({r.type for r in config.exceptions if r.type not in namespace})
        if unknown:
            raise ConfigError(
                f"{ERROR_POLICY_FILE} names exception types that do not exist: "
                f"{', '.join(unknown)}",
                context={"file": ERROR_POLICY_FILE},
            )
        self._rules = tuple((namespace[r.type], r) for r in config.exceptions)
        for i, (later, rule) in enumerate(self._rules):
            for earlier, first in self._rules[:i]:
                if issubclass(later, earlier):
                    raise ConfigError(
                        f"{ERROR_POLICY_FILE}: {rule.type} can never match, because its base "
                        f"{first.type} is listed first",
                        context={"file": ERROR_POLICY_FILE},
                    )
        self._names = {n: t for n, t in namespace.items() if issubclass(t, AraError)}

    @property
    def config(self) -> ErrorPolicyConfig:
        """Return the validated configuration."""
        return self._config

    def rule(self, kind: ErrorKind) -> KindRule:
        """Return the table row for ``kind``."""
        return self._config.kinds[kind]

    def _build(
        self,
        kind: ErrorKind,
        source: str,
        status: int | None = None,
        retry_after_s: float | None = None,
    ) -> Classification:
        row = self._config.kinds[kind]
        return Classification(
            kind=kind,
            error_class=row.error_class,
            outcome=row.outcome,
            retries=row.retries,
            refetches=row.refetches,
            action=row.action,
            breaker=row.breaker,
            unavailable=row.unavailable,
            penalty=row.penalty,
            penalty_max=row.penalty_max,
            disclose=row.disclose,
            source=source,
            status_code=status,
            retry_after_s=retry_after_s,
        )

    def classify_kind(self, kind: ErrorKind) -> Classification:
        """Classify a failure the agent itself detected (stale data, a gap, a repeated call)."""
        return self._build(kind, "signal")

    def classify_status(self, status: int, *, retry_after_s: float | None = None) -> Classification:
        """Classify an HTTP status. A status outside the table is ``unknown``, not a guess."""
        for rule in self._config.statuses:
            if rule.covers(status):
                return self._build(rule.kind, "status", status, retry_after_s)
        return self._build(ErrorKind.UNKNOWN, "default", status, retry_after_s)

    def classify_name(
        self, type_name: str, error_class: ErrorClass | None = None
    ) -> Classification:
        """Classify by exception type *name*, for a failure recorded as text (a step's error).

        Args:
            type_name: Class name of the exception, e.g. ``"BudgetExhaustedError"``, or a label the
                executor records for a failure that is not an exception (``"IterationCap"``).
            error_class: The class the caller already knows. It is authoritative: it came from the
                real exception, so a name that resolves to a kind of another class (the executor
                records the generic ``"LLMError"`` for a 503) yields the class's default kind
                instead of contradicting it.
        """
        kind = self._config.labels.get(type_name)
        if kind is None:
            found = self._names.get(type_name)
            kind = next(
                (
                    rule.kind
                    for exc_type, rule in self._rules
                    if found and issubclass(found, exc_type)
                ),
                None,
            )
        if kind is not None and (
            error_class is None or self._config.kinds[kind].error_class is error_class
        ):
            return self._build(kind, "name")
        if error_class is not None:
            return self._build(self._config.class_defaults[error_class], "class_default")
        return self._build(ErrorKind.UNKNOWN, "default")

    def classify(self, exc: BaseException) -> Classification:
        """Classify an exception: by type, refined by a carried status, else safely."""
        status = _status_of(exc)
        retry_after = getattr(exc, "retry_after_s", None)
        wait = float(retry_after) if isinstance(retry_after, int | float) else None
        for exc_type, rule in self._rules:
            if isinstance(exc, exc_type):
                if rule.refine and status is not None:
                    refined = self.classify_status(status, retry_after_s=wait)
                    if refined.kind is not ErrorKind.UNKNOWN:
                        return refined
                return self._build(rule.kind, "exception", status, wait)
        if isinstance(exc, AraError):
            return self._build(
                self._config.class_defaults[exc.error_class], "class_default", status, wait
            )
        return self._build(ErrorKind.UNKNOWN, "default", status, wait)

    def classify_validation(self, exc: ValidationError) -> Classification:
        """Classify a failed validation: the response (or request) did not match its schema."""
        return self._build(ErrorKind.MALFORMED, "exception")


def _status_of(exc: BaseException) -> int | None:
    """Return the HTTP status an exception carries, if it carries one."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    value = getattr(exc, "status_code", None)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def load_error_policy(config_dir: Path | None = None) -> ErrorPolicy:
    """Load and validate ``config/error_policy.yaml``.

    Raises:
        ara.errors.ConfigError: The file is missing, unreadable or invalid, or names an exception
            type that does not exist or can never match.
    """
    path = (config_dir or project_root() / "config") / ERROR_POLICY_FILE
    try:
        raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        return ErrorPolicy(ErrorPolicyConfig.model_validate(raw))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"cannot read {path}: {exc}", context={"file": ERROR_POLICY_FILE}
        ) from exc
    except ValidationError as exc:
        detail = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ConfigError(
            f"{path.name} is invalid: {exc.error_count()} error(s): {detail}",
            context={"file": ERROR_POLICY_FILE},
        ) from exc


@lru_cache(maxsize=1)
def default_error_policy() -> ErrorPolicy:
    """Return the shipped policy, loaded once."""
    return load_error_policy()
