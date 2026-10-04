"""``financial_data_api`` through the real registry and execution pipeline (P08 integration).

Registered against the shipped ``tools/manifest.yaml`` and called through
:class:`~tools.executor.ToolExecutor` over recorded provider traffic. These prove three things the
unit tests cannot: that the cache lifetime is chosen *per call* by the tool (annual 30 d, quarterly
7 d) through the new ``cache_class_for`` hook, that metering stays with each provider rather than
the executor, and that a typed provider failure reaches the attempt record as the right *kind* of
failure - which is what ERR-001 and the P34 chain route on.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest

from ara.cache import cache_key
from ara.models.enums import AttemptOutcome, SpanKind, ToolStatus
from ara.tracing import Tracer
from tests.component.fin_support import Rig, make_rig, replay
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.executor import ToolExecutor
from tools.tool_registry import ToolRegistry

ANNUAL: dict[str, Any] = {
    "ticker": "MSFT",
    "statement_type": "income",
    "period": "annual",
    "years": 5,
}
QUARTERLY: dict[str, Any] = {**ANNUAL, "period": "quarterly", "years": 2}


def executor_for(rig: Rig) -> tuple[ToolExecutor, ToolRegistry, Tracer]:
    registry = ToolRegistry()
    registry.register(rig.tool)
    tracer = Tracer(trace_id="tr_fin_test", clock=rig.clock)
    executor = ToolExecutor(
        registry,
        cache=rig.cache,
        governor=rig.governor,
        limiter=rig.limiter,
        tracer=tracer,
        clock=rig.clock,
    )
    return executor, registry, tracer


def entry_for(rig: Rig, registry: ToolRegistry, args: dict[str, Any]) -> Any:
    validated = registry.validate_args("financial_data_api", args)
    return rig.cache.get(cache_key("financial_data_api", validated.model_dump(mode="json")))


# =========================================================================== registration
async def test_the_tool_resolves_its_profile_from_the_shipped_manifest(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with make_rig(fake_clock, fake_sleeper) as rig:
        _, registry, _ = executor_for(rig)
        spec = registry.spec("financial_data_api")
    assert spec.provider is None, "metering is per adapter, not at the executor"
    assert spec.cost_requests == 0
    assert spec.enabled is True
    assert spec.timeout_s == 30.0
    assert spec.fallbacks == ("sec_filing_search", "vector_db_search")
    assert spec.unlock_after_challenge is None


async def test_the_tool_is_published_in_every_provider_envelope(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with make_rig(fake_clock, fake_sleeper) as rig:
        _, registry, _ = executor_for(rig)
        schema = registry.get("financial_data_api").published_schema()
    assert schema["additionalProperties"] is False
    assert {"ticker", "statement_type", "period", "years", "providers"} <= set(schema["properties"])


# =========================================================================== caching per call
async def test_an_annual_statement_is_cached_for_thirty_days(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, registry, tracer = executor_for(rig)
            result = await executor.execute("financial_data_api", ANNUAL)
            entry = entry_for(rig, registry, ANNUAL)
    assert result.status is ToolStatus.OK
    assert entry is not None
    assert entry.cache_class == "financial_statement_annual"
    assert entry.expires_at - entry.stored_at == timedelta(days=30)
    (span,) = [s for s in tracer.spans if s.kind is SpanKind.TOOL_CALL]
    assert span.attrs["cache_class"] == "financial_statement_annual"


async def test_a_quarterly_statement_is_cached_for_seven_days(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__Q"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, registry, _ = executor_for(rig)
            await executor.execute("financial_data_api", QUARTERLY)
            entry = entry_for(rig, registry, QUARTERLY)
    assert entry.cache_class == "financial_statement_quarterly"
    assert entry.expires_at - entry.stored_at == timedelta(days=7)


async def test_an_explicit_cache_class_still_overrides_the_tools_choice(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, registry, _ = executor_for(rig)
            await executor.execute("financial_data_api", ANNUAL, cache_class="market_quote")
            entry = entry_for(rig, registry, ANNUAL)
    assert entry.cache_class == "market_quote"
    assert entry.expires_at - entry.stored_at == timedelta(days=1)


async def test_an_identical_second_call_is_served_from_cache_with_no_request_and_no_quota(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A") as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, _ = executor_for(rig)
            first = await executor.execute("financial_data_api", ANNUAL)
            sent = len(played.requests)
            used = rig.governor.store.used("fmp", "requests", "day")
            second = await executor.execute("financial_data_api", ANNUAL)
            assert rig.governor.store.used("fmp", "requests", "day") == used
    assert second.cache_hit is True
    assert second.attempts == ()
    assert len(played.requests) == sent
    assert second.data == first.data


async def test_a_cache_hit_keeps_what_a_citation_needs_in_its_payload(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The cache holds ``data`` only (TD-031), so provider, source field and URL must be in it."""
    with replay("fmp__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, _ = executor_for(rig)
            await executor.execute("financial_data_api", ANNUAL)
            cached = await executor.execute("financial_data_api", ANNUAL)
    assert cached.cache_hit is True
    assert cached.provenance == ()
    point = cached.data["datapoints"][0]
    assert point["provider"] == "fmp"
    assert point["source_field"]
    report = cached.data["providers"][0]
    assert report["url"].startswith("https://financialmodelingprep.com/")
    assert "apikey" not in report["url"]
    assert report["retrieved_at"]


# =========================================================================== metering
async def test_a_successful_fmp_call_is_billed_once_by_the_adapter_not_twice(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, _ = executor_for(rig)
            await executor.execute("financial_data_api", ANNUAL)
            assert rig.governor.store.used("fmp", "requests", "day") == 1


async def test_an_sec_only_call_neither_checks_nor_spends_fmps_allowance(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """With FMP *exhausted*, an XBRL-only call must still run: that is the whole point."""
    with replay("sec_xbrl__MSFT") as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            rig.governor.consume("fmp", requests=250)
            executor, _, _ = executor_for(rig)
            result = await executor.execute(
                "financial_data_api", {**ANNUAL, "providers": ["sec_xbrl"]}
            )
            assert rig.governor.store.used("fmp", "requests", "day") == 250
    assert result.status is ToolStatus.OK
    assert not any("financialmodelingprep" in str(r.url) for r in played.requests)


# =========================================================================== typed failures
async def test_a_spent_allowance_is_a_budget_skip_not_a_server_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """BudgetExceeded -> chain skip: the attempt record says BUDGET_EXHAUSTED / quota."""
    with replay("fmp__MSFT__income__A") as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            rig.governor.consume("fmp", requests=250)
            executor, _, _ = executor_for(rig)
            result = await executor.execute("financial_data_api", ANNUAL)
    assert result.status is ToolStatus.ERROR
    (attempt,) = result.attempts
    assert attempt.outcome is AttemptOutcome.BUDGET_EXHAUSTED
    assert attempt.error_class == "quota"
    assert played.requests == []


async def test_an_unknown_ticker_is_a_data_quality_failure(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__ZZZZ__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, _ = executor_for(rig)
            result = await executor.execute("financial_data_api", {**ANNUAL, "ticker": "ZZZZ"})
    (attempt,) = result.attempts
    assert attempt.outcome is AttemptOutcome.DATA_QUALITY
    assert attempt.error_class == "quality"
    assert result.error is not None
    assert "ZZZZ" in result.error


async def test_a_rejected_key_is_a_permanent_auth_failure(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__badkey__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, _ = executor_for(rig)
            result = await executor.execute("financial_data_api", ANNUAL)
    (attempt,) = result.attempts
    assert attempt.outcome is AttemptOutcome.AUTH_ERROR
    assert attempt.error_class == "permanent"


async def test_a_failed_call_is_not_cached(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__ZZZZ__income__A", "fmp__ZZZZ__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, registry, _ = executor_for(rig)
            args = {**ANNUAL, "ticker": "ZZZZ"}
            await executor.execute("financial_data_api", args)
            again = await executor.execute("financial_data_api", args)
            assert entry_for(rig, registry, args) is None
    assert again.cache_hit is False


async def test_malformed_arguments_fail_validation_before_any_request_or_charge(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A") as played:
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, _ = executor_for(rig)
            results = [
                await executor.execute("financial_data_api", bad)
                for bad in (
                    {**ANNUAL, "period": "monthly"},
                    {"ticker": "MSFT", "statement_type": "income"},
                    {**ANNUAL, "providers": ["bloomberg"]},
                )
            ]
            assert rig.governor.store.used("fmp", "requests", "day") == 0
    assert all(r.status is ToolStatus.ERROR for r in results)
    assert all(r.attempts[0].outcome is AttemptOutcome.MALFORMED for r in results)
    assert played.requests == []


@pytest.mark.parametrize("hit", [True, False])
async def test_the_trace_span_records_the_provider_independent_call(
    hit: bool, fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("fmp__MSFT__income__A"):
        async with make_rig(fake_clock, fake_sleeper) as rig:
            executor, _, tracer = executor_for(rig)
            await executor.execute("financial_data_api", ANNUAL)
            if hit:
                await executor.execute("financial_data_api", ANNUAL)
    spans = [s for s in tracer.spans if s.kind is SpanKind.TOOL_CALL]
    assert len(spans) == (2 if hit else 1)
    assert spans[0].attrs["provider"] is None
    assert spans[-1].attrs["cache_hit"] is hit
