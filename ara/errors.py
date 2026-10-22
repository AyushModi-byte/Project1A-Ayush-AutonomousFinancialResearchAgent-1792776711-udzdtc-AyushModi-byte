"""Exception hierarchy for ARA-1 (CLAUDE.md §2: meaningful, typed, no bare except).

Every ARA-1 exception derives from :class:`AraError`, so a process boundary can catch the family,
and every one carries an :class:`~ara.models.enums.ErrorClass` from the PRD §46 taxonomy. The class
is what decides recovery, and the mapping is deliberately narrow:

* ``TRANSIENT`` — retry with backoff (ERR-001). Timeouts, 429s, 5xx, connection resets.
* ``QUOTA`` — a free-tier allowance is spent. Transient in principle, but the window outlasts the
  run, so the budget governor skips the tool instead of waiting (PRD §83).
* ``PERMANENT`` — retrying the identical request cannot help. Bad credentials, a malformed request,
  a retired model.
* ``QUALITY`` — the call succeeded but the data is unusable: stale, missing, or contradictory. The
  response is to disclose or fall back, never to retry.
* ``REASONING`` — the agent itself went wrong: hallucination, circular reasoning, premature stop.
  Handled by the guards (ERR-005), not by the network layer.

``transient`` is a derived property rather than a separate flag, so a class cannot be marked
``QUOTA`` and ``transient`` at the same time: there is one source of truth and the boolean is read
off it.
"""

from __future__ import annotations

from ara.models.enums import ErrorClass

__all__ = [
    "AdmissionError",
    "AraError",
    "BudgetExhaustedError",
    "CacheError",
    "CalcError",
    "CircuitOpenError",
    "CircularReasoningError",
    "ConfigError",
    "ContextBudgetError",
    "ContextError",
    "DataQualityError",
    "EmbedderMismatchError",
    "EntityNotFoundError",
    "EvaluationError",
    "FilingNotFoundError",
    "GraphStateError",
    "InvalidRequestError",
    "LLMAuthError",
    "LLMError",
    "LLMRateLimitError",
    "LLMResponseError",
    "LLMTimeoutError",
    "LLMUnavailableError",
    "MemoryStoreError",
    "PlanningError",
    "PrematureTerminationError",
    "QueueFullError",
    "QueueTimeoutError",
    "QuotaExhaustedError",
    "SchemaValidationError",
    "StaleDataError",
    "SynthesisError",
    "ToolAuthError",
    "ToolError",
    "ToolExecutionError",
    "ToolNotFoundError",
    "ToolRateLimitError",
    "ToolTimeoutError",
    "ToolUnavailableError",
    "UngroundedClaimError",
    "VerificationError",
]


