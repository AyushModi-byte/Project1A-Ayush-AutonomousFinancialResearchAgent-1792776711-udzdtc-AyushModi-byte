"""Structured JSON logging with secret redaction (PRD §59, SEC-001; Blueprint §12).

Every log line is JSON with the fields PRD §59 names: ``ts``, ``level``, ``trace_id``,
``span_id``, ``component``, ``event`` and the remaining key/values as attributes. Trace and span
ids come from the same contextvars :mod:`ara.tracing` sets, so a log line and a span can be joined
without the caller threading ids through every function.

**Redaction is the point of this module.** Two independent mechanisms, because either alone leaks:

1. **By key.** A key whose *tokens* include ``key``, ``token``, ``secret``, ``password``,
   ``credential``, ``auth`` or ``bearer`` has its value replaced wholesale. This catches
   ``api_key``, ``apiKey``, ``Authorization`` and ``refresh_token`` without the caller thinking
   about it. Matching is on tokens rather than raw substrings on purpose: a substring rule also
   redacts ``monkey`` and ``keywords``, and a search tool's ``keywords`` field is real data.
2. **By value.** Secrets loaded from the environment are registered with :func:`register_secret`,
   and any string containing one has that substring replaced — not just values that equal it.
   Substring matching is what catches a secret embedded in a URL query string, in a ``curl``
   reproduction line, or in a provider's echoed error message, which is how keys usually escape.

Both walk nested dicts, lists and tuples to arbitrary depth, because the leak is never at the top
level — it is three levels down inside a tool's echoed request payload.

Secrets are never themselves logged, and the registry holds only the values, never where they came
from.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Iterator, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final, TextIO, cast

import structlog
from pydantic import SecretStr

from ara.config import Settings

__all__ = [
    "REDACTED",
    "clear_secrets",
    "configure_logging",
    "get_logger",
    "is_sensitive_key",
    "redact",
    "redact_mapping",
    "register_secret",
    "register_settings_secrets",
]

#: Replacement text. Fixed and distinctive, so a leak test can assert on it and an operator reading
#: a log knows a value was withheld rather than absent.
REDACTED: Final[str] = "***REDACTED***"

#: Words that make a key sensitive. Matched against the key's *tokens*, not as a substring of the
#: whole key: a naive substring match redacts ``monkey`` and ``keywords``, which silently destroys
#: ordinary data — a search tool's ``keywords`` field is a real example.
_SENSITIVE_WORDS: Final[frozenset[str]] = frozenset(
    {
        "apikey",
        "auth",
        "authorization",
        "bearer",
        "credential",
        "credentials",
        "key",
        "keys",
        "passwd",
        "password",
        "pwd",
        "secret",
        "secrets",
        "signature",
        "token",
        "tokens",
    }
)

#: Concatenated forms that carry no separator to tokenise on.
_SENSITIVE_RUNS: Final[tuple[str, ...]] = (
    "apikey",
    "accesstoken",
    "authtoken",
    "refreshtoken",
    "secretkey",
    "privatekey",
    "clientsecret",
)

#: Splits an identifier into words across separators and camelCase boundaries.
_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+")


def is_sensitive_key(key: str) -> bool:
    """Return True when a mapping key's value must be masked regardless of content.

    Tokenises the key on separators and camelCase boundaries, so ``api_key``, ``API_KEY``,
    ``apiKey`` and ``x-api-key-backup`` all match while ``monkey``, ``keywords`` and ``turkey`` do
    not. Concatenated forms with no separator, such as ``apikey``, are matched explicitly.
    """
    words = {word.lower() for word in _WORD_RE.findall(key)}
    if words & _SENSITIVE_WORDS:
        return True
    squashed = re.sub(r"[^a-z0-9]", "", key.lower())
    return any(run in squashed for run in _SENSITIVE_RUNS)


#: Shortest secret worth substring-matching. Below this, false positives would mangle ordinary text.
_MIN_SECRET_LENGTH: Final[int] = 8

#: Registered secret values. Module-level because the redaction processor is called from structlog
#: without a path to pass state down; the contents are values only, with no provenance.
_SECRETS: set[str] = set()

#: How deep to walk a payload before giving up. Deep enough for any real tool response, shallow
#: enough that a self-referential structure cannot hang the logger.
_MAX_DEPTH: Final[int] = 12


def register_secret(value: str | SecretStr | None) -> None:
    """Register a secret so it is masked wherever it appears in a log or trace payload.

    Short or empty values are ignored: masking a three-character string would corrupt unrelated
    text without protecting anything meaningful.
    """
    if value is None:
        return
    raw = value.get_secret_value() if isinstance(value, SecretStr) else value
    if len(raw) >= _MIN_SECRET_LENGTH:
        _SECRETS.add(raw)


def register_settings_secrets(settings: Settings) -> None:
    """Register every secret held in ``settings``.

    Called by :func:`configure_logging`. Walks the model's fields rather than naming them, so a
    provider key added to :class:`~ara.config.Settings` later is protected without touching this
    module.
    """
    for name in type(settings).model_fields:
        value = getattr(settings, name, None)
        if isinstance(value, SecretStr):
            register_secret(value)


def clear_secrets() -> None:
    """Forget every registered secret. Used by tests to isolate the registry."""
    _SECRETS.clear()


def _mask_secrets_in_text(text: str) -> str:
    """Replace any registered secret appearing inside ``text``."""
    if not _SECRETS:
        return text
    masked = text
    for secret in _SECRETS:
        if secret in masked:
            masked = masked.replace(secret, REDACTED)
    return masked


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Return ``value`` with sensitive keys and registered secret values masked.

    Recurses through mappings, lists, tuples and sets. :class:`~pydantic.SecretStr` is replaced
    without ever calling ``get_secret_value``, and Pydantic models are dumped first so a secret
    nested inside one is reached.
    """
    if _depth > _MAX_DEPTH:
        return REDACTED
    if isinstance(value, SecretStr):
        return REDACTED
    if isinstance(value, str):
        return _mask_secrets_in_text(value)
    if isinstance(value, MutableMapping | dict):
        return {
            key: (
                REDACTED
                if isinstance(key, str) and is_sensitive_key(key)
                else redact(item, _depth=_depth + 1)
            )
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item, _depth=_depth + 1) for item in value]
    if isinstance(value, tuple):
        return tuple(redact(item, _depth=_depth + 1) for item in value)
    if isinstance(value, set | frozenset):
        return {redact(item, _depth=_depth + 1) for item in value}
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            dumped = model_dump(mode="json")
        except (TypeError, ValueError):  # pragma: no cover - defensive
            return REDACTED
        return redact(dumped, _depth=_depth + 1)
    return value


