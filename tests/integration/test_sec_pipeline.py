"""``sec_filing_search`` through the real registry and execution pipeline (P07 integration).

The unit and component tests exercise the tool; these exercise the tool *as the system will use it*:
registered against the shipped ``tools/manifest.yaml``, called through
:class:`~tools.executor.ToolExecutor` with the cache, the shared rate limiter and a tracer, over
recorded SEC traffic. They prove the pieces compose — in particular that a typed failure from the
tool arrives in the attempt record as the *right kind* of failure, which is what ERR-001 and the
fallback chain will route on.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest
import respx

from ara.cache import SqliteCache, cache_key
from ara.config import load_budgets_config, load_ttl_config
from ara.models.enums import AttemptOutcome, SpanKind, ToolStatus
from ara.ratelimit import ProviderRateLimiter
from ara.tracing import Tracer
from tests.component.sec_support import replay, sec_settings
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.executor import ToolExecutor
from tools.sec_client import EdgarClient
from tools.sec_edgar import SecFilingSearchTool
from tools.sec_models import SecFilingData
from tools.tool_registry import ToolRegistry

TSLA_ARGS: dict[str, Any] = {"ticker": "TSLA", "filing_type": "10-K", "section": "risk_factors"}
TICKERS = {"0": {"cik_str": 1318605, "ticker": "TSLA", "title": "Tesla, Inc."}}
SUBS_URL = "https://data.sec.gov/submissions/CIK0001318605.json"


@dataclass
class Rig:
    """A registry, executor and the pieces a test wants to inspect."""

    executor: ToolExecutor
    registry: ToolRegistry
    cache: SqliteCache
    tracer: Tracer
    sleeper: FakeSleeper
    clock: FakeClock


@asynccontextmanager
async def rig(clock: FakeClock, sleeper: FakeSleeper) -> AsyncIterator[Rig]:
    """Assemble the production wiring: one shared limiter, one cache, the shipped manifest."""
    limiter = ProviderRateLimiter(load_budgets_config(), clock=clock, sleeper=sleeper)
    with SqliteCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as cache:
        async with httpx.AsyncClient() as http:
            client = EdgarClient(
                sec_settings(), http=http, limiter=limiter, cache=cache, clock=clock
            )
            registry = ToolRegistry()
            registry.register(SecFilingSearchTool(client, clock=clock))
            tracer = Tracer(trace_id="tr_sec_test", clock=clock)
            executor = ToolExecutor(
                registry, cache=cache, limiter=limiter, tracer=tracer, clock=clock
            )
            yield Rig(executor, registry, cache, tracer, sleeper, clock)


# =========================================================================== registration
async def test_the_tool_resolves_its_profile_from_the_shipped_manifest(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with rig(fake_clock, fake_sleeper) as r:
        spec = r.registry.spec("sec_filing_search")
    assert spec.provider == "sec"
    assert spec.cache_class == "sec_filing"
    assert spec.timeout_s == 45.0
    assert spec.enabled is True
    assert spec.unlock_after_challenge is None, "T01 is available from the first challenge"
    assert spec.fallbacks == ("financial_data_api", "web_search", "vector_db_search")
    assert spec.cost_requests == 1


async def test_the_registry_publishes_the_tool_in_every_provider_envelope(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    async with rig(fake_clock, fake_sleeper) as r:
        tool = r.registry.get("sec_filing_search")
        schema = tool.published_schema()
    assert schema["additionalProperties"] is False
    assert "ticker" in schema["properties"]


def test_the_cache_ttl_for_filings_is_thirty_days() -> None:
    """Filings are immutable once accepted (Blueprint §6 T01 "30d")."""
    ttl = load_ttl_config()
    assert ttl.for_class("sec_filing") == 30 * 86400
    assert ttl.for_class("sec_company_tickers") == 7 * 86400
    assert ttl.for_class("sec_submissions_index") == 86400


# =========================================================================== the happy path
async def test_a_call_flows_through_validation_the_tool_the_cache_and_a_trace(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "TSLA"):
        async with rig(fake_clock, fake_sleeper) as r:
            result = await r.executor.execute("sec_filing_search", TSLA_ARGS)
    assert result.status is ToolStatus.OK
    assert result.cache_hit is False
    assert [a.outcome for a in result.attempts] == [AttemptOutcome.SUCCESS]
    data = SecFilingData.model_validate(result.data)
    assert data.filing.accession == "0001628280-26-003952"
    assert data.section is not None
    assert result.provenance, "a live result carries per-chunk provenance"

    (span,) = [s for s in r.tracer.spans if s.kind is SpanKind.TOOL_CALL]
    assert span.name == "sec_filing_search"
    assert span.attrs["provider"] == "sec"
    assert span.attrs["status"] == "ok"
    assert span.attrs["cache_class"] == "sec_filing"


async def test_an_identical_second_call_is_served_from_cache_with_no_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "TSLA") as played:
        async with rig(fake_clock, fake_sleeper) as r:
            first = await r.executor.execute("sec_filing_search", TSLA_ARGS)
            sent = len(played.requests)
            second = await r.executor.execute("sec_filing_search", TSLA_ARGS)
    assert second.cache_hit is True
    assert second.attempts == (), "a cache hit makes no attempts"
    assert len(played.requests) == sent, "and sends no request"
    assert second.data == first.data


async def test_a_cached_result_still_identifies_its_filing_and_its_age(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The cache stores the payload only, so the payload must carry what a citation needs."""
    with replay("registry", "TSLA"):
        async with rig(fake_clock, fake_sleeper) as r:
            await r.executor.execute("sec_filing_search", TSLA_ARGS)
            fake_clock.advance(86400)
            cached = await r.executor.execute("sec_filing_search", TSLA_ARGS)
    assert cached.cache_hit is True
    data = SecFilingData.model_validate(cached.data)
    assert data.filing.accession == "0001628280-26-003952"
    assert data.filing.url is not None
    assert data.filing.raw_sha256 is not None
    assert data.parser_version is not None
    assert data.retrieved_at == fake_clock.now() - timedelta(days=1)
    assert all(chunk.char_span[1] > chunk.char_span[0] for chunk in data.section.chunks)  # type: ignore[union-attr]


