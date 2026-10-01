"""Tests for ara.tracing (PRD §58, §60, OBS-001; Blueprint §12).

The load-bearing test here is parent/child integrity under ``asyncio.gather``. The executor fans out
retrieval concurrently, and with a module-level "current span" the resulting tree would still *look*
valid — every span would have a parent, just the wrong one — so the error would be invisible in the
output. These tests assert the tree is actually correct.
"""

import asyncio
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ara.clock import Clock
from ara.errors import LLMRateLimitError
from ara.ids import IdFactory
from ara.logging import REDACTED, clear_secrets, register_secret
from ara.models.enums import SpanKind, SpanStatus
from ara.tracing import (
    JsonlSpanExporter,
    Span,
    SpanTokens,
    Tracer,
    current_span_id,
    current_trace_id,
)
from ara.usage import TokenUsage

CANARY = "sk-canary-trace-7b21e9f04c6d8a3"


class StepClock:
    """A deterministic :class:`~ara.clock.Clock` that advances by a fixed step on each read."""

    def __init__(self, *, start: datetime | None = None, step_s: float = 0.25) -> None:
        self._now = start or datetime(2026, 10, 1, 12, 0, tzinfo=UTC)
        self._monotonic = 1000.0
        self._step = step_s

    def now(self) -> datetime:
        current = self._now
        self._now = self._now.fromtimestamp(self._now.timestamp() + self._step, tz=UTC)
        return current

    def monotonic(self) -> float:
        current = self._monotonic
        self._monotonic += self._step
        return current


@pytest.fixture
def tracer() -> Iterator[Tracer]:
    """An in-memory tracer with a deterministic clock and sequential span ids."""
    clear_secrets()
    counter = iter(range(1, 10_000))

    def sequential_uuid() -> uuid.UUID:
        """Return distinct UUIDs that differ in their *leading* bytes.

        ``IdFactory`` takes a prefix of ``uuid.hex``, so a counter placed in the low bits would
        produce identical ids and make the concurrency assertions vacuous.
        """
        return uuid.UUID(int=next(counter) << 96)

    yield Tracer(
        trace_id="tr_test",
        clock=StepClock(),
        ids=IdFactory(uuid_factory=sequential_uuid),
        component="test",
    )
    clear_secrets()


def test_clock_protocol_is_satisfied_by_the_test_double() -> None:
    """Keeps the double honest about the interface it stands in for."""
    assert isinstance(StepClock(), Clock)


# --------------------------------------------------------------------------- span shape
def test_span_carries_the_blueprint_fields(tracer: Tracer) -> None:
    with tracer.span(SpanKind.TOOL_CALL, "sec_filing_search", attrs={"tool": "sec"}) as span:
        span.tokens = SpanTokens.from_usage(TokenUsage(input_tokens=10, output_tokens=5))
    (recorded,) = tracer.spans
    payload = json.loads(recorded.to_line())
    assert payload["trace_id"] == "tr_test"
    assert payload["kind"] == "tool_call"
    assert payload["component"] == "test"
    assert payload["name"] == "sec_filing_search"
    assert payload["status"] == "ok"
    assert "ts_start" in payload
    assert "ts_end" in payload
    assert payload["attrs"]["tool"] == "sec"


def test_span_tokens_fold_reasoning_into_output() -> None:
    tokens = SpanTokens.from_usage(
        TokenUsage(input_tokens=10, output_tokens=5, reasoning_tokens=89), model="gpt-oss-20b"
    )
    assert tokens.input == 10
    assert tokens.output == 94
    assert tokens.model == "gpt-oss-20b"


def test_span_records_latency_from_the_monotonic_clock(tracer: Tracer) -> None:
    with tracer.span(SpanKind.STEP, "step-1"):
        pass
    assert tracer.spans[0].latency_ms == 250


def test_span_error_field_serialises_as_class(tracer: Tracer) -> None:
    """Blueprint §12 names the field ``class``, which is a Python keyword."""
    with pytest.raises(LLMRateLimitError), tracer.span(SpanKind.TOOL_CALL, "groq"):
        raise LLMRateLimitError("quota gone", provider="groq")
    payload = json.loads(tracer.spans[0].to_line())
    assert payload["status"] == "error"
    assert payload["error"]["class"] == "LLMRateLimitError"
    assert "quota gone" in payload["error"]["message_redacted"]


def test_failing_span_still_closes_and_is_exported(tracer: Tracer) -> None:
    """A trace that drops its failures is useless as AB-2 evidence."""
    with pytest.raises(ValueError, match="boom"), tracer.span(SpanKind.THOUGHT, "t"):
        raise ValueError("boom")
    assert len(tracer.spans) == 1
    assert tracer.spans[0].status is SpanStatus.ERROR
    assert tracer.spans[0].ts_end is not None


