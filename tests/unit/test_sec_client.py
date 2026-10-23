"""Tests for the EDGAR HTTP client (:mod:`tools.sec_client`).

This is where SEC-003 is proven rather than asserted. The three obligations — identify yourself,
stay under the published rate, classify failures precisely — each get tests that fail if the
behaviour is removed, and the User-Agent and rate tests are written against *every* request the
client makes, not one representative call.

The responses are synthetic because the failure modes cannot be recorded without misbehaving
towards SEC: a request with no User-Agent, or one over the rate, is exactly what the client exists
to prevent. The *successful* paths are covered against real recordings in
``tests/component/test_sec_tool.py``. The 403 body wording matched below is taken from SEC's
published behaviour and has **not** been observed live (TD-030); the status-code mapping, which does
not depend on the wording, is the load-bearing part.
"""

from __future__ import annotations

from datetime import date
from itertools import pairwise

import httpx
import pytest
import respx

from ara.config import load_budgets_config
from ara.errors import (
    ConfigError,
    FilingNotFoundError,
    SchemaValidationError,
    ToolAuthError,
    ToolError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.models.enums import ErrorClass
from ara.ratelimit import ProviderRateLimiter
from tests.component.sec_support import CONTACT, sec_settings
from tests.fixtures.tools import FakeClock, FakeSleeper
from tests.unit.test_sec_client_support import (
    DOC_URL,
    RATE_BODY,
    TICKERS,
    UA_BODY,
    broken_cache,  # noqa: F401
    budgets,
    cache,  # noqa: F401
    clock,  # noqa: F401
    limiter,  # noqa: F401
    make,
    router,  # noqa: F401
    sleeper,  # noqa: F401
)
from tools.sec_client import (
    SEC_DEFAULT_RPS,
    SEC_PUBLISHED_RPS,
    EdgarClient,
)
from tools.sec_index import FilingRecord


# =========================================================================== SEC-003: User-Agent
async def test_every_request_carries_the_descriptive_user_agent(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """Not one representative call: every endpoint the client touches."""
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if "company_tickers" in str(request.url):
            return httpx.Response(200, json=TICKERS)
        if "/submissions/" in str(request.url):
            return httpx.Response(200, json={"name": "Apple", "filings": {"recent": {}}})
        if "companyfacts" in str(request.url) or "companyconcept" in str(request.url):
            return httpx.Response(200, json={"facts": {}})
        return httpx.Response(200, content=b"<html>ok</html>")

    router.route().mock(side_effect=record)
    async with make(clock, limiter) as client:
        await client.resolve_ticker("AAPL")
        await client.submissions("320193")
        await client.fetch_filing(
            "320193",
            FilingRecord(
                accession="0000320193-25-000079",
                form="10-K",
                filing_date=date(2025, 10, 31),
                primary_document="aapl-20250927.htm",
            ),
        )
        await client.company_facts("320193")
        await client.company_concept("320193", "Revenues")

    assert len(seen) == 5
    for request in seen:
        agent = request.headers["user-agent"]
        assert CONTACT in agent, f"{request.url} went out without the contact address"
        assert agent == client.user_agent
        assert "gzip" in request.headers["accept-encoding"]


async def test_an_injected_client_with_its_own_user_agent_cannot_override_ours(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """The failure this prevents: an undeclared request from a carelessly built client."""
    seen: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, json=TICKERS)

    router.route().mock(side_effect=record)
    async with httpx.AsyncClient(headers={"User-Agent": "python-httpx/anonymous"}) as http:
        client = EdgarClient(sec_settings(), http=http, limiter=limiter, clock=clock)
        await client.resolve_ticker("AAPL")
    assert seen == [client.user_agent]
    assert "anonymous" not in seen[0]


async def test_no_request_is_made_without_a_contact_address(router: respx.MockRouter) -> None:
    """Construction fails first, so there is no code path that sends an undeclared request."""
    route = router.route().mock(return_value=httpx.Response(200, json=TICKERS))
    with pytest.raises(ConfigError, match="SEC_CONTACT_EMAIL"):
        EdgarClient(sec_settings(sec_contact_email=None))
    assert route.call_count == 0


async def test_a_client_it_builds_itself_is_also_identified_and_is_closed(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    seen: list[str] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, json=TICKERS)

    router.route().mock(side_effect=record)
    client = EdgarClient(sec_settings(), limiter=limiter, clock=clock)
    await client.resolve_ticker("AAPL")
    await client.aclose()
    assert seen == [client.user_agent]
    assert CONTACT in seen[0]
    await client.aclose()  # idempotent


async def test_an_injected_client_is_not_closed_by_aclose(
    clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    async with httpx.AsyncClient() as http:
        client = EdgarClient(sec_settings(), http=http, limiter=limiter, clock=clock)
        await client.aclose()
        assert not http.is_closed, "the caller owns an injected client"


# =========================================================================== SEC-003: rate
def test_a_rate_above_secs_published_ceiling_is_refused(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    """Editing budgets.yaml to 12 req/s must not be able to get the IP blocked."""
    fast = ProviderRateLimiter(budgets(SEC_PUBLISHED_RPS + 2), clock=clock, sleeper=sleeper)
    with pytest.raises(ConfigError, match="published ceiling"):
        EdgarClient(sec_settings(), limiter=fast, clock=clock)


def test_a_rate_exactly_at_the_ceiling_is_allowed(clock: FakeClock, sleeper: FakeSleeper) -> None:
    EdgarClient(
        sec_settings(),
        limiter=ProviderRateLimiter(budgets(SEC_PUBLISHED_RPS), clock=clock, sleeper=sleeper),
        clock=clock,
    )


def test_the_shipped_configuration_is_within_the_ceiling(
    clock: FakeClock, sleeper: FakeSleeper
) -> None:
    """The real ``config/budgets.yaml``, not a test double."""
    real = ProviderRateLimiter(load_budgets_config(), clock=clock, sleeper=sleeper)
    bucket = real.bucket("sec")
    assert bucket is not None
    assert bucket.rate_per_second <= SEC_PUBLISHED_RPS
    EdgarClient(sec_settings(), limiter=real, clock=clock)


async def test_requests_are_paced_at_the_configured_rate(
    router: respx.MockRouter, clock: FakeClock, sleeper: FakeSleeper, limiter: ProviderRateLimiter
) -> None:
    """Twelve requests at 5/s with a one-second burst: five free, then one every 0.2 s."""
    stamps: list[float] = []

    def record(request: httpx.Request) -> httpx.Response:
        stamps.append(clock.monotonic())
        return httpx.Response(200, json={})

    router.route().mock(side_effect=record)
    async with make(clock, limiter) as client:
        for _ in range(12):
            await client.get_json("https://data.sec.gov/anything.json")
    assert len(stamps) == 12
    assert sleeper.total == pytest.approx(1.4)
    # The published ceiling must hold in every sliding one-second window, not just on average.
    for start in stamps:
        in_window = [s for s in stamps if start <= s < start + 1.0]
        assert len(in_window) <= SEC_PUBLISHED_RPS
    # And the steady state is the configured rate: gaps after the burst are 0.2 s.
    gaps = [b - a for a, b in pairwise(stamps[5:])]
    assert all(gap == pytest.approx(0.2) for gap in gaps)


async def test_a_client_with_no_limiter_paces_itself_instead_of_going_out_unpaced(
    router: respx.MockRouter, clock: FakeClock, sleeper: FakeSleeper
) -> None:
    router.route().mock(return_value=httpx.Response(200, json={}))
    async with httpx.AsyncClient() as http:
        client = EdgarClient(sec_settings(), http=http, limiter=None, clock=clock, sleeper=sleeper)
        for _ in range(int(SEC_DEFAULT_RPS) + 3):
            await client.get_json("https://data.sec.gov/x.json")
    assert sleeper.total > 0, "requests beyond the burst must have waited"


async def test_a_limiter_that_does_not_pace_sec_is_replaced_by_the_clients_own(
    router: respx.MockRouter, clock: FakeClock, sleeper: FakeSleeper
) -> None:
    unpaced = ProviderRateLimiter(budgets(None), clock=clock, sleeper=sleeper)
    router.route().mock(return_value=httpx.Response(200, json={}))
    async with httpx.AsyncClient() as http:
        client = EdgarClient(
            sec_settings(), http=http, limiter=unpaced, clock=clock, sleeper=sleeper
        )
        for _ in range(int(SEC_DEFAULT_RPS) + 2):
            await client.get_json("https://data.sec.gov/x.json")
    assert sleeper.total > 0


async def test_the_document_download_is_paced_like_any_other_request(
    router: respx.MockRouter, clock: FakeClock, sleeper: FakeSleeper, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(return_value=httpx.Response(200, content=b"<html>x</html>"))
    async with make(clock, limiter) as client:
        for _ in range(7):
            await client.get_document(DOC_URL)
    assert sleeper.total == pytest.approx(0.4)


@pytest.mark.parametrize("path", ["json", "document"])
@pytest.mark.parametrize(
    ("status", "body", "headers", "error", "transient"),
    [
        (403, UA_BODY, {}, ToolAuthError, False),
        (403, "", {}, ToolAuthError, False),
        (401, "", {}, ToolAuthError, False),
        (403, RATE_BODY, {}, ToolRateLimitError, True),
        (429, "", {"retry-after": "7"}, ToolRateLimitError, True),
        (500, "", {}, ToolUnavailableError, True),
        (502, "", {}, ToolUnavailableError, True),
        (503, "", {"retry-after": "30"}, ToolUnavailableError, True),
        (404, "", {}, FilingNotFoundError, False),
        (418, "", {}, ToolError, False),
    ],
)
async def test_each_status_maps_to_its_own_typed_error(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    path: str,
    status: int,
    body: str,
    headers: dict[str, str],
    error: type[ToolError],
    transient: bool,
) -> None:
    router.route().mock(return_value=httpx.Response(status, text=body, headers=headers))
    async with make(clock, limiter) as client:
        call = (
            client.get_json("https://data.sec.gov/x.json")
            if path == "json"
            else client.get_document(DOC_URL)
        )
        with pytest.raises(error) as caught:
            await call
    assert type(caught.value) is error, "the most specific class, not a base"
    assert caught.value.status_code == status
    assert caught.value.transient is transient


async def test_a_403_for_a_missing_user_agent_and_one_for_rate_are_told_apart(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """Same status, opposite remedies: configuration versus back off."""
    router.route().mock(
        side_effect=[httpx.Response(403, text=UA_BODY), httpx.Response(403, text=RATE_BODY)]
    )
    async with make(clock, limiter) as client:
        with pytest.raises(ToolAuthError, match="SEC_CONTACT_EMAIL"):
            await client.get_json("https://data.sec.gov/x.json")
        with pytest.raises(ToolRateLimitError):
            await client.get_json("https://data.sec.gov/x.json")


async def test_a_429_carries_the_retry_after_hint(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(return_value=httpx.Response(429, headers={"retry-after": "7"}))
    async with make(clock, limiter) as client:
        with pytest.raises(ToolRateLimitError) as caught:
            await client.get_json("https://data.sec.gov/x.json")
    assert caught.value.retry_after_s == 7.0


@pytest.mark.parametrize("header", [None, "soon", "Wed, 21 Oct 2026 07:28:00 GMT"])
async def test_an_unusable_retry_after_is_ignored(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter, header: str | None
) -> None:
    headers = {} if header is None else {"retry-after": header}
    router.route().mock(return_value=httpx.Response(429, headers=headers))
    async with make(clock, limiter) as client:
        with pytest.raises(ToolRateLimitError) as caught:
            await client.get_json("https://data.sec.gov/x.json")
    assert caught.value.retry_after_s is None


async def test_the_error_classes_are_the_ones_the_retry_policy_acts_on(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(
        side_effect=[httpx.Response(429), httpx.Response(403, text=UA_BODY), httpx.Response(404)]
    )
    async with make(clock, limiter) as client:
        classes = []
        for _ in range(3):
            with pytest.raises(ToolError) as caught:
                await client.get_json("https://data.sec.gov/x.json")
            classes.append(caught.value.error_class)
    assert classes == [ErrorClass.TRANSIENT, ErrorClass.PERMANENT, ErrorClass.QUALITY]


@pytest.mark.parametrize("path", ["json", "document"])
async def test_a_timeout_is_a_transient_tool_timeout(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter, path: str
) -> None:
    router.route().mock(side_effect=httpx.ReadTimeout("slow"))
    async with make(clock, limiter) as client:
        with pytest.raises(ToolTimeoutError) as caught:
            await (
                client.get_json("https://data.sec.gov/x.json")
                if path == "json"
                else client.get_document(DOC_URL)
            )
    assert caught.value.transient


@pytest.mark.parametrize("path", ["json", "document"])
async def test_a_connection_failure_is_a_transient_unavailable_error(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter, path: str
) -> None:
    router.route().mock(side_effect=httpx.ConnectError("refused"))
    async with make(clock, limiter) as client:
        with pytest.raises(ToolUnavailableError) as caught:
            await (
                client.get_json("https://data.sec.gov/x.json")
                if path == "json"
                else client.get_document(DOC_URL)
            )
    assert caught.value.transient


async def test_a_200_with_a_non_json_body_is_a_schema_error(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(return_value=httpx.Response(200, text="<html>maintenance</html>"))
    async with make(clock, limiter) as client:
        with pytest.raises(SchemaValidationError, match="non-JSON"):
            await client.get_json("https://data.sec.gov/x.json")


async def test_error_messages_do_not_leak_the_query_string(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(return_value=httpx.Response(500))
    async with make(clock, limiter) as client:
        with pytest.raises(ToolUnavailableError) as caught:
            await client.get_json("https://data.sec.gov/x.json?token=hunter2")
    assert "hunter2" not in str(caught.value)
