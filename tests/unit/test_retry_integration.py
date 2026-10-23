"""The retry policy inside the tool pipeline, the HTTP client and the LLM adapters (P33)."""

from __future__ import annotations

import random
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest
import respx
from pydantic import BaseModel, SecretStr

from agent.llm.gemini import GeminiClient
from agent.llm.groq import GroqClient
from ara.config import Settings
from ara.errors import (
    ConfigError,
    LLMRateLimitError,
    LLMUnavailableError,
    ToolAuthError,
    ToolUnavailableError,
)
from ara.http import build_async_client, request_timeouts
from ara.models.enums import AttemptOutcome, SpanKind, ToolStatus
from ara.models.evidence import ToolResult
from ara.resilience import NoRetryPolicy, RetryPolicy
from ara.retry import ExponentialBackoffRetry
from ara.tracing import Tracer
from graph.wiring import build_router
from tests.fixtures.tools import FailingTool, FakeClock, FakeSleeper, echo_class
from tests.unit.test_tool_executor_support import ARGS, Harness
from tools.executor import ToolExecutor
from tools.manifest import ManifestEntry, ToolManifest
from tools.tool_registry import ToolRegistry

KEY = SecretStr("test-key-not-real")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite:generateContent"
)


def real_policy(fraction: float = 0.0) -> Any:
    """A factory the harness calls with its own clock and sleeper, so the schedule is observable."""

    class Draw:
        def uniform(self, low: float, high: float) -> float:
            return low + (high - low) * fraction

    def make(clock: FakeClock, sleeper: FakeSleeper, tracer: Tracer | None) -> RetryPolicy:
        return ExponentialBackoffRetry(
            sleeper=sleeper,
            rng=Draw(),  # type: ignore[arg-type]
            clock=clock,
            tracer=tracer,
        )

    return make


def flaky_class(failures: int, exc: Exception, **meta: Any) -> Any:
    """An echo tool that raises ``exc`` for its first ``failures`` calls."""
    base = echo_class(**meta)

    class Flaky(base):  # type: ignore[valid-type, misc]
        def __init__(self) -> None:
            super().__init__()
            self.reached = 0

        async def run(self, args: BaseModel) -> ToolResult:
            self.reached += 1
            if self.reached <= failures:
                raise exc
            result: ToolResult = await super().run(args)
            return result

    return Flaky


# ---------------------------------------------------------------------------- the tool pipeline
async def test_a_transient_failure_is_retried_and_the_attempts_are_on_the_result() -> None:
    tool = flaky_class(2, ToolUnavailableError("503", tool="echo", status_code=503))()
    harness = Harness(tool, retry=real_policy(), task=True)
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.OK
        assert tool.reached == 3
        assert [a.outcome for a in result.attempts] == [
            AttemptOutcome.SERVER_ERROR,
            AttemptOutcome.SERVER_ERROR,
            AttemptOutcome.SUCCESS,
        ]
        assert [a.attempt for a in result.attempts] == [1, 2, 3]
        assert [a.delay_ms for a in result.attempts] == [0, 1000, 2000]
        assert harness.sleeper.calls() == (1.0, 2.0)
    finally:
        harness.close()


async def test_an_injected_fault_is_retried_like_a_real_one_and_never_reaches_the_tool() -> None:
    from agent.fault_injection import FaultConfig, FaultInjector, FaultKind, FaultRule

    rule = FaultRule(probability=1.0, kinds=(FaultKind.SERVER_ERROR,))
    gate = FaultInjector(config=FaultConfig(name="t", seed=1, tools={"echo": rule}))
    tool = flaky_class(0, ToolUnavailableError("503", tool="echo"))()
    harness = Harness(tool, retry=real_policy(), task=True, faults=gate)
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is not ToolStatus.OK
        assert tool.reached == 0  # every attempt was struck before the tool
        assert len(result.attempts) > 1
        assert gate.attempts == {"echo": len(result.attempts)}
        assert result.attempts[0].outcome is AttemptOutcome.SERVER_ERROR
        assert len(gate.injected) == len(result.attempts)
    finally:
        harness.close()