def redact_mapping(payload: dict[str, Any]) -> dict[str, Any]:
    """Return a redacted copy of ``payload``.

    The typed entry point for code that assembles a payload destined for a model field such as
    ``ToolCallRecord.args_redacted``, so a secret is removed before it is stored, not only before it
    is logged.
    """
    result = redact(payload)
    if not isinstance(result, dict):  # pragma: no cover - redact preserves dict shape
        raise TypeError("redaction of a mapping must yield a mapping")
    return result


def _redaction_processor(
    logger: Any,
    method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Structlog processor applying :func:`redact` to the whole event."""
    del logger, method_name
    redacted = redact(dict(event_dict))
    if not isinstance(redacted, dict):  # pragma: no cover - redact preserves dict shape
        raise TypeError("redaction of an event must yield a mapping")
    return redacted


def _trace_context_processor(
    logger: Any,
    method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Attach the current trace and span ids from the tracing contextvars.

    Imported lazily to keep :mod:`ara.logging` and :mod:`ara.tracing` free of an import cycle: the
    tracer logs, and the logger reads the tracer's context.
    """
    from ara.tracing import current_span_id, current_trace_id

    trace_id = current_trace_id()
    span_id = current_span_id()
    if trace_id is not None:
        event_dict.setdefault("trace_id", trace_id)
    if span_id is not None:
        event_dict.setdefault("span_id", span_id)
    return event_dict


_ROUTE: ContextVar[TextIO | None] = ContextVar("ara_log_route", default=None)


class _RoutedStream:
    """A file-like that writes to the stream routed to the current context, else to ``base``.

    Logging is configured once per process, so a run that wants its own ``run.log`` cannot swap the
    process-wide stream without taking the log lines of every run alongside it (P50: five
    concurrent runs wrote into whichever file was configured last).
    """

    def __init__(self, base: TextIO) -> None:
        self._base = base

    def _target(self) -> TextIO:
        return _ROUTE.get() or self._base

    def write(self, text: str, /) -> int:
        return self._target().write(text)

    def flush(self) -> None:
        self._target().flush()


@contextmanager
def routed_to(stream: TextIO) -> Iterator[None]:
    """Send this task's log lines (and those of the tasks it starts) to ``stream``."""
    token = _ROUTE.set(stream)
    try:
        yield
    finally:
        _ROUTE.reset(token)


def configure_logging(
    settings: Settings | None = None,
    *,
    level: str | None = None,
    json_output: bool = True,
    stream: Any = None,
) -> None:
    """Configure structlog for the process.

    Args:
        settings: When given, its secrets are registered and its ``log_level`` is the default.
        level: Explicit level override, e.g. ``"DEBUG"``.
        json_output: JSON lines when True (the default, and what the trace tooling expects); a
            developer-readable console renderer when False.
        stream: Destination; defaults to stderr so log output never contaminates a report written to
            stdout.

    Safe to call more than once: the last call wins, which is what a CLI entry point needs. A task
    that wants its own destination uses :func:`routed_to` instead of reconfiguring.
    """
    if settings is not None:
        register_settings_secrets(settings)
    chosen = (level or (settings.log_level if settings else "INFO")).upper()

    renderer: Any = (
        structlog.processors.JSONRenderer()
        if json_output
        else structlog.dev.ConsoleRenderer(colors=False)
    )

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True, key="ts"),
            _trace_context_processor,
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            # Redaction runs last among the mutating processors, so anything an earlier processor
            # added - including a formatted exception message - is covered.
            _redaction_processor,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelNamesMapping()[chosen]),
        logger_factory=structlog.PrintLoggerFactory(
            file=cast(TextIO, _RoutedStream(stream or sys.stderr))  # file-like: write and flush
        ),
        cache_logger_on_first_use=False,
    )


def get_logger(component: str) -> structlog.stdlib.BoundLogger:
    """Return a logger bound to ``component`` (PRD §59's ``component`` field).

    Args:
        component: Dotted name of the emitting module or node, e.g. ``tool_runner``.

    Returns a **lazy** proxy, which matters at module scope. ``structlog.get_logger().bind(...)``
    materialises the configuration *at bind time*, so a logger created during import — the natural
    place for one — would freeze whatever configuration existed before :func:`configure_logging`
    ran, and then write unstructured output to stderr while bypassing the redaction processor
    entirely. Passing the initial value to ``get_logger`` instead defers binding to the first log
    call, so late configuration is honoured and every line goes through redaction (SEC-001).
    """
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(component=component)
    return logger