class AraError(Exception):
    """Base class for every error raised by ARA-1.

    Args:
        message: Human-readable description. Must never contain a secret; callers pass redacted
            text, and :mod:`ara.logging` is the second line of defence.
        context: Optional structured detail for logs and traces.
    """

    #: Taxonomy class from PRD §46. Subclasses override it; recovery routing reads it.
    error_class: ErrorClass = ErrorClass.PERMANENT

    def __init__(self, message: str, *, context: dict[str, object] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.context: dict[str, object] = dict(context or {})

    def __str__(self) -> str:
        """Return the message, with the context appended in sorted key order when present."""
        if not self.context:
            return self.message
        detail = ", ".join(f"{key}={self.context[key]!r}" for key in sorted(self.context))
        return f"{self.message} ({detail})"

    @property
    def transient(self) -> bool:
        """Return True when the retry policy may act on this error (PRD §47).

        Only ``TRANSIENT`` qualifies. ``QUOTA`` is excluded deliberately: the allowance resets on a
        window longer than a research run, so retrying inside the run spends attempts the fallback
        chain needs without ever succeeding.
        """
        return self.error_class is ErrorClass.TRANSIENT


class ConfigError(AraError):
    """Configuration is missing, malformed or contradictory.

    Always permanent: no amount of retrying fixes a missing key. The message must tell the operator
    exactly what to do (which environment variable to set, which file to create).
    """

    error_class = ErrorClass.PERMANENT


class InvalidRequestError(AraError):
    """The user's research request cannot be accepted as given (empty, oversized, unusable).

    Permanent: the same input fails the same way. The message says what to change, because the
    audience is the person who typed the request, not an operator.
    """

    error_class = ErrorClass.PERMANENT


class SchemaValidationError(AraError):
    """A payload failed validation at a boundary.

    Permanent by construction: the same bytes fail the same way. Raised by the tool registry when
    arguments do not match a tool's schema, and by the evidence normaliser when a provider response
    cannot be mapped onto the domain model.
    """

    error_class = ErrorClass.PERMANENT


# --------------------------------------------------------------------------- LLM layer
class LLMError(AraError):
    """An LLM provider call failed.

    Args:
        message: Redacted description of the failure.
        provider: Provider identifier, e.g. ``"gemini"`` or ``"groq"``.
        model: Model identifier the call targeted, when known.
        status_code: HTTP status, when the failure came from an HTTP response.
        retry_after_s: Provider-supplied wait hint in seconds, when one was given.
        error_class: Overrides the subclass default when the provider's response is explicit.
        transient: Convenience form of ``error_class``: ``True`` maps to ``TRANSIENT``, ``False``
            to ``PERMANENT``. Ignored when ``error_class`` is given.
        context: Extra structured detail.
    """

    error_class = ErrorClass.PERMANENT

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str | None = None,
        status_code: int | None = None,
        retry_after_s: float | None = None,
        error_class: ErrorClass | None = None,
        transient: bool | None = None,
        context: dict[str, object] | None = None,
    ) -> None:
        merged: dict[str, object] = {"provider": provider}
        if model is not None:
            merged["model"] = model
        if status_code is not None:
            merged["status_code"] = status_code
        if retry_after_s is not None:
            merged["retry_after_s"] = retry_after_s
        merged.update(context or {})
        super().__init__(message, context=merged)
        self.provider = provider
        self.model = model
        self.status_code = status_code
        self.retry_after_s = retry_after_s
        if error_class is not None:
            self.error_class = error_class
        elif transient is not None:
            self.error_class = ErrorClass.TRANSIENT if transient else ErrorClass.PERMANENT


class LLMRateLimitError(LLMError):
    """Provider rejected the call for rate-limit or quota reasons (HTTP 429).

    Classed ``TRANSIENT`` rather than ``QUOTA``: a 429 is usually a per-minute limit that clears
    inside a run. A provider message that names an exhausted daily allowance should be raised as
    :class:`QuotaExhaustedError` instead.
    """

    error_class = ErrorClass.TRANSIENT


class LLMUnavailableError(LLMError):
    """Provider or model is temporarily unavailable (HTTP 5xx, including Gemini's 503)."""

    error_class = ErrorClass.TRANSIENT


class LLMTimeoutError(LLMError):
    """The provider did not answer inside the configured timeout."""

    error_class = ErrorClass.TRANSIENT


class LLMAuthError(LLMError):
    """Credentials were rejected or absent (HTTP 401/403). Permanent until configuration changes."""

    error_class = ErrorClass.PERMANENT


class LLMResponseError(LLMError):
    """The provider answered, but the payload was unusable.

    Covers malformed JSON, a response that violates the requested schema, a refusal and an empty
    completion. Permanent by default, because re-sending an identical request usually reproduces the
    problem; the router prefers switching model over retrying.
    """

    error_class = ErrorClass.PERMANENT


# --------------------------------------------------------------------------- tool layer
class ToolError(AraError):
    """Base class for tool failures (Blueprint §9).

    Args:
        message: Redacted description.
        tool: Tool identifier.
        status_code: HTTP status, when there was one.
        retry_after_s: Provider wait hint, when given.
        context: Extra structured detail.
    """

    error_class = ErrorClass.PERMANENT

    def __init__(
        self,
        message: str,
        *,
        tool: str,
        status_code: int | None = None,
        retry_after_s: float | None = None,
        context: dict[str, object] | None = None,
    ) -> None:
        merged: dict[str, object] = {"tool": tool}
        if status_code is not None:
            merged["status_code"] = status_code
        if retry_after_s is not None:
            merged["retry_after_s"] = retry_after_s
        merged.update(context or {})
        super().__init__(message, context=merged)
        self.tool = tool
        self.status_code = status_code
        self.retry_after_s = retry_after_s


class ToolNotFoundError(ToolError):
    """The registry has no such tool, or it is not unlocked in this run mode (ADR-012)."""

    error_class = ErrorClass.PERMANENT