async def test_every_retry_spends_the_attempt_budget_but_not_the_logical_call_budget() -> None:
    tool = flaky_class(2, ToolUnavailableError("503", tool="echo"))()
    harness = Harness(tool, retry=real_policy(), task=True)
    try:
        await harness.executor.execute("echo", ARGS)
        assert harness.task is not None
        assert harness.task.budgets.logical_calls_used == 1
        assert harness.task.budgets.attempts_used == 3
    finally:
        harness.close()


async def test_every_physical_attempt_consumes_the_providers_allowance() -> None:
    tool = flaky_class(2, ToolUnavailableError("503", tool="echo"), provider="tavily")()
    harness = Harness(
        tool, entries={"echo": ManifestEntry(cost_credits=1)}, retry=real_policy(), task=True
    )
    try:
        await harness.executor.execute("echo", ARGS)
        assert harness.store.used("tavily", "credits", "month") == 3
        assert harness.store.used("tavily", "requests", "day") == 3
    finally:
        harness.close()


async def test_a_retry_whose_provider_quota_is_spent_is_not_made_and_not_charged() -> None:
    tool = flaky_class(9, ToolUnavailableError("503", tool="echo"), provider="tavily")()
    harness = Harness(
        tool, entries={"echo": ManifestEntry(cost_credits=600)}, retry=real_policy(), task=True
    )
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.ERROR
        assert tool.reached == 1  # the second attempt was refused before it reached the provider
        assert harness.store.used("tavily", "credits", "month") == 600
        assert result.attempts[-1].outcome is AttemptOutcome.BUDGET_EXHAUSTED
    finally:
        harness.close()


async def test_the_per_call_attempt_ceiling_ends_a_retry_loop_with_a_disclosed_error() -> None:
    tool = flaky_class(99, ToolUnavailableError("503", tool="echo"))()
    harness = Harness(tool, retry=real_policy(), task=True)  # the harness budget allows 3 per call
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert result.status is ToolStatus.ERROR
        assert tool.reached == 3
        assert len(result.attempts) == 3
        assert result.attempts[-1].error_kind == "outage"
        assert harness.task is not None
        assert harness.task.budgets.attempts_used == 3
    finally:
        harness.close()


async def test_a_non_transient_failure_makes_one_attempt_and_sleeps_not_at_all() -> None:
    tool = flaky_class(9, ToolAuthError("denied", tool="echo", status_code=401))()
    harness = Harness(tool, retry=real_policy(), task=True)
    try:
        result = await harness.executor.execute("echo", ARGS)
        assert tool.reached == 1
        assert len(result.attempts) == 1
        assert result.attempts[0].error_kind == "auth"
        assert harness.sleeper.calls() == ()
    finally:
        harness.close()


async def test_a_retried_failure_is_one_logical_call_to_the_breaker() -> None:
    from ara.resilience import AlwaysClosedBreaker
    from tests.unit.test_tool_executor_support import OpenBreaker  # noqa: F401  (documented below)

    breaker = AlwaysClosedBreaker()
    tool = flaky_class(99, ToolUnavailableError("503", tool="echo"))()
    harness = Harness(tool, retry=real_policy(), task=True, breaker=breaker)
    try:
        await harness.executor.execute("echo", ARGS)
        assert breaker.failures("echo") == 1  # per call, not per attempt (P35 may refine)
        assert breaker.successes("echo") == 0
    finally:
        harness.close()


async def test_a_validation_failure_is_not_retried_and_is_recorded_as_malformed() -> None:
    from tests.fixtures.tools import WrongOutputTool

    harness = Harness(WrongOutputTool(), retry=real_policy())
    try:
        result = await harness.executor.execute("wrong_output", ARGS)
        assert result.status is ToolStatus.ERROR
        assert [a.outcome for a in result.attempts] == [AttemptOutcome.MALFORMED]
        assert harness.sleeper.calls() == ()
    finally:
        harness.close()


