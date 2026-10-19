"""The error policy inside the tool pipeline, the step executor and the graph (P32)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel

from agent.error_handler import ErrorHandler
from ara.error_policy import ErrorKind, load_error_policy
from ara.errors import ToolAuthError, ToolExecutionError, ToolUnavailableError
from ara.ids import IdFactory
from ara.models.enums import ErrorClass, SpanKind, StepStatus, ToolStatus
from ara.models.evidence import ToolResult
from ara.resilience import AlwaysClosedBreaker
from ara.tracing import Tracer
from graph.nodes_run import executor as executor_node
from tests.unit.exec_support import FailingStub, build, call, finish, llm, make_registry
from tests.unit.plan_support import step
from tests.unit.query_support import FixedClock
from tools.executor import ToolExecutor, failure_result

STEP = step(
    "s1",
    ("financial_data_api", "sec_filing_search", "web_search"),
    objective="Retrieve the company revenue",
    subject_tickers=("MSFT",),
)


class AuthFailing(FailingStub):
    """Raises an auth error on every call."""

    async def run(self, args: BaseModel) -> ToolResult:
        self.attempts += 1
        raise ToolAuthError("key rejected", tool=self.name, status_code=401)


class OutageFailing(FailingStub):
    """Raises an outage on every call."""

    async def run(self, args: BaseModel) -> ToolResult:
        self.attempts += 1
        raise ToolUnavailableError("503", tool=self.name, status_code=503)


def registry_with(cls: type[FailingStub], name: str = "financial_data_api") -> Any:
    tool = type(
        f"F_{name}", (cls,), {"name": name, "cache_class": "calculation", "timeout_s": 5.0}
    )()
    return make_registry(names=("sec_filing_search",), extra=(tool,))


# ---------------------------------------------------------------------------- the tool pipeline
async def test_a_failed_attempt_carries_the_kind_the_policy_gave_it() -> None:
    runner = ToolExecutor(registry_with(AuthFailing), clock=FixedClock())
    result = await runner.execute("financial_data_api", {"message": "x"})
    attempt = result.attempts[0]
    assert result.status is ToolStatus.ERROR
    assert attempt.error_kind == "auth"
    assert attempt.error_class == "permanent"
    assert attempt.outcome.value == "auth_error"


async def test_the_breaker_counts_an_outage_but_not_an_auth_failure() -> None:
    breaker = AlwaysClosedBreaker()
    down = ToolExecutor(registry_with(OutageFailing), breaker=breaker, clock=FixedClock())
    await down.execute("financial_data_api", {"message": "x"})
    assert breaker.failures("financial_data_api") == 1
    denied = AlwaysClosedBreaker()
    refused = ToolExecutor(registry_with(AuthFailing), breaker=denied, clock=FixedClock())
    await refused.execute("financial_data_api", {"message": "x"})
    assert denied.failures("financial_data_api") == 0


async def test_the_call_span_names_the_kind_and_the_recovery_policy_reaches_for() -> None:
    tracer = Tracer(trace_id="tr_err", clock=FixedClock())
    runner = ToolExecutor(registry_with(OutageFailing), tracer=tracer, clock=FixedClock())
    await runner.execute("financial_data_api", {"message": "x"})
    (span,) = [s for s in tracer.spans if s.kind is SpanKind.TOOL_CALL]
    assert span.attrs["error_kind"] == "outage"
    assert span.attrs["recovery"] == "retry"


async def test_a_successful_call_has_no_error_attributes() -> None:
    tracer = Tracer(trace_id="tr_ok", clock=FixedClock())
    runner = ToolExecutor(make_registry(), tracer=tracer, clock=FixedClock())
    await runner.execute("web_search", {"message": "x"})
    (span,) = [s for s in tracer.spans if s.kind is SpanKind.TOOL_CALL]
    assert "error_kind" not in span.attrs


async def test_a_validation_failure_before_the_call_is_classified_malformed() -> None:
    runner = ToolExecutor(make_registry(), clock=FixedClock())
    result = await runner.execute("web_search", {"not_a_field": 1})
    assert result.attempts[0].error_kind == "malformed"


async def test_an_unregistered_exception_is_recorded_as_unknown_and_never_retryable() -> None:
    result = failure_result("t", RuntimeError("odd"), latency_ms=1)
    assert result.attempts[0].error_kind == "unknown"
    assert result.attempts[0].error_class == "permanent"


async def test_an_injected_policy_replaces_the_shipped_one() -> None:
    policy = load_error_policy()
    runner = ToolExecutor(registry_with(OutageFailing), errors=policy, clock=FixedClock())
    result = await runner.execute("financial_data_api", {"message": "x"})
    assert result.attempts[0].error_kind == ErrorKind.OUTAGE.value


# ---------------------------------------------------------------------------- the step executor
async def test_a_failure_followed_by_a_working_tool_is_recorded_as_recovered() -> None:
    reg = make_registry(failing=("financial_data_api",))
    model = llm(
        call("financial_data_api"),
        call("sec_filing_search", "10-K revenue"),
        finish("From the filing [E2]."),
    )
    run = await build(model, reg).run_step(STEP)
    assert run.status is StepStatus.DONE
    (record,) = run.errors
    assert record.tool == "financial_data_api"
    assert record.error_kind == "outage"
    assert record.error_class is ErrorClass.TRANSIENT
    assert record.recovered
    assert record.recovery_method == "alternative:sec_filing_search"
    assert record.disclosed  # an outage is always disclosed (Blueprint section 9)
    assert run.error is None


async def test_when_every_candidate_fails_each_error_is_unrecovered_and_the_step_error_stays() -> (
    None
):
    reg = make_registry(failing=("financial_data_api", "sec_filing_search", "web_search"))
    model = llm(call("financial_data_api"), call("sec_filing_search"), call("web_search"))
    run = await build(model, reg).run_step(STEP)
    assert len(run.errors) == 3
    assert all(not e.recovered and e.disclosed for e in run.errors)
    assert [e.tool for e in run.errors] == ["financial_data_api", "sec_filing_search", "web_search"]
    assert run.error is not None
    assert run.error.error_kind == "missing"


async def test_a_step_with_no_failure_has_no_errors() -> None:
    run = await build(llm(call("web_search"), finish("Found [E1].")), make_registry()).run_step(
        STEP
    )
    assert run.errors == ()


async def test_the_step_executor_uses_an_injected_handler() -> None:
    ids = IdFactory()
    handler = ErrorHandler(ids, FixedClock())
    reg = make_registry(failing=("financial_data_api",))
    model = llm(call("financial_data_api"), call("sec_filing_search"), finish("ok [E1]."))
    run = await build(model, reg, errors=handler).run_step(STEP)
    assert run.errors[0].error_id.startswith("err_")


async def test_a_model_outage_is_a_transient_step_error_with_the_outage_kind() -> None:
    from ara.errors import LLMUnavailableError

    model = llm(LLMUnavailableError("503", provider="p", model="m"))
    run = await build(model, make_registry()).run_step(STEP)
    assert run.error is not None
    assert run.error.error_class is ErrorClass.TRANSIENT
    assert run.error.error_kind == "outage"


# ---------------------------------------------------------------------------- the graph node
async def test_the_executor_node_puts_every_error_into_the_state() -> None:
    reg = make_registry(failing=("financial_data_api", "sec_filing_search", "web_search"))
    model = llm(call("financial_data_api"), call("sec_filing_search"), call("web_search"))
    run = await build(model, reg).run_step(STEP)
    rt = SimpleNamespace(
        breaker=None,
        executor=SimpleNamespace(run_step=_returns(run), mark_degraded=lambda: None),
    )
    state = {"plan": SimpleNamespace(steps=[STEP]), "current_step": "s1"}
    delta = await executor_node(rt)(state)  # type: ignore[arg-type]
    assert len(delta["errors"]) == 4  # three failed calls and the step's own failure
    assert {e.error_id for e in delta["errors"]} == {e.error_id for e in (*run.errors, run.error)}  # type: ignore[union-attr]


def _returns(run: Any) -> Any:
    async def run_step(step: Any, **_: Any) -> Any:
        return run

    return run_step


async def test_a_plain_tool_exception_class_is_still_retried_by_nobody_yet() -> None:
    """The retry policy is P33's: P32 only decides *eligibility*, and the default hook is inert."""
    reg = make_registry(failing=("web_search",))
    runner = ToolExecutor(reg, clock=FixedClock())
    result = await runner.execute("web_search", {"message": "x"})
    assert len(result.attempts) == 1
    assert isinstance(ToolExecutionError("x", tool="t"), Exception)


def test_the_run_summary_counts_errors_and_how_many_recovered() -> None:
    from agent.error_handler import ErrorHandler
    from graph.summary import render_summary

    h = ErrorHandler(IdFactory(), FixedClock())
    hurt = h.for_exception(ToolUnavailableError("503", tool="t"), component="tool_runner", tool="t")
    state: Any = {"query_raw": "q", "mode": "test", "errors": (hurt, h.recovered(hurt, "memory"))}
    assert "Errors: 2 recorded, 1 recovered" in render_summary(state)
    assert "Errors: 0 recorded, 0 recovered" in render_summary({"query_raw": "q", "mode": "test"})