class ToolExecutionError(ToolError):
    """A tool failed transiently for a reason with no more specific subclass below.

    Prefer a subclass when the cause is known: the attempt record's ``outcome`` is derived from the
    exception *type* (``tools/executor.py``), so a 429 reported as a bare
    ``ToolExecutionError`` lands in the trace as a generic server error and the rate-limit metrics
    under-count.
    """

    error_class = ErrorClass.TRANSIENT


class ToolTimeoutError(ToolExecutionError):
    """A tool exceeded its per-call timeout (Blueprint §6 "Limits/timeout").

    Transient, and that classification is load-bearing: ERR-001 retries transient failures, and a
    timeout recorded as permanent would never be retried even though a slow provider is the single
    most retryable thing that happens.
    """

    error_class = ErrorClass.TRANSIENT


class ToolRateLimitError(ToolExecutionError):
    """A provider returned 429. Distinct from :class:`QuotaExhaustedError`.

    A rate limit says *too fast* and clears in seconds, so the right response is to back off and
    retry; an exhausted quota says *too many* and clears when the provider's window rolls over, so
    the right response is the fallback chain. Collapsing the two would make the governor wait out a
    window that will not move.
    """

    error_class = ErrorClass.TRANSIENT


class ToolUnavailableError(ToolExecutionError):
    """A provider returned 5xx, or the connection failed."""

    error_class = ErrorClass.TRANSIENT


class ToolAuthError(ToolError):
    """A provider rejected the credentials (401/403).

    Permanent: retrying with the same key cannot succeed, and SEC's 403-without-User-Agent is a
    configuration fault rather than a transient one (docs/API_VIABILITY.md §2).
    """

    error_class = ErrorClass.PERMANENT


class EntityNotFoundError(ToolError):
    """The company the caller named does not resolve to an identifier (Blueprint §6 T01).

    Raised for an unknown ticker and also for the private and newly-listed cases (FR-009): a company
    with no EDGAR registration looks identical to a typo from the tool's side, and the honest answer
    to both is "no such filer", never a guessed CIK. Classed ``QUALITY`` rather than ``PERMANENT``
    because nothing is wrong with the call: the *data* does not exist, and the response is a
    disclosed gap or a different source, never a retry.
    """

    error_class = ErrorClass.QUALITY


class FilingNotFoundError(ToolError):
    """The company resolved, but no filing matches the requested form, year or accession.

    Distinct from :class:`EntityNotFoundError` because the recovery differs: an unknown company
    needs disambiguation, whereas a missing filing for a known one usually means a neighbouring year
    or the XBRL fallback. ``QUALITY`` for the same reason.
    """

    error_class = ErrorClass.QUALITY


class CircuitOpenError(ToolError):
    """The breaker is open for this tool, so the call was not attempted (ERR-003).

    Transient, because the breaker moves to half-open after its cooldown — but the caller should go
    to the next link in the fallback chain rather than wait for it.
    """

    error_class = ErrorClass.TRANSIENT


class CacheError(AraError):
    """The cache could not be read or written.

    Transient and never fatal: a cache failure costs performance and quota, not correctness, so the
    caller proceeds to the live source.
    """

    error_class = ErrorClass.TRANSIENT


class CalcError(ToolError):
    """A deterministic calculation cannot be performed on the inputs it was given (PRD §42).

    Raised instead of returning NaN, infinity or a silently wrong number: a zero denominator, a
    negative CAGR base, mismatched units or periods, an unsourced input. Classed ``QUALITY`` because
    the call succeeded and the *data* is what cannot be used; it is never retried, and the caller's
    recovery is to disclose the metric as unavailable.

    Args:
        message: What was wrong and what the caller can do about it.
        tool: Tool id; defaults to the engine.
        context: Extra structured detail.
    """

    error_class = ErrorClass.QUALITY

    def __init__(
        self,
        message: str,
        *,
        tool: str = "calculation_engine",
        context: dict[str, object] | None = None,
    ) -> None:
        super().__init__(message, tool=tool, context=context)


class QuotaExhaustedError(ToolError):
    """A provider's free-tier allowance is spent (PRD §83, ADR-006)."""

    error_class = ErrorClass.QUOTA


class BudgetExhaustedError(AraError):
    """ARA-1's own budget is spent: logical calls, attempts, tokens or the deadline (ADR-007).

    Triggers degradation rather than failure: the run synthesises what it has and discloses the gap
    (ERR-004).
    """

    error_class = ErrorClass.QUOTA


