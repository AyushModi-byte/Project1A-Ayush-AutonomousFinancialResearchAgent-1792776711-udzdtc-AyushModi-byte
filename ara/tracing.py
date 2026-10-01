"""Span-based tracing with JSONL export (PRD §58, §60, OBS-001; Blueprint §12).

A trace is an ordered set of spans with parent links, one file per ``trace_id``, one JSON object per
line. The schema is Blueprint §12 exactly, because the trace gallery (P52) renders a
Thought → Action → Observation timeline from these files and the renderer is written against that
shape.

**Why contextvars rather than passing a parent span around.** The executor fans out retrieval with
``asyncio.gather``. With a module-level "current span" variable, concurrent branches would overwrite
each other and the resulting tree would be wrong in a way that is invisible in the output — every
span would still have *a* parent, just not the right one. :class:`contextvars.ContextVar` is copied
into each task at creation, so each branch inherits the parent that was current when it was spawned
and cannot see its siblings' mutations. That property is what makes the parent/child integrity test
under ``gather`` meaningful.

Spans are written on close, in completion order. A span that raises still closes: the exporter
records ``status="error"`` with a redacted message, because a trace that drops its failures is
useless for the AB-2 error-recovery evidence.
"""

from __future__ import annotations

import contextvars
import json
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Protocol, Self, TextIO, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from ara.clock import Clock, SystemClock
from ara.errors import AraError
from ara.ids import IdFactory
from ara.logging import redact
from ara.models.enums import SpanKind, SpanStatus
from ara.usage import TokenUsage

__all__ = [
    "JsonlSpanExporter",
    "Span",
    "SpanExporter",
    "Tracer",
    "current_span_id",
    "current_trace_id",
]

_current_trace_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ara_trace_id", default=None
)
_current_span_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "ara_span_id", default=None
)


def current_trace_id() -> str | None:
    """Return the trace id in scope, or None outside a trace."""
    return _current_trace_id.get()


def current_span_id() -> str | None:
    """Return the span id in scope, or None outside a span."""
    return _current_span_id.get()


class SpanTokens(BaseModel):
    """Token counts attached to a span (Blueprint §12 ``tokens``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    input: int = Field(default=0, ge=0)
    output: int = Field(default=0, ge=0)
    model: str | None = None

    @classmethod
    def from_usage(cls, usage: TokenUsage, model: str | None = None) -> SpanTokens:
        """Build from a :class:`~ara.usage.TokenUsage`, folding reasoning into output.

        Reasoning tokens are billed as output by every provider ARA-1 uses, and Blueprint §12's span
        shape has two counters, so they are summed here. The unfolded breakdown stays available in
        the usage ledger.
        """
        return cls(
            input=usage.input_tokens,
            output=usage.output_tokens + usage.reasoning_tokens,
            model=model,
        )


class SpanError(BaseModel):
    """Failure detail on a span (Blueprint §12 ``error``).

    The field is named ``cls`` in Python and serialises as ``class``, which is what Blueprint §12
    specifies and what the trace renderer reads.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", populate_by_name=True)

    cls: str = Field(alias="class", min_length=1, max_length=80)
    message_redacted: str = Field(max_length=1000)


class Span(BaseModel):
    """One trace span, serialising to exactly the Blueprint §12 line shape."""

    model_config = ConfigDict(frozen=False, extra="forbid", validate_assignment=True)

    trace_id: str
    span_id: str
    parent_id: str | None = None
    ts_start: datetime
    ts_end: datetime | None = None
    kind: SpanKind
    component: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    attrs: dict[str, Any] = Field(default_factory=dict)
    status: SpanStatus = SpanStatus.OK
    tokens: SpanTokens | None = None
    latency_ms: int = Field(default=0, ge=0)
    error: SpanError | None = None

    def to_line(self) -> str:
        """Return the JSONL representation of this span."""
        payload = self.model_dump(mode="json", by_alias=True, exclude_none=True)
        return json.dumps(payload, separators=(",", ":"), sort_keys=True)

    @classmethod
    def from_line(cls, line: str) -> Span:
        """Parse a span back from a JSONL line.

        Raises:
            ValueError: If the line is not valid JSON or not a valid span.
        """
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"trace line is not valid JSON: {exc.msg}") from exc
        return cls.model_validate(payload)


@runtime_checkable
class SpanExporter(Protocol):
    """Where completed spans go."""

    def export(self, span: Span) -> None:
        """Write one completed span."""
        ...

    def close(self) -> None:
        """Release any resources held."""
        ...