async def test_a_timeout_is_retried_and_each_attempt_has_its_own_timeout() -> None:
    from tests.fixtures.tools import SlowTool

    tool = SlowTool()
    harness = Harness(tool, retry=real_policy(), task=True)
    try:
        result = await harness.executor.execute("slow", ARGS)
        assert result.status is ToolStatus.ERROR
        assert tool.started == 3
        assert [a.outcome for a in result.attempts] == [AttemptOutcome.TIMEOUT] * 3
    finally:
        harness.close()


async def test_attempt_spans_nest_inside_the_tool_call_span() -> None:
    tool = flaky_class(1, ToolUnavailableError("503", tool="echo"))()
    harness = Harness(tool, retry=real_policy(), with_tracer=True, task=True)
    try:
        await harness.executor.execute("echo", ARGS)
        assert harness.tracer is not None
        spans = harness.tracer.spans
        (call,) = [s for s in spans if s.kind is SpanKind.TOOL_CALL]
        attempts = [s for s in spans if s.kind is SpanKind.ATTEMPT]
        assert len(attempts) == 2
        assert {s.parent_id for s in attempts} == {call.span_id}
    finally:
        harness.close()


async def test_the_inert_default_still_makes_exactly_one_attempt() -> None:
    harness = Harness(FailingTool(), retry=NoRetryPolicy())
    try:
        result = await harness.executor.execute("always_fails", ARGS)
        assert len(result.attempts) == 1
        assert harness.sleeper.calls() == ()
    finally:
        harness.close()


# ------------------------------------------------------------------------ connect and read timeouts
def settings() -> Settings:
    return Settings(sec_contact_email="a@b.test", _env_file=None)  # type: ignore[call-arg]


@pytest.fixture
def mock_api() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as router:
        yield router


async def seen_timeouts(client: httpx.AsyncClient, router: respx.MockRouter) -> dict[str, Any]:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(request.extensions["timeout"])
        return httpx.Response(200, json={})

    router.get("https://example.test/x").mock(side_effect=handler)
    await client.get("https://example.test/x")
    return captured


async def test_requests_made_inside_the_context_carry_the_tools_connect_and_read_timeouts(
    mock_api: respx.MockRouter,
) -> None:
    async with build_async_client(settings=settings()) as client:
        with request_timeouts(2.0, 7.0):
            seen = await seen_timeouts(client, mock_api)
    assert seen["connect"] == 2.0
    assert seen["read"] == 7.0


async def test_requests_outside_the_context_keep_the_clients_own_timeouts(
    mock_api: respx.MockRouter,
) -> None:
    async with build_async_client(settings=settings(), timeout_s=30.0) as client:
        seen = await seen_timeouts(client, mock_api)
    assert seen["connect"] == 5.0
    assert seen["read"] == 30.0


async def test_the_context_is_restored_after_the_block_even_when_it_raises(
    mock_api: respx.MockRouter,
) -> None:
    async with build_async_client(settings=settings(), timeout_s=30.0) as client:
        with pytest.raises(RuntimeError), request_timeouts(1.0, 1.0):
            raise RuntimeError("boom")
        seen = await seen_timeouts(client, mock_api)
    assert seen["read"] == 30.0


def test_a_non_positive_timeout_is_refused() -> None:
    with pytest.raises(ConfigError, match="positive"), request_timeouts(0.0, 5.0):
        pass
    with pytest.raises(ConfigError, match="positive"), request_timeouts(1.0, -1.0):
        pass


async def test_the_executor_applies_the_tools_own_timeouts_to_its_http_calls(
    mock_api: respx.MockRouter,
) -> None:
    """A tool shares one HTTP client; the per-tool connect and read timeouts still reach it."""
    seen: dict[str, Any] = {}

    class HttpTool(echo_class(name="echo", timeout_s=9.0)):  # type: ignore[misc]
        def __init__(self, client: httpx.AsyncClient) -> None:
            super().__init__()
            self.client = client

        async def run(self, args: BaseModel) -> ToolResult:
            def handler(request: httpx.Request) -> httpx.Response:
                seen.update(request.extensions["timeout"])
                return httpx.Response(200, json={})

            mock_api.get("https://example.test/y").mock(side_effect=handler)
            await self.client.get("https://example.test/y")
            result: ToolResult = await super().run(args)
            return result

    async with build_async_client(settings=settings(), timeout_s=60.0) as client:
        harness = Harness(
            HttpTool(client),
            entries={"echo": ManifestEntry(connect_timeout_s=1.5, read_timeout_s=6.0)},
        )
        try:
            result = await harness.executor.execute("echo", ARGS)
            assert result.status is ToolStatus.OK
        finally:
            harness.close()
    assert seen["connect"] == 1.5
    assert seen["read"] == 6.0


