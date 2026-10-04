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

import gzip
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import date
from itertools import pairwise
from typing import Any

import httpx
import pytest
import respx

from ara.cache import SqliteCache
from ara.config import BudgetsConfig, ProviderBudget, load_budgets_config, load_ttl_config
from ara.errors import (
    CacheError,
    ConfigError,
    DataQualityError,
    EntityNotFoundError,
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
from tools.sec_client import (
    MAX_DOCUMENT_BYTES,
    SEC_DEFAULT_RPS,
    SEC_PUBLISHED_RPS,
    EdgarClient,
)
from tools.sec_index import FilingRecord

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBS_URL = "https://data.sec.gov/submissions/CIK0000320193.json"
DOC_URL = "https://www.sec.gov/Archives/edgar/data/320193/000032019325000079/aapl-20250927.htm"
TICKERS = {
    "0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
    "1": {"cik_str": 1067983, "ticker": "BRK-B", "title": "BERKSHIRE HATHAWAY INC"},
}


def budgets(sec_rps: float | None = 5.0) -> BudgetsConfig:
    """The shipped budgets file with its providers replaced, so everything else stays valid.

    ``sec_rps=None`` leaves ``sec`` out entirely, which models a limiter that does not pace SEC.
    """
    providers: dict[str, ProviderBudget] = {}
    if sec_rps is not None:
        providers["sec"] = ProviderBudget(requests_per_second=sec_rps, evidence="test")
    return load_budgets_config().model_copy(update={"providers": providers})


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def sleeper(clock: FakeClock) -> FakeSleeper:
    return FakeSleeper(clock)


@pytest.fixture
def limiter(clock: FakeClock, sleeper: FakeSleeper) -> ProviderRateLimiter:
    return ProviderRateLimiter(budgets(5.0), clock=clock, sleeper=sleeper)


@pytest.fixture
def cache(clock: FakeClock) -> Iterator[SqliteCache]:
    """An in-memory cache using the shipped TTL file, closed afterwards."""
    with SqliteCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as store:
        yield store


@pytest.fixture
def router() -> Iterator[respx.MockRouter]:
    with respx.mock(assert_all_called=False) as mock:
        yield mock


@asynccontextmanager
async def make(
    clock: FakeClock, limiter: ProviderRateLimiter | None, **kwargs: Any
) -> AsyncIterator[EdgarClient]:
    """Build a client over a plain injected :class:`httpx.AsyncClient`.

    The httpx client deliberately carries no ``User-Agent`` of ours, to prove the EDGAR client
    supplies it per request rather than trusting its caller's client.
    """
    settings = kwargs.pop("settings", None) or sec_settings()
    async with httpx.AsyncClient() as http:
        yield EdgarClient(settings, http=http, limiter=limiter, clock=clock, **kwargs)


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


# =========================================================================== error classification
RATE_BODY = "Your Request Rate Threshold Exceeded: please slow down."
UA_BODY = "Your Request Originates from an Undeclared Automated Tool"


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


# =========================================================================== documents
async def test_a_document_declared_larger_than_the_cap_is_refused_without_downloading_it(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(
        return_value=httpx.Response(
            200, headers={"content-length": str(MAX_DOCUMENT_BYTES + 1)}, content=b"x"
        )
    )
    async with make(clock, limiter) as client:
        with pytest.raises(DataQualityError, match="cap"):
            await client.get_document(DOC_URL)


class Endless(httpx.AsyncByteStream):
    """A body with no declared length that never ends, counting what the client pulled."""

    def __init__(self) -> None:
        self.pulled = 0

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for _ in range(100_000):
            self.pulled += 1
            yield b"x" * 1024


async def test_a_stream_with_no_declared_length_is_abandoned_at_the_cap(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """Enforced *while* streaming, so a hostile or broken response cannot fill memory."""
    body = Endless()
    router.route().mock(return_value=httpx.Response(200, stream=body))
    async with make(clock, limiter, max_document_bytes=10 * 1024) as client:
        with pytest.raises(DataQualityError):
            await client.get_document(DOC_URL)
    assert body.pulled < 20, "the download must stop near the cap, not run to completion"


async def test_a_gzip_document_is_decoded_and_the_cap_applies_to_decoded_size(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """A compression bomb is a small download that expands; the cap must see the expanded bytes."""
    html = b"<html>" + b"A" * 50_000 + b"</html>"
    router.route().mock(
        return_value=httpx.Response(
            200, content=gzip.compress(html), headers={"content-encoding": "gzip"}
        )
    )
    async with make(clock, limiter) as client:
        text, raw = await client.get_document(DOC_URL)
        assert raw == html
        assert text.startswith("<html>")
    async with make(clock, limiter, max_document_bytes=10_000) as client:
        with pytest.raises(DataQualityError):
            await client.get_document(DOC_URL)


async def test_a_document_is_decoded_with_its_declared_charset(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(
        return_value=httpx.Response(
            200,
            content="café".encode("latin-1"),
            headers={"content-type": "text/html; charset=latin-1"},
        )
    )
    async with make(clock, limiter) as client:
        text, _ = await client.get_document(DOC_URL)
    assert text == "café"


async def test_a_filing_with_no_primary_document_is_filing_not_found(
    clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    async with make(clock, limiter) as client:
        with pytest.raises(FilingNotFoundError, match="no primary document"):
            await client.fetch_filing(
                "320193",
                FilingRecord(
                    accession="0000320193-25-000079", form="10-K", filing_date=date(2025, 10, 31)
                ),
            )


def test_the_document_url_follows_the_archives_layout(clock: FakeClock) -> None:
    client = EdgarClient(sec_settings(), clock=clock)
    assert client.document_url("0000320193", "0000320193-25-000079", "aapl.htm") == DOC_URL.replace(
        "aapl-20250927.htm", "aapl.htm"
    )


# =========================================================================== ticker resolution
async def test_a_ticker_resolves_to_its_registrant(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        ref = await client.resolve_ticker(" aapl ")
    assert (ref.ticker, ref.cik, ref.name) == ("AAPL", "0000320193", "Apple Inc.")


async def test_a_class_share_written_with_a_dot_resolves_to_its_dashed_ticker(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    """EDGAR lists Berkshire's B shares as ``BRK-B``; users write ``BRK.B``."""
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        assert (await client.resolve_ticker("BRK.B")).cik == "0001067983"


async def test_an_unknown_ticker_is_entity_not_found_and_says_why_it_might_be(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        with pytest.raises(EntityNotFoundError) as caught:
            await client.resolve_ticker("ZZZZ")
    message = str(caught.value)
    assert "ZZZZ" in message
    assert "private" in message
    assert "newly listed" in message
    assert caught.value.error_class is ErrorClass.QUALITY
    assert caught.value.context["ticker"] == "ZZZZ"


async def test_the_ticker_file_is_fetched_once_and_then_served_from_memory(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        await client.resolve_ticker("AAPL")
        await client.resolve_ticker("BRK-B")
    assert route.call_count == 1


async def test_the_memoised_ticker_map_expires_after_seven_days(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter) as client:
        await client.resolve_ticker("AAPL")
        clock.advance(7 * 86400 - 1)
        await client.resolve_ticker("AAPL")
        assert route.call_count == 1
        clock.advance(2)
        await client.resolve_ticker("AAPL")
    assert route.call_count == 2


async def test_the_ticker_map_is_shared_through_the_cache_across_clients(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    cache: SqliteCache,
) -> None:
    """The 7-day cache from the prompt: a second process pays no request for the 800 KB file."""
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter, cache=cache) as first:
        await first.resolve_ticker("AAPL")
    async with make(clock, limiter, cache=cache) as second:
        assert (await second.resolve_ticker("AAPL")).name == "Apple Inc."
    assert route.call_count == 1


async def test_the_cached_ticker_map_expires_with_its_seven_day_ttl(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    cache: SqliteCache,
) -> None:
    route = router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    assert cache.ttl_for("sec_company_tickers") == 7 * 86400
    async with make(clock, limiter, cache=cache) as first:
        await first.resolve_ticker("AAPL")
    clock.advance(7 * 86400 + 1)
    async with make(clock, limiter, cache=cache) as second:
        await second.resolve_ticker("AAPL")
    assert route.call_count == 2


class BrokenCache(SqliteCache):
    """A cache whose every operation fails, to prove a cache fault costs a request, not a result."""

    def get(self, key: str, *, allow_stale: bool = False) -> Any:
        raise CacheError("read failed")

    def set(self, key: str, **kwargs: Any) -> Any:
        raise CacheError("write failed")


@pytest.fixture
def broken_cache(clock: FakeClock) -> Iterator[BrokenCache]:
    with BrokenCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as store:
        yield store


async def test_a_broken_cache_degrades_to_a_live_fetch(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    broken_cache: BrokenCache,
) -> None:
    router.get(TICKERS_URL).mock(return_value=httpx.Response(200, json=TICKERS))
    async with make(clock, limiter, cache=broken_cache) as client:
        assert (await client.resolve_ticker("AAPL")).cik == "0000320193"


# =========================================================================== submissions
def submissions_doc(
    *, forms: list[tuple[str, str, str]] | None = None, older: list[dict[str, str]] | None = None
) -> dict[str, Any]:
    rows = forms or [("0000320193-25-000079", "10-K", "2025-10-31")]
    return {
        "cik": "320193",
        "name": "Apple Inc.",
        "sic": "3571",
        "sicDescription": "Electronic Computers",
        "fiscalYearEnd": "0926",
        "exchanges": ["Nasdaq"],
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "accessionNumber": [r[0] for r in rows],
                "form": [r[1] for r in rows],
                "filingDate": [r[2] for r in rows],
                "reportDate": ["2025-09-27"] * len(rows),
                "primaryDocument": ["aapl.htm"] * len(rows),
            },
            "files": older or [],
        },
    }


OLDER = {
    "name": "CIK0000320193-submissions-001.json",
    "filingFrom": "1994-01-26",
    "filingTo": "2015-09-08",
}
OLDER_URL = "https://data.sec.gov/submissions/CIK0000320193-submissions-001.json"


async def test_submissions_carry_identity_facts_and_filings(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc()))
    async with make(clock, limiter) as client:
        subs = await client.submissions("320193")
    assert (subs.cik, subs.name, subs.sic, subs.fiscal_year_end) == (
        "0000320193",
        "Apple Inc.",
        "3571",
        "0926",
    )
    assert subs.exchanges == ("Nasdaq",)
    assert subs.filings[0].accession == "0000320193-25-000079"


async def test_a_company_with_no_submissions_record_is_entity_not_found(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(404))
    async with make(clock, limiter) as client:
        with pytest.raises(EntityNotFoundError, match="0000320193"):
            await client.submissions("320193")


async def test_archived_index_pages_are_not_fetched_for_a_plain_latest_lookup(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc(older=[OLDER])))
    older = router.get(OLDER_URL).mock(return_value=httpx.Response(200, json={}))
    async with make(clock, limiter) as client:
        await client.submissions("320193")
    assert older.call_count == 0


@pytest.mark.parametrize(
    ("year", "accession", "fetched"),
    [
        (2014, None, True),
        (2015, None, True),
        (2016, None, False),
        (2025, None, False),
        (None, "0001193125-14-383437", True),
        (None, "0000320193-25-000079", False),
        (None, "0000320193-95-000016", True),  # two-digit 95 means 1995, not 2095
    ],
)
async def test_an_archived_page_is_fetched_only_when_the_lookup_could_need_it(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    year: int | None,
    accession: str | None,
    fetched: bool,
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc(older=[OLDER])))
    page = router.get(OLDER_URL).mock(
        return_value=httpx.Response(200, json={"accessionNumber": []})
    )
    async with make(clock, limiter) as client:
        await client.submissions("320193", year=year, accession=accession)
    assert (page.call_count == 1) is fetched


async def test_filings_from_an_archived_page_are_merged_into_the_index(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc(older=[OLDER])))
    router.get(OLDER_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "accessionNumber": ["0001193125-14-383437"],
                "form": ["10-K"],
                "filingDate": ["2014-10-27"],
                "reportDate": ["2014-09-27"],
                "primaryDocument": ["d783162d10k.htm"],
            },
        )
    )
    async with make(clock, limiter) as client:
        subs = await client.submissions("320193", year=2014)
    assert {f.accession for f in subs.filings} == {"0000320193-25-000079", "0001193125-14-383437"}


async def test_the_submissions_index_is_cached_across_calls(
    router: respx.MockRouter,
    clock: FakeClock,
    limiter: ProviderRateLimiter,
    cache: SqliteCache,
) -> None:
    route = router.get(SUBS_URL).mock(return_value=httpx.Response(200, json=submissions_doc()))
    async with make(clock, limiter, cache=cache) as client:
        await client.submissions("320193")
        await client.submissions("320193")
    assert route.call_count == 1


# =========================================================================== XBRL endpoints
async def test_xbrl_endpoints_use_the_zero_padded_cik(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    facts = router.get("https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json").mock(
        return_value=httpx.Response(200, json={"facts": {}})
    )
    concept = router.get(
        "https://data.sec.gov/api/xbrl/companyconcept/CIK0000320193/us-gaap/Revenues.json"
    ).mock(return_value=httpx.Response(200, json={"tag": "Revenues"}))
    async with make(clock, limiter) as client:
        await client.company_facts("320193")
        await client.company_concept("0000320193", "Revenues")
    assert facts.call_count == 1
    assert concept.call_count == 1


async def test_a_non_object_xbrl_payload_is_a_schema_error(
    router: respx.MockRouter, clock: FakeClock, limiter: ProviderRateLimiter
) -> None:
    router.route().mock(return_value=httpx.Response(200, json=[1, 2]))
    async with make(clock, limiter) as client:
        with pytest.raises(SchemaValidationError):
            await client.company_facts("320193")
        with pytest.raises(SchemaValidationError):
            await client.company_concept("320193", "Revenues")