class JsonlSpanExporter:
    """Appends spans to ``<directory>/<trace_id>.jsonl``.

    One file per trace, so the gallery can load a single run without scanning everything, and
    append-only, so a crashed run still leaves the spans it had completed. Writes take a lock:
    spans close from several asyncio tasks, and interleaved partial lines would corrupt the file.

    Args:
        directory: Where trace files are written. Created if absent.
    """

    __slots__ = ("_handles", "_lock", "directory")

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self._handles: dict[str, TextIO] = {}
        self._lock = threading.Lock()

    def export(self, span: Span) -> None:
        """Append ``span`` to its trace file."""
        line = span.to_line()
        with self._lock:
            handle = self._handles.get(span.trace_id)
            if handle is None:
                handle = self.path_for(span.trace_id).open("a", encoding="utf-8")
                self._handles[span.trace_id] = handle
            handle.write(line + "\n")
            handle.flush()

    def path_for(self, trace_id: str) -> Path:
        """Return the file a trace is written to."""
        return self.directory / f"{trace_id}.jsonl"

    def read_trace(self, trace_id: str) -> tuple[Span, ...]:
        """Read back every span of a trace, in file order.

        Raises:
            FileNotFoundError: If the trace has no file.
            ValueError: If a line is not a valid span.
        """
        path = self.path_for(trace_id)
        with path.open(encoding="utf-8") as handle:
            return tuple(Span.from_line(line) for line in handle if line.strip())

    def close(self) -> None:
        """Close every open trace file."""
        with self._lock:
            for handle in self._handles.values():
                handle.close()
            self._handles.clear()


class Tracer:
    """Creates spans and hands them to an exporter.

    Args:
        trace_id: Identity of this trace. One per run.
        exporter: Where completed spans go. ``None`` collects them in memory only, which is what a
            dry run or a unit test wants.
        clock: Injected time source (CLAUDE.md §2).
        ids: Injected id factory, so a test can produce deterministic span ids.
        component: Default component name for spans that do not override it.
    """

    __slots__ = ("_clock", "_component", "_enter_token", "_exporter", "_ids", "_spans", "_trace_id")

    def __init__(
        self,
        *,
        trace_id: str,
        exporter: SpanExporter | None = None,
        clock: Clock | None = None,
        ids: IdFactory | None = None,
        component: str = "ara",
    ) -> None:
        self._trace_id = trace_id
        self._exporter = exporter
        self._clock = clock or SystemClock()
        self._ids = ids or IdFactory()
        self._component = component
        self._spans: list[Span] = []
        self._enter_token: contextvars.Token[str | None] | None = None

    @property
    def trace_id(self) -> str:
        """Return this tracer's trace id."""
        return self._trace_id

    @property
    def spans(self) -> tuple[Span, ...]:
        """Return the spans completed so far, in completion order."""
        return tuple(self._spans)

    @contextmanager
    def span(
        self,
        kind: SpanKind,
        name: str,
        *,
        component: str | None = None,
        attrs: Mapping[str, Any] | None = None,
    ) -> Iterator[Span]:
        """Open a span, yield it for mutation, and export it on close.

        The span is the current parent for anything opened inside the block, including inside tasks
        spawned from it. Attributes are redacted on the way in and again on close, so a caller that
        attaches a raw tool argument cannot leak a key.

        Args:
            kind: Blueprint §12 span kind.
            name: Short label, e.g. the tool name or node name.
            component: Overrides the tracer's default component.
            attrs: Kind-specific attributes (Blueprint §12).

        Yields:
            The live :class:`Span`, so the body can set ``attrs``, ``tokens`` or ``status``.
        """
        span = Span(
            trace_id=self._trace_id,
            span_id=self._ids.span_id(),
            parent_id=_current_span_id.get(),
            ts_start=self._clock.now(),
            kind=kind,
            component=component or self._component,
            name=name,
            attrs=dict(redact(dict(attrs or {}))),
        )
        trace_token = _current_trace_id.set(self._trace_id)
        span_token = _current_span_id.set(span.span_id)
        started = self._clock.monotonic()
        try:
            yield span
        except BaseException as exc:
            span.status = SpanStatus.ERROR
            span.error = SpanError(
                **{
                    "class": type(exc).__name__,
                    "message_redacted": _redacted_message(exc),
                }
            )
            raise
        finally:
            _current_span_id.reset(span_token)
            _current_trace_id.reset(trace_token)
            span.ts_end = self._clock.now()
            span.latency_ms = max(int((self._clock.monotonic() - started) * 1000), 0)
            span.attrs = dict(redact(span.attrs))
            self._spans.append(span)
            if self._exporter is not None:
                self._exporter.export(span)

    def record_error(self, span: Span, exc: BaseException) -> None:
        """Mark ``span`` as failed without re-raising.

        For a failure the caller handles and recovers from: the span still records what happened, so
        AB-2 can count a recovered error rather than seeing nothing.
        """
        span.status = SpanStatus.ERROR
        span.error = SpanError(
            **{"class": type(exc).__name__, "message_redacted": _redacted_message(exc)}
        )

    def __enter__(self) -> Self:
        """Enter the tracer, making its trace id current for the block."""
        self._enter_token = _current_trace_id.set(self._trace_id)
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Leave the tracer and close its exporter."""
        del exc_type, exc, tb
        if self._enter_token is not None:
            _current_trace_id.reset(self._enter_token)
            self._enter_token = None
        if self._exporter is not None:
            self._exporter.close()


def _redacted_message(exc: BaseException) -> str:
    """Return a log-safe message for ``exc``.

    :class:`~ara.errors.AraError` already carries a redacted message by construction; for anything
    else the string form goes through the redactor, truncated so a provider dumping a request body
    cannot fill the trace.
    """
    text = exc.message if isinstance(exc, AraError) else str(exc)
    masked = redact(text)
    rendered = masked if isinstance(masked, str) else str(masked)
    return rendered[:1000]
