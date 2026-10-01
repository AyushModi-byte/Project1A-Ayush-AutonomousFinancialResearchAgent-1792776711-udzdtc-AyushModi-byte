"""Exception hierarchy for ARA-1 (CLAUDE.md §2: meaningful, typed, no bare except).

P02 introduces only the errors the configuration and LLM layers need. Later prompts extend this
module (tool, memory, synthesis and verification errors); every ARA-1 exception derives from
:class:`AraError` so callers can catch the whole family at a process boundary.

The ``transient`` flag is the contract the retry policy (ERR-001, implemented in P33) reads: a
transient error is worth retrying with backoff, a permanent one is not. Subclasses declare it as
a class attribute, and a call site may override it per instance when the provider's response says
something more specific.
"""

from __future__ import annotations

__all__ = [
    "AraError",
    "ConfigError",
    "LLMAuthError",
    "LLMError",
    "LLMRateLimitError",
    "LLMResponseError",
    "LLMTimeoutError",
    "LLMUnavailableError",
]


class AraError(Exception):
    """Base class for every error raised by ARA-1.

    Args:
        message: Human-readable description. Must never contain a secret; callers pass
            redacted text (the central logging filter in P04 is the second line of defence).
        context: Optional structured detail for logs and traces.
    """

    #: Whether retrying the same operation could plausibly succeed.
    transient: bool = False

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


class ConfigError(AraError):
    """Configuration is missing, malformed or contradictory.

    Always permanent: no amount of retrying fixes a missing key. The message must tell the
    operator exactly what to do (which environment variable to set, which file to create).
    """

    transient = False


class LLMError(AraError):
    """An LLM provider call failed.

    Args:
        message: Redacted description of the failure.
        provider: Provider identifier, e.g. ``"gemini"`` or ``"groq"``.
        model: Model identifier the call targeted, when known.
        status_code: HTTP status, when the failure came from an HTTP response.
        retry_after_s: Provider-supplied wait hint in seconds, when one was given.
        transient: Overrides the subclass default when the provider's response is explicit.
        context: Extra structured detail.
    """

    transient = False

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model: str | None = None,
        status_code: int | None = None,
        retry_after_s: float | None = None,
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
        if transient is not None:
            self.transient = transient


class LLMRateLimitError(LLMError):
    """Provider rejected the call for rate-limit or quota reasons (HTTP 429)."""

    transient = True


class LLMUnavailableError(LLMError):
    """Provider or model is temporarily unavailable (HTTP 5xx, including Gemini's 503)."""

    transient = True


class LLMTimeoutError(LLMError):
    """The provider did not answer inside the configured timeout."""

    transient = True


class LLMAuthError(LLMError):
    """Credentials were rejected or absent (HTTP 401/403). Permanent until configuration changes."""

    transient = False


class LLMResponseError(LLMError):
    """The provider answered, but the payload was unusable.

    Covers malformed JSON, a response that violates the requested schema, a refusal and an empty
    completion. Permanent by default, because re-sending an identical request usually reproduces
    the problem; the router prefers switching model over retrying.
    """

    transient = False