def test_record_error_marks_a_handled_failure(tracer: Tracer) -> None:
    with tracer.span(SpanKind.TOOL_CALL, "fmp") as span:
        tracer.record_error(span, LLMRateLimitError("429", provider="groq"))
    assert tracer.spans[0].status is SpanStatus.ERROR
    assert tracer.spans[0].error is not None


# --------------------------------------------------------------------------- parent linkage
def test_root_span_has_no_parent(tracer: Tracer) -> None:
    with tracer.span(SpanKind.QUERY, "root"):
        pass
    assert tracer.spans[0].parent_id is None


def test_nested_span_links_to_its_parent(tracer: Tracer) -> None:
    with tracer.span(SpanKind.STEP, "outer") as outer:
        with tracer.span(SpanKind.TOOL_CALL, "inner") as inner:
            inner_id = inner.span_id
        outer_id = outer.span_id
    by_id = {span.span_id: span for span in tracer.spans}
    assert by_id[inner_id].parent_id == outer_id


def test_context_is_restored_after_a_span_closes(tracer: Tracer) -> None:
    assert current_span_id() is None
    with tracer.span(SpanKind.STEP, "outer") as outer:
        assert current_span_id() == outer.span_id
        assert current_trace_id() == "tr_test"
        with tracer.span(SpanKind.THOUGHT, "inner"):
            pass
        assert current_span_id() == outer.span_id, "the child must not leak its id upward"
    assert current_span_id() is None
    assert current_trace_id() is None


def test_context_is_restored_even_when_a_span_raises(tracer: Tracer) -> None:
    with pytest.raises(ValueError, match="x"), tracer.span(SpanKind.STEP, "s"):
        raise ValueError("x")
    assert current_span_id() is None


def test_sibling_spans_share_a_parent(tracer: Tracer) -> None:
    with tracer.span(SpanKind.STEP, "outer") as outer:
        with tracer.span(SpanKind.TOOL_CALL, "a"):
            pass
        with tracer.span(SpanKind.TOOL_CALL, "b"):
            pass
    children = [span for span in tracer.spans if span.name in {"a", "b"}]
    assert {span.parent_id for span in children} == {outer.span_id}


async def test_parent_child_integrity_under_asyncio_gather(tracer: Tracer) -> None:
    """The reason contextvars are used rather than a module-level current span."""

    async def branch(label: str) -> str:
        with tracer.span(SpanKind.TOOL_CALL, label) as span:
            await asyncio.sleep(0)
            with tracer.span(SpanKind.ATTEMPT, f"{label}-attempt") as attempt:
                await asyncio.sleep(0)
                assert attempt.parent_id == span.span_id
            return span.span_id

    with tracer.span(SpanKind.STEP, "fanout") as root:
        branch_ids = await asyncio.gather(*(branch(f"tool-{index}") for index in range(5)))

    by_id = {span.span_id: span for span in tracer.spans}
    # Every branch hangs off the root, not off a sibling.
    assert {by_id[span_id].parent_id for span_id in branch_ids} == {root.span_id}
    # Every attempt hangs off its own branch.
    for span in tracer.spans:
        if span.kind is SpanKind.ATTEMPT:
            expected = span.name.removesuffix("-attempt")
            assert by_id[span.parent_id or ""].name == expected


async def test_concurrent_branches_do_not_share_span_ids(tracer: Tracer) -> None:
    async def branch(index: int) -> str:
        with tracer.span(SpanKind.TOOL_CALL, f"t{index}") as span:
            await asyncio.sleep(0)
            return span.span_id

    ids = await asyncio.gather(*(branch(index) for index in range(10)))
    assert len(set(ids)) == 10


async def test_a_failing_branch_does_not_corrupt_its_siblings(tracer: Tracer) -> None:
    async def ok_branch() -> None:
        with tracer.span(SpanKind.TOOL_CALL, "ok"):
            await asyncio.sleep(0)

    async def failing_branch() -> None:
        with tracer.span(SpanKind.TOOL_CALL, "bad"):
            await asyncio.sleep(0)
            raise RuntimeError("provider down")

    with tracer.span(SpanKind.STEP, "fanout") as root:
        results = await asyncio.gather(ok_branch(), failing_branch(), return_exceptions=True)

    assert isinstance(results[1], RuntimeError)
    by_name = {span.name: span for span in tracer.spans}
    assert by_name["ok"].status is SpanStatus.OK
    assert by_name["bad"].status is SpanStatus.ERROR
    assert by_name["ok"].parent_id == root.span_id
    assert by_name["bad"].parent_id == root.span_id


# --------------------------------------------------------------------------- redaction
def test_span_attributes_are_redacted_on_entry(tracer: Tracer) -> None:
    register_secret(CANARY)
    with tracer.span(SpanKind.TOOL_CALL, "fmp", attrs={"args": {"apikey": CANARY}}) as span:
        assert span.attrs["args"]["apikey"] == REDACTED
    assert CANARY not in tracer.spans[0].to_line()