async def test_a_tool_without_its_own_read_timeout_gets_the_whole_per_call_ceiling(
    mock_api: respx.MockRouter,
) -> None:
    seen: dict[str, Any] = {}

    class HttpTool(echo_class(name="echo", timeout_s=9.0)):  # type: ignore[misc]
        def __init__(self, client: httpx.AsyncClient) -> None:
            super().__init__()
            self.client = client

        async def run(self, args: BaseModel) -> ToolResult:
            def handler(request: httpx.Request) -> httpx.Response:
                seen.update(request.extensions["timeout"])
                return httpx.Response(200, json={})

            mock_api.get("https://example.test/z").mock(side_effect=handler)
            await self.client.get("https://example.test/z")
            result: ToolResult = await super().run(args)
            return result

    async with build_async_client(settings=settings()) as client:
        harness = Harness(HttpTool(client))
        try:
            await harness.executor.execute("echo", ARGS)
        finally:
            harness.close()
    assert seen["connect"] == 5.0
    assert seen["read"] == 9.0


def test_the_connect_timeout_never_exceeds_the_per_call_ceiling() -> None:
    registry = ToolRegistry(manifest=ToolManifest())
    registry.register(echo_class(name="echo", timeout_s=2.0)())
    spec = registry.spec("echo")
    assert spec.connect_timeout_s == 5.0  # clamped to the per-call ceiling at call time
    assert spec.timeout_s == 2.0


# ---------------------------------------------------------------------------- the LLM adapters
class SilentSleeper:
    def __init__(self) -> None:
        self.slept: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def llm_policy(sleeper: SilentSleeper) -> ExponentialBackoffRetry:
    return ExponentialBackoffRetry(sleeper=sleeper, rng=random.Random(1))  # noqa: S311


