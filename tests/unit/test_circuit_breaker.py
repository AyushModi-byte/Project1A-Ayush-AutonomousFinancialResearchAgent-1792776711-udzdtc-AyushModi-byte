"""The per-tool circuit breaker (P35; PRD §53; Blueprint §9; ERR-003)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from agent.breaker_config import BreakerSettings, load_breaker_config
from agent.circuit_breaker import CircuitBreakerRegistry
from ara.errors import ConfigError
from ara.models.enums import BreakerState, SpanKind, ToolStatus
from ara.tracing import Tracer
from graph.nodes_run import _publish_breakers
from tests.fixtures.tools import FakeClock
from tests.unit.exec_support import FailingStub, make_registry, reached, task_budget
from tools.executor import ToolExecutor

CLOSED, OPEN, HALF = BreakerState.CLOSED, BreakerState.OPEN, BreakerState.HALF_OPEN


def breaker(
    clock: FakeClock | None = None, *, path: Path | None = None, tracer: Tracer | None = None
) -> tuple[CircuitBreakerRegistry, FakeClock]:
    clock = clock or FakeClock()
    return CircuitBreakerRegistry(clock=clock, store_path=path, tracer=tracer), clock


def fail(b: CircuitBreakerRegistry, tool: str, times: int = 1) -> None:
    for _ in range(times):
        b.record_failure(tool)


def trip(b: CircuitBreakerRegistry, tool: str) -> None:
    fail(b, tool, 3)


# ---------------------------------------------------------------------------- configuration
def test_the_shipped_thresholds_are_the_specified_ones() -> None:
    d = load_breaker_config().defaults
    assert (d.consecutive_failures, d.window, d.failure_ratio, d.cooldown_s) == (3, 10, 0.5, 30.0)


def test_a_bad_file_is_a_config_error(tmp_path: Path) -> None:
    (tmp_path / "breaker.yaml").write_text("version: 1\ndefaults: {window: 1}\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_breaker_config(tmp_path)
    with pytest.raises(ConfigError, match="cannot read"):
        load_breaker_config(tmp_path / "nowhere")


def test_a_tool_override_replaces_only_the_fields_it_names() -> None:
    cfg = load_breaker_config().model_dump()
    cfg["overrides"] = {"web_search": {"cooldown_s": 5.0}}
    settings = BreakerSettings.model_validate(cfg)
    assert settings.for_tool("web_search").cooldown_s == 5.0
    assert settings.for_tool("web_search").consecutive_failures == 3
    assert settings.for_tool("other").cooldown_s == 30.0


# ---------------------------------------------------------------------------- closed -> open
def test_a_new_tool_is_closed_and_allowed() -> None:
    b, _ = breaker()
    assert b.state("t") is CLOSED
    assert b.allows("t")


def test_three_consecutive_failures_open_the_circuit_and_two_do_not() -> None:
    b, _ = breaker()
    fail(b, "t", 2)
    assert b.state("t") is CLOSED
    fail(b, "t")
    assert b.state("t") is OPEN
    assert not b.allows("t")


def test_a_success_resets_the_run_of_failures() -> None:
    b, _ = breaker()
    fail(b, "t", 2)
    b.record_success("t")
    fail(b, "t", 2)
    assert b.state("t") is CLOSED


def test_more_than_half_of_a_full_window_opens_it_but_not_before_the_window_is_full() -> None:
    b, _ = breaker()
    for ok in (False, True, False, True, False, True, False, True, False):  # 5 of 9 failed
        b.record_failure("t") if not ok else b.record_success("t")
    assert b.state("t") is CLOSED  # the window is not full yet
    b.record_failure("t")  # 6 of 10, never three in a row
    assert b.state("t") is OPEN
    assert "6 of the last 10" in b.transitions[-1].reason


def test_exactly_half_of_a_full_window_does_not_open_it() -> None:
    b, _ = breaker()
    for ok in (True, False) * 5:  # ends on a failure, so the ratio is judged at exactly 0.5
        b.record_failure("t") if not ok else b.record_success("t")
    assert b.state("t") is CLOSED


def test_the_window_forgets_old_outcomes() -> None:
    b, _ = breaker()
    for _ in range(2):
        fail(b, "t", 1)
        b.record_success("t")
    for _ in range(10):
        b.record_success("t")
    assert sum(b.snapshots()[0].recent) == 0


def test_tools_are_independent() -> None:
    b, _ = breaker()
    trip(b, "a")
    assert b.state("b") is CLOSED
    assert b.allows("b")


# ---------------------------------------------------------------------------- open -> half open
def test_an_open_circuit_refuses_until_the_cooldown_has_elapsed() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(29.9)
    assert not b.allows("t")
    clock.advance(0.2)
    assert b.allows("t")
    assert b.state("t") is HALF


def test_exactly_one_probe_is_granted_while_half_open() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)
    assert [b.allows("t") for _ in range(4)] == [True, False, False, False]


def test_reading_the_state_after_the_cooldown_does_not_consume_the_probe() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(31)
    assert b.state("t") is HALF
    assert b.state("t") is HALF
    assert b.allows("t")  # the read granted nothing
    assert not b.allows("t")


def test_a_successful_probe_closes_the_circuit_with_a_clean_history() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)
    assert b.allows("t")
    b.record_success("t")
    assert b.state("t") is CLOSED
    assert b.snapshots()[0].recent == ()
    fail(b, "t", 2)  # a fresh count: two failures are not three
    assert b.state("t") is CLOSED


def test_a_failed_probe_reopens_it_for_a_full_cooldown() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)
    assert b.allows("t")
    b.record_failure("t")
    assert b.state("t") is OPEN
    clock.advance(29)
    assert not b.allows("t")
    clock.advance(1.5)
    assert b.allows("t")


def test_a_probe_that_never_reports_is_abandoned_after_its_timeout() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)
    assert b.allows("t")  # the probe; its call is refused further down and never reports
    clock.advance(29)
    assert not b.allows("t")
    clock.advance(2)
    assert b.allows("t")  # another probe may go: the tool is not wedged


def test_a_late_result_while_open_changes_nothing() -> None:
    b, clock = breaker()
    trip(b, "t")
    b.record_success("t")
    assert b.state("t") is OPEN
    fail(b, "t", 5)
    clock.advance(30)
    assert b.allows("t")  # the late failures did not extend the cooldown


def test_every_transition_is_recorded_in_order_with_its_reason() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)
    b.allows("t")
    b.record_success("t")
    seen = [(t.from_state, t.to_state) for t in b.transitions]
    assert seen == [(CLOSED, OPEN), (OPEN, HALF), (HALF, CLOSED)]
    assert b.transitions[0].reason == "3 consecutive failures"


def test_a_transition_is_a_breaker_span() -> None:
    tracer = Tracer(trace_id="tr_b", clock=FakeClock())
    b, _ = breaker(tracer=tracer)
    trip(b, "t")
    (span,) = [s for s in tracer.spans if s.kind is SpanKind.BREAKER]
    assert span.attrs["to_state"] == "open"
    assert span.attrs["tool"] == "t"


# ---------------------------------------------------------------------------- concurrency
def test_threads_racing_for_the_probe_get_exactly_one() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)
    granted: list[bool] = []
    gate = threading.Barrier(16)

    def go() -> None:
        gate.wait()
        granted.append(b.allows("t"))

    threads = [threading.Thread(target=go) for _ in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert granted.count(True) == 1


def test_threads_recording_failures_open_it_once() -> None:
    b, _ = breaker()
    gate = threading.Barrier(12)

    def go() -> None:
        gate.wait()
        b.record_failure("t")

    threads = [threading.Thread(target=go) for _ in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert b.state("t") is OPEN
    assert len([x for x in b.transitions if x.to_state is OPEN]) == 1


async def test_tasks_racing_for_the_probe_get_exactly_one() -> None:
    b, clock = breaker()
    trip(b, "t")
    clock.advance(30)

    async def ask() -> bool:
        await asyncio.sleep(0)
        return b.allows("t")

    results = await asyncio.gather(*(ask() for _ in range(10)))
    assert results.count(True) == 1


# ---------------------------------------------------------------------------- cascade
def test_three_different_open_tools_are_a_cascade_and_two_are_not() -> None:
    b, _ = breaker()
    trip(b, "a")
    trip(b, "b")
    assert not b.cascade().active
    trip(b, "c")
    signal = b.cascade()
    assert signal.active
    assert signal.open_tools == ("a", "b", "c")
    assert "3 tools are failing at once" in signal.reason


def test_tools_waiting_for_their_probe_still_count_toward_the_cascade() -> None:
    b, clock = breaker()
    for tool in "abc":
        trip(b, tool)
    clock.advance(31)  # all three are half open: not yet shown to work again
    assert b.cascade().active


def test_a_tool_that_recovers_ends_the_cascade() -> None:
    b, clock = breaker()
    for tool in "abc":
        trip(b, tool)
    clock.advance(30)
    assert b.allows("a")
    b.record_success("a")
    assert not b.cascade().active


def test_the_states_map_is_what_the_planner_reads() -> None:
    b, _ = breaker()
    trip(b, "a")
    b.record_success("b")
    assert b.states() == {"a": OPEN, "b": CLOSED}


# ---------------------------------------------------------------------------- persistence
def test_state_survives_a_restart_with_the_remaining_cooldown(tmp_path: Path) -> None:
    path = tmp_path / "b.json"
    first, clock = breaker(path=path)
    trip(first, "t")
    clock.advance(10)
    again, _ = breaker(clock, path=path)
    assert again.state("t") is OPEN
    assert not again.allows("t")
    clock.advance(21)  # 31 s since it opened
    assert again.allows("t")


def test_a_restored_probe_in_flight_is_still_single(tmp_path: Path) -> None:
    path = tmp_path / "b.json"
    first, clock = breaker(path=path)
    trip(first, "t")
    clock.advance(30)
    assert first.allows("t")
    again, _ = breaker(clock, path=path)
    assert again.state("t") is HALF
    assert not again.allows("t")


def test_an_unreadable_state_file_is_ignored_not_fatal(tmp_path: Path) -> None:
    path = tmp_path / "b.json"
    path.write_text("{not json", encoding="utf-8")
    b, _ = breaker(path=path)
    assert b.states() == {}
    path.write_text('{"tools": [{"tool": "t", "state": "nonsense"}]}', encoding="utf-8")
    assert breaker(path=path)[0].states() == {}


def test_a_state_file_that_cannot_be_written_does_not_break_the_run(tmp_path: Path) -> None:
    b, _ = breaker(path=tmp_path)  # a directory: it cannot be replaced by a file
    trip(b, "t")
    assert b.state("t") is OPEN


# ---------------------------------------------------------------------------- the pipeline
def pipeline(clock: FakeClock, b: CircuitBreakerRegistry, *, calls: int = 20) -> Any:
    registry = make_registry(failing=("financial_data_api",), names=("financial_data_api",))
    budget = task_budget(calls=calls)
    return registry, budget, ToolExecutor(registry, task_budget=budget, breaker=b, clock=clock)


async def test_an_open_circuit_refuses_before_the_tool_the_budget_and_any_retry() -> None:
    b, clock = breaker()
    registry, budget, executor = pipeline(clock, b)
    for _ in range(3):
        await executor.execute("financial_data_api", {"message": "x"})
    assert reached(registry, "financial_data_api") == 3
    assert b.state("financial_data_api") is OPEN
    spent = budget.budgets.calls_remaining
    blocked = await executor.execute("financial_data_api", {"message": "x"})
    assert blocked.status is ToolStatus.ERROR
    assert blocked.attempts[0].error_kind == "circuit_open"
    assert reached(registry, "financial_data_api") == 3  # the tool was not reached
    assert budget.budgets.calls_remaining == spent  # no logical call was consumed
    assert len(blocked.attempts) == 1  # and no retry was attempted


async def test_after_the_cooldown_one_call_probes_the_tool() -> None:
    b, clock = breaker()
    registry, _, executor = pipeline(clock, b)
    for _ in range(3):
        await executor.execute("financial_data_api", {"message": "x"})
    clock.advance(30)
    await executor.execute("financial_data_api", {"message": "x"})
    assert reached(registry, "financial_data_api") == 4  # the probe went through
    assert b.state("financial_data_api") is OPEN  # and failed: open again
    assert isinstance(registry.tool("financial_data_api"), FailingStub)


async def test_only_kinds_the_policy_marks_count_toward_the_breaker() -> None:
    from ara.errors import ToolAuthError

    class Denied(FailingStub):
        async def run(self, args: Any) -> Any:
            self.attempts += 1
            raise ToolAuthError("denied", tool=self.name, status_code=401)

    tool = type("D", (Denied,), {"name": "financial_data_api", "cache_class": "calculation"})()
    registry = make_registry(names=(), extra=(tool,))
    b, clock = breaker()
    executor = ToolExecutor(registry, breaker=b, clock=clock)
    for _ in range(5):
        await executor.execute("financial_data_api", {"message": "x"})
    assert b.state("financial_data_api") is CLOSED  # an auth failure is not an outage


# ---------------------------------------------------------------------------- the graph
def _rt(b: CircuitBreakerRegistry | None) -> Any:
    marks: list[str] = []
    rt = SimpleNamespace(
        breaker=b, executor=SimpleNamespace(mark_degraded=lambda: marks.append("x"))
    )
    rt.marks = marks
    return rt


def test_the_circuit_states_are_published_to_the_state() -> None:
    b, _ = breaker()
    trip(b, "a")
    delta: dict[str, Any] = {}
    _publish_breakers(_rt(b), {}, delta)
    assert delta["circuit_state"] == {"a": OPEN}
    assert "degrade_reason" not in delta


def test_a_cascade_degrades_the_run_once_with_a_disclosure() -> None:
    b, _ = breaker()
    for tool in "abc":
        trip(b, tool)
    rt = _rt(b)
    delta: dict[str, Any] = {}
    _publish_breakers(rt, {}, delta)
    assert delta["degrade_reason"].startswith("circuit cascade:")
    assert len(delta["degradation_notes"]) == 1
    assert rt.marks == ["x"]
    again: dict[str, Any] = {}
    _publish_breakers(rt, {"degrade_reason": "earlier"}, again)
    assert "degrade_reason" not in again  # an earlier reason is kept, not overwritten


def test_a_run_without_a_breaker_publishes_nothing() -> None:
    delta: dict[str, Any] = {}
    _publish_breakers(_rt(None), {}, delta)
    assert delta == {}