def test_span_attributes_set_inside_the_block_are_redacted_on_close(tracer: Tracer) -> None:
    """A caller that attaches a raw payload mid-span must not be able to leak it."""
    register_secret(CANARY)
    with tracer.span(SpanKind.TOOL_CALL, "fmp") as span:
        span.attrs = {"echo": {"url": f"https://x?apikey={CANARY}"}}
    assert CANARY not in tracer.spans[0].to_line()


def test_error_messages_are_redacted(tracer: Tracer) -> None:
    register_secret(CANARY)
    with pytest.raises(RuntimeError), tracer.span(SpanKind.TOOL_CALL, "fmp"):
        raise RuntimeError(f"rejected key {CANARY}")
    assert CANARY not in tracer.spans[0].to_line()


# --------------------------------------------------------------------------- JSONL export
def test_jsonl_round_trip(tmp_path: Path, tracer: Tracer) -> None:
    exporter = JsonlSpanExporter(tmp_path)
    exporting = Tracer(trace_id="tr_rt", exporter=exporter, clock=StepClock())
    with exporting.span(SpanKind.QUERY, "root", attrs={"query": "Profile Microsoft"}) as root:
        with exporting.span(SpanKind.TOOL_CALL, "sec_filing_search", attrs={"tier": 1}):
            pass
        root.attrs["entities"] = ["MSFT"]
    exporter.close()

    restored = exporter.read_trace("tr_rt")
    assert [span.name for span in restored] == ["sec_filing_search", "root"]
    original = {span.span_id: span for span in exporting.spans}
    for span in restored:
        source = original[span.span_id]
        assert span.kind is source.kind
        assert span.parent_id == source.parent_id
        assert span.attrs == source.attrs
        assert span.ts_start == source.ts_start
        assert span.latency_ms == source.latency_ms


def test_exporter_writes_one_file_per_trace(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path)
    for trace_id in ("tr_a", "tr_b"):
        with Tracer(trace_id=trace_id, exporter=exporter, clock=StepClock()).span(
            SpanKind.QUERY, "root"
        ):
            pass
    exporter.close()
    assert {path.name for path in tmp_path.glob("*.jsonl")} == {"tr_a.jsonl", "tr_b.jsonl"}


def test_exporter_appends_rather_than_truncating(tmp_path: Path) -> None:
    """A crashed run must leave the spans it had already completed."""
    for _ in range(2):
        exporter = JsonlSpanExporter(tmp_path)
        with Tracer(trace_id="tr_x", exporter=exporter, clock=StepClock()).span(SpanKind.STEP, "s"):
            pass
        exporter.close()
    assert len(JsonlSpanExporter(tmp_path).read_trace("tr_x")) == 2


def test_exporter_creates_its_directory(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "traces"
    exporter = JsonlSpanExporter(target)
    assert target.is_dir()
    assert exporter.path_for("tr_z") == target / "tr_z.jsonl"


async def test_concurrent_exports_produce_intact_lines(tmp_path: Path) -> None:
    """Spans close from several tasks; interleaved partial writes would corrupt the file."""
    exporter = JsonlSpanExporter(tmp_path)
    tracer = Tracer(trace_id="tr_c", exporter=exporter, clock=StepClock())

    async def branch(index: int) -> None:
        with tracer.span(SpanKind.TOOL_CALL, f"t{index}", attrs={"index": index}):
            await asyncio.sleep(0)

    await asyncio.gather(*(branch(index) for index in range(25)))
    exporter.close()
    spans = exporter.read_trace("tr_c")
    assert len(spans) == 25
    assert {span.attrs["index"] for span in spans} == set(range(25))


def test_malformed_trace_line_is_rejected() -> None:
    with pytest.raises(ValueError, match="not valid JSON"):
        Span.from_line("{not json")


def test_trace_line_missing_required_fields_is_rejected() -> None:
    with pytest.raises(ValueError, match="validation error"):
        Span.from_line(json.dumps({"trace_id": "t"}))


def test_tracer_context_manager_closes_the_exporter(tmp_path: Path) -> None:
    exporter = JsonlSpanExporter(tmp_path)
    with Tracer(trace_id="tr_cm", exporter=exporter, clock=StepClock()) as tracer:
        assert current_trace_id() == "tr_cm"
        with tracer.span(SpanKind.REPORT, "final"):
            pass
    assert current_trace_id() is None
    assert exporter.read_trace("tr_cm")[0].name == "final"


def test_spans_are_recorded_in_completion_order(tracer: Tracer) -> None:
    with tracer.span(SpanKind.STEP, "outer"), tracer.span(SpanKind.THOUGHT, "inner"):
        pass
    assert [span.name for span in tracer.spans] == ["inner", "outer"]