async def test_the_cache_entry_lives_for_thirty_days(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "TSLA"):
        async with rig(fake_clock, fake_sleeper) as r:
            await r.executor.execute("sec_filing_search", TSLA_ARGS)
            validated = r.registry.validate_args("sec_filing_search", TSLA_ARGS)
            key = cache_key("sec_filing_search", validated.model_dump(mode="json"))
            entry = r.cache.get(key)
    assert entry is not None
    assert entry.cache_class == "sec_filing"
    assert entry.expires_at is not None
    assert entry.expires_at - entry.stored_at == timedelta(days=30)


async def test_different_sections_of_one_filing_are_cached_separately(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "TSLA") as played:
        async with rig(fake_clock, fake_sleeper) as r:
            a = await r.executor.execute("sec_filing_search", TSLA_ARGS)
            b = await r.executor.execute("sec_filing_search", {**TSLA_ARGS, "section": "mdna"})
    assert a.cache_hit is False
    assert b.cache_hit is False
    assert a.data["section"]["key"] == "risk_factors"
    assert b.data["section"]["key"] == "mdna"
    assert len(played.requests) == 3, "the filing itself is downloaded once for both"


# =========================================================================== failures, classified
async def test_an_unknown_ticker_is_a_data_quality_failure_not_a_server_error(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """The distinction ERR-004 routes on: nothing is broken, the entity simply is not there."""
    with replay("registry") as played:
        async with rig(fake_clock, fake_sleeper) as r:
            result = await r.executor.execute(
                "sec_filing_search", {"ticker": "ZZZZ", "filing_type": "10-K"}
            )
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "ZZZZ" in result.error
    (attempt,) = result.attempts
    assert attempt.outcome is AttemptOutcome.DATA_QUALITY
    assert attempt.error_class == "quality"
    assert len(played.requests) == 1


async def test_a_missing_filing_is_a_data_quality_failure(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry", "AAPL"):
        async with rig(fake_clock, fake_sleeper) as r:
            result = await r.executor.execute(
                "sec_filing_search", {"ticker": "AAPL", "filing_type": "10-K", "year": 2030}
            )
    assert result.status is ToolStatus.ERROR
    assert result.attempts[0].outcome is AttemptOutcome.DATA_QUALITY
    assert result.attempts[0].error_class == "quality"


async def test_a_failed_call_is_not_cached(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry") as played:
        async with rig(fake_clock, fake_sleeper) as r:
            args = {"ticker": "ZZZZ", "filing_type": "10-K"}
            await r.executor.execute("sec_filing_search", args)
            again = await r.executor.execute("sec_filing_search", args)
    assert again.cache_hit is False
    assert again.status is ToolStatus.ERROR
    assert len(played.requests) == 1, (
        "the ticker map is memoised, so only the first call fetched it"
    )


async def test_malformed_arguments_fail_validation_before_any_request(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with replay("registry") as played:
        async with rig(fake_clock, fake_sleeper) as r:
            results = [
                await r.executor.execute("sec_filing_search", bad)
                for bad in (
                    {"ticker": "TSLA", "filing_type": "10-K/A"},
                    {"ticker": "TSLA"},
                    {"ticker": "TSLA", "filing_type": "10-K", "colour": "red"},
                )
            ]
    assert all(res.status is ToolStatus.ERROR for res in results)
    assert all(res.attempts[0].outcome is AttemptOutcome.MALFORMED for res in results)
    assert played.requests == []


@pytest.mark.parametrize(
    ("status", "body", "outcome", "error_class"),
    [
        (
            403,
            "Your Request Originates from an Undeclared Automated Tool",
            AttemptOutcome.AUTH_ERROR,
            "permanent",
        ),
        (403, "Request Rate Threshold Exceeded", AttemptOutcome.RATE_LIMITED, "transient"),
        (429, "", AttemptOutcome.RATE_LIMITED, "transient"),
        (503, "", AttemptOutcome.SERVER_ERROR, "transient"),
    ],
)
async def test_sec_failures_arrive_in_the_attempt_record_as_the_right_kind(
    fake_clock: FakeClock,
    fake_sleeper: FakeSleeper,
    status: int,
    body: str,
    outcome: AttemptOutcome,
    error_class: str,
) -> None:
    """End to end through the tool, the client and the executor: what ERR-001 will route on."""
    with respx.mock(assert_all_called=False) as router:
        router.get("https://www.sec.gov/files/company_tickers.json").mock(
            return_value=httpx.Response(200, json=TICKERS)
        )
        router.get(SUBS_URL).mock(return_value=httpx.Response(status, text=body))
        async with rig(fake_clock, fake_sleeper) as r:
            result = await r.executor.execute("sec_filing_search", TSLA_ARGS)
    assert result.status is ToolStatus.ERROR
    (attempt,) = result.attempts
    assert attempt.outcome is outcome
    assert attempt.error_class == error_class


async def test_a_timeout_in_the_tool_is_reported_as_a_timeout(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    with respx.mock(assert_all_called=False) as router:
        router.get("https://www.sec.gov/files/company_tickers.json").mock(
            return_value=httpx.Response(200, json=TICKERS)
        )
        router.get(SUBS_URL).mock(side_effect=httpx.ReadTimeout("slow"))
        async with rig(fake_clock, fake_sleeper) as r:
            result = await r.executor.execute("sec_filing_search", TSLA_ARGS)
    assert result.attempts[0].outcome is AttemptOutcome.TIMEOUT
    assert result.attempts[0].error_class == "transient"


# =========================================================================== rate sharing
async def test_the_executor_and_the_client_draw_on_one_bucket(
    fake_clock: FakeClock, fake_sleeper: FakeSleeper
) -> None:
    """Both charge the shared ``sec`` bucket, so the ceiling holds across logical *and* physical."""
    with replay("registry", "TSLA", "AAPL", clock=fake_clock) as played:
        async with rig(fake_clock, fake_sleeper) as r:
            await r.executor.execute("sec_filing_search", TSLA_ARGS)
            await r.executor.execute(
                "sec_filing_search", {"ticker": "AAPL", "filing_type": "10-K", "section": "mdna"}
            )
    # 2 logical permits + 5 physical (tickers, 2x index, 2x document) = 7 draws on a 5/s bucket.
    assert len(played.stamps) == 5
    assert fake_sleeper.total == pytest.approx(0.4)