# --------------------------------------------------------------------------- admission
class AdmissionError(AraError):
    """A research request was not admitted to run (P50; ADR-137).

    Transient: the request is fine and the system is busy, so asking again later is the remedy.
    """

    error_class = ErrorClass.TRANSIENT


class QueueFullError(AdmissionError):
    """Every run slot is taken and the waiting line is full: the request is turned away at once."""


class QueueTimeoutError(AdmissionError):
    """The request waited for a run slot longer than the policy allows and was dropped."""


# --------------------------------------------------------------------------- data quality
class DataQualityError(AraError):
    """Data arrived but is not usable as it stands (Blueprint §9 "data quality" rows).

    Never retried: the call already succeeded. The response is a fallback source or a disclosed gap.
    """

    error_class = ErrorClass.QUALITY


class StaleDataError(DataQualityError):
    """The only available value is past its TTL (Blueprint §9 "stale data").

    Usually handled by using the value with a staleness flag and a confidence penalty rather than by
    raising; raised when a caller asked for fresh data specifically.
    """

    error_class = ErrorClass.QUALITY


class EmbedderMismatchError(ConfigError):
    """A vector collection was built with a different embedding model (PRD §29, ERROR_LOG E5).

    Permanent and loud: vectors from two models live in different spaces, so mixing them returns
    plausible-looking nonsense. The message carries the migration instruction.
    """


class MemoryStoreError(AraError):
    """The vector or episodic store could not be read or written (MEM-002, MEM-003).

    Transient: a failed write replays from the write-ahead queue (Blueprint §6 T07), and a failed
    read degrades to no memory hits rather than to a failed run.
    """

    error_class = ErrorClass.TRANSIENT


class ContextError(AraError):
    """The short-term context was misused: an unsourced figure, a discarded session (MEM-001)."""

    error_class = ErrorClass.PERMANENT


class ContextBudgetError(ContextError):
    """What cannot be dropped does not fit the token budget.

    Raised when the query, assumptions, plan and pinned facts alone exceed the input budget. They
    are never silently truncated; the caller unpins, shortens or raises the budget.
    """


# --------------------------------------------------------------------------- reasoning guards
class SynthesisError(AraError):
    """Synthesis could not proceed, e.g. a conflict group that cannot be normalised."""

    error_class = ErrorClass.QUALITY


class PlanningError(AraError):
    """A plan operation broke an invariant (for example a replan that altered a completed step).

    A bug in the planner, not a bad plan: bad plans are validation issues, not exceptions.
    """

    error_class = ErrorClass.REASONING


class VerificationError(AraError):
    """The verification pipeline itself failed, as distinct from a claim failing verification."""

    error_class = ErrorClass.QUALITY


class UngroundedClaimError(AraError):
    """A claim reached the report with no evidence and no calculation record (FA-5, ERR-005).

    Classed ``REASONING``: nothing external went wrong. The response is to remove the claim, never
    to soften it (PRD §55).
    """

    error_class = ErrorClass.REASONING


class CircularReasoningError(AraError):
    """The same tool was called with the same arguments, expecting a different answer (ERR-005).

    Detected by fingerprint repeat (:func:`ara.ids.args_fingerprint`). The response is to serve the
    cached observation and replan.
    """

    error_class = ErrorClass.REASONING


class PrematureTerminationError(AraError):
    """The agent tried to finish with required coverage unmet (ERR-005).

    The response is to continue, or to record a :class:`~ara.models.report.DegradationNote` and
    disclose the gap — not to ship a quietly incomplete report.
    """

    error_class = ErrorClass.REASONING


class GraphStateError(AraError):
    """A graph node ran without the state an earlier node should have produced (P25).

    A wiring defect, not a data problem: the Blueprint §2 edges guarantee the order, so this means a
    node was added or re-ordered without its producer. Classed ``PERMANENT``: retrying the same
    graph cannot help.
    """

    error_class = ErrorClass.PERMANENT


class EvaluationError(AraError):
    """A metric could not be computed.

    Classed ``QUALITY``: the right response is a :class:`~ara.models.runtime.MetricResult` with
    ``value=None`` and a stated reason, not a zero.
    """

    error_class = ErrorClass.QUALITY