def groq_ok(text: str) -> dict[str, object]:
    return {
        "id": "x",
        "model": "openai/gpt-oss-120b",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": text}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


async def test_a_groq_rate_limit_is_retried_with_the_same_policy_and_honours_retry_after(
    mock_api: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    sleeper = SilentSleeper()
    route = mock_api.post(GROQ_URL).mock(
        side_effect=[
            httpx.Response(
                429, json={"error": {"message": "slow down"}}, headers={"retry-after": "4"}
            ),
            httpx.Response(200, json=groq_ok("done")),
        ]
    )
    client = GroqClient(api_key=KEY, http_client=http, retry_policy=llm_policy(sleeper))
    result = await client.generate("hi", model="openai/gpt-oss-120b")
    assert result.text == "done"
    assert route.call_count == 2
    assert len(sleeper.slept) == 1
    assert 4.0 <= sleeper.slept[0] <= 4.5


async def test_a_gemini_503_is_retried_then_succeeds(
    mock_api: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    sleeper = SilentSleeper()
    ok = {
        "candidates": [{"content": {"parts": [{"text": "ok"}], "role": "model"}}],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
    }
    route = mock_api.post(GEMINI_URL).mock(
        side_effect=[
            httpx.Response(503, json={"error": {"code": 503}}),
            httpx.Response(200, json=ok),
        ]
    )
    client = GeminiClient(api_key=KEY, http_client=http, retry_policy=llm_policy(sleeper))
    assert (await client.generate("hi", model="gemini-3.5-flash-lite")).text == "ok"
    assert route.call_count == 2
    assert len(sleeper.slept) == 1
    assert 1.0 <= sleeper.slept[0] <= 1.5


async def test_a_model_call_is_retried_at_most_twice_by_the_shipped_override(
    mock_api: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    sleeper = SilentSleeper()
    route = mock_api.post(GROQ_URL).respond(503, json={"error": {"message": "down"}})
    client = GroqClient(api_key=KEY, http_client=http, retry_policy=llm_policy(sleeper))
    with pytest.raises(LLMUnavailableError):
        await client.generate("hi", model="openai/gpt-oss-120b")
    assert route.call_count == 3  # the groq.* override: 2 retries
    assert len(sleeper.slept) == 2


async def test_an_auth_failure_is_not_retried_by_an_adapter(
    mock_api: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    sleeper = SilentSleeper()
    route = mock_api.post(GROQ_URL).respond(401, json={"error": {"message": "bad key"}})
    client = GroqClient(api_key=KEY, http_client=http, retry_policy=llm_policy(sleeper))
    with pytest.raises(Exception, match=r"rejected|bad key|401|credentials"):
        await client.generate("hi", model="openai/gpt-oss-120b")
    assert route.call_count == 1
    assert sleeper.slept == []


async def test_a_retry_after_beyond_the_ceiling_goes_straight_to_the_router_fallback(
    mock_api: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    sleeper = SilentSleeper()
    route = mock_api.post(GROQ_URL).respond(
        429, json={"error": {"message": "daily"}}, headers={"retry-after": "7200"}
    )
    client = GroqClient(api_key=KEY, http_client=http, retry_policy=llm_policy(sleeper))
    with pytest.raises(LLMRateLimitError) as caught:
        await client.generate("hi", model="openai/gpt-oss-120b")
    assert route.call_count == 1
    assert sleeper.slept == []
    assert "retry_stopped" in caught.value.context


def test_the_adapters_default_stays_single_attempt_unless_a_policy_is_injected(
    http: httpx.AsyncClient,
) -> None:
    client = GroqClient(api_key=KEY, http_client=http)
    assert isinstance(client._retry_policy, NoRetryPolicy)


def test_the_production_router_gives_every_adapter_the_real_policy(
    http: httpx.AsyncClient,
) -> None:
    router = build_router(
        Settings(groq_api_key=KEY, gemini_api_key=KEY, _env_file=None),  # type: ignore[call-arg]
        http,
    )
    adapters: dict[str, Any] = router._clients
    assert adapters
    assert all(isinstance(a._retry_policy, ExponentialBackoffRetry) for a in adapters.values())


def test_a_test_can_inject_its_own_policy_into_the_router(http: httpx.AsyncClient) -> None:
    mine = NoRetryPolicy()
    router = build_router(
        Settings(groq_api_key=KEY, _env_file=None),  # type: ignore[call-arg]
        http,
        retry=mine,
    )
    adapters: dict[str, Any] = router._clients
    assert all(a._retry_policy is mine for a in adapters.values())


async def test_a_retry_waits_for_a_limiter_permit_after_its_backoff() -> None:
    """The provider allows one request every ten seconds; a retry may not out-run that pacing."""
    from ara.config import BudgetsConfig, ProviderBudget
    from ara.ratelimit import ProviderRateLimiter

    clock = FakeClock()
    sleeper = FakeSleeper(clock)
    config = BudgetsConfig(
        verified_on="2026-10-01",
        providers={"slow": ProviderBudget(requests_per_minute=6, evidence="test")},
        logical_call_caps={"company_profile": 4},
        urgency_sla_seconds={"urgent": 3600},
    )
    registry = ToolRegistry(manifest=ToolManifest())
    registry.register(flaky_class(1, ToolUnavailableError("503", tool="echo"), provider="slow")())
    executor = ToolExecutor(
        registry,
        limiter=ProviderRateLimiter(config, clock=clock, sleeper=sleeper),
        retry=ExponentialBackoffRetry(sleeper=sleeper, rng=random.Random(3), clock=clock),  # noqa: S311
        clock=clock,
    )
    result = await executor.execute("echo", ARGS)
    assert result.status is ToolStatus.OK
    backoff, permit = sleeper.calls()
    assert 1.0 <= backoff <= 1.5  # the policy's own wait
    assert permit == pytest.approx(10.0 - backoff, abs=0.01)  # then the rest of the pacing interval
