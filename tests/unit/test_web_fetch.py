"""``fetch_page``: robots.txt, redirects, caps, bot walls, extraction and caching (P09).

The permissive page, the robots refusals and their requests come from cassettes recorded on
2026-10-05 (``scripts/record_search_cassettes.py``). Cases that need a server to *misbehave* - a
robots.txt 5xx, a redirect to a forbidden host, a body past the cap, a bot wall - are **synthetic**
(respx): every site probed that walled the client off also disallowed it in robots.txt, so a polite
fetcher cannot reach a real wall (TD-043). Synthetic responses exist only under ``tests/``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import pytest
import respx

from ara.budget import BudgetGovernor
from ara.cache import SqliteCache
from ara.config import load_budgets_config, load_ttl_config
from ara.errors import QuotaExhaustedError
from ara.quota import QuotaStore
from tests.component.search_support import RECORDED_AT, replay
from tests.fixtures.tools import FakeClock
from tools.provider_http import ProviderGuard
from tools.search_models import SearchResult
from tools.search_normalize import normalize_hits
from tools.search_providers import RawHit
from tools.search_tiers import load_publisher_tiering
from tools.web_fetch import MAX_REDIRECTS, ROBOTS_AGENT, FetchedPage, PageFetcher, extract_text


def surfaced(url: str) -> SearchResult:
    """A result as a search would have produced it."""
    out = normalize_hits(
        [("tavily", [RawHit(url=url, title="surfaced", snippet="")])],
        tiering=load_publisher_tiering(),
        retrieved_at=RECORDED_AT,
        date_range=None,
        limit=1,
    )
    return out.results[0]


@asynccontextmanager
async def fetcher(clock: FakeClock | None = None, **options: object) -> AsyncIterator[PageFetcher]:
    async with httpx.AsyncClient() as client:
        yield PageFetcher(client, clock=clock or FakeClock(RECORDED_AT), **options)  # type: ignore[arg-type]


def robots_ok(host: str = "a.example", body: str = "User-agent: *\nAllow: /\n") -> None:
    respx.get(f"https://{host}/robots.txt").mock(return_value=httpx.Response(200, text=body))


def page(body: str = "<html><title>T</title><body><p>Hello</p></body></html>") -> httpx.Response:
    return httpx.Response(200, text=body, headers={"content-type": "text/html; charset=utf-8"})


# =========================================================================== real recordings
async def test_a_permissive_site_is_fetched_after_its_robots_txt_says_404() -> None:
    async with fetcher() as f:
        with replay("fetch__example") as played:
            result = await f.fetch(surfaced("https://example.com/"))
    assert result.status == "ok"
    assert result.title == "Example Domain"
    assert "This domain is for use" in result.text
    assert result.http_status == 200
    assert [r.url.path for r in played.requests] == ["/robots.txt", "/"]


async def test_a_disallowing_robots_txt_means_the_page_is_never_requested() -> None:
    """Acceptance criterion: robots disallow respected."""
    async with fetcher() as f:
        with replay("fetch__reddit_disallowed") as played:
            result = await f.fetch(surfaced("https://www.reddit.com/r/stocks/"))
    assert result.status == "robots_disallowed"
    assert result.text == ""
    assert result.note is not None
    assert "robots.txt" in result.note
    assert ROBOTS_AGENT in result.note
    assert [r.url.path for r in played.requests] == ["/robots.txt"]  # no page request followed


async def test_a_news_site_that_prohibits_automated_collection_is_refused_too() -> None:
    async with fetcher() as f:
        with replay("fetch__reuters_disallowed") as played:
            result = await f.fetch(surfaced("https://www.reuters.com/markets/"))
    assert result.status == "robots_disallowed"
    assert [r.url.path for r in played.requests] == ["/robots.txt"]


async def test_the_page_carries_url_publisher_tier_and_retrieved_at_from_its_search_result() -> (
    None
):
    """Acceptance criterion: always retrieved_at, URL and tier - including on a refusal."""
    clock = FakeClock(datetime(2026, 10, 5, 13, 0, tzinfo=UTC))
    async with fetcher(clock) as f:
        with replay("fetch__example", "fetch__reddit_disallowed"):
            ok = await f.fetch(surfaced("https://example.com/"))
            refused = await f.fetch(surfaced("https://www.reddit.com/r/stocks/"))
    for page_ in (ok, refused):
        assert page_.retrieved_at == datetime(2026, 10, 5, 13, 0, tzinfo=UTC)
        assert page_.url.startswith("https://")
        assert 1 <= page_.tier <= 5
    assert (ok.publisher, ok.tier, ok.tier_basis) == ("example.com", 5, "unclassified")
    assert (refused.publisher, refused.tier, refused.tier_basis) == ("reddit.com", 5, "mapped")


# =========================================================================== robots.txt rules
@respx.mock
async def test_synthetic_robots_rules_for_our_agent_apply_per_path() -> None:
    robots_ok(body="User-agent: ARA-1\nDisallow: /private\n\nUser-agent: *\nAllow: /\n")
    respx.get("https://a.example/public").mock(return_value=page())
    private = respx.get("https://a.example/private/doc").mock(return_value=page())
    async with fetcher() as f:
        allowed = await f.fetch(surfaced("https://a.example/public"))
        refused = await f.fetch(surfaced("https://a.example/private/doc"))
    assert allowed.status == "ok"
    assert refused.status == "robots_disallowed"
    assert not private.called


@respx.mock
async def test_synthetic_robots_is_read_once_per_origin() -> None:
    robots = respx.get("https://a.example/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    respx.get(url__regex=r"https://a\.example/p\d").mock(return_value=page())
    async with fetcher() as f:
        for n in range(3):
            await f.fetch(surfaced(f"https://a.example/p{n}"))
    assert robots.call_count == 1


@respx.mock
@pytest.mark.parametrize("status", [500, 502, 503])
async def test_synthetic_a_robots_server_error_means_assume_disallowed(status: int) -> None:
    """RFC 9309: robots.txt unreachable because of a server error means assume complete disallow."""
    respx.get("https://a.example/robots.txt").mock(return_value=httpx.Response(status))
    target = respx.get("https://a.example/x").mock(return_value=page())
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/x"))
    assert result.status == "robots_disallowed"
    assert result.note is not None
    assert "could not be read" in result.note
    assert not target.called


@respx.mock
async def test_synthetic_an_unreachable_robots_host_means_assume_disallowed() -> None:
    respx.get("https://a.example/robots.txt").mock(side_effect=httpx.ConnectError("down"))
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/x"))
    assert result.status == "robots_disallowed"


@respx.mock
@pytest.mark.parametrize("status", [401, 403, 404, 410])
async def test_synthetic_a_robots_client_error_means_no_rules(status: int) -> None:
    """RFC 9309: a 4xx on robots.txt means the crawler may access any resource."""
    respx.get("https://a.example/robots.txt").mock(return_value=httpx.Response(status))
    respx.get("https://a.example/x").mock(return_value=page())
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/x"))
    assert result.status == "ok"


@respx.mock
async def test_synthetic_both_robots_and_page_requests_identify_us() -> None:
    robots = respx.get("https://a.example/robots.txt").mock(return_value=httpx.Response(404))
    target = respx.get("https://a.example/x").mock(return_value=page())
    async with fetcher() as f:
        await f.fetch(surfaced("https://a.example/x"))
    for route in (robots, target):
        assert route.calls.last.request.headers["user-agent"] == ROBOTS_AGENT


# =========================================================================== redirects
@respx.mock
async def test_synthetic_a_redirect_is_followed_and_reported_as_final_url() -> None:
    robots_ok()
    respx.get("https://a.example/old").mock(
        return_value=httpx.Response(301, headers={"location": "/new"})
    )
    respx.get("https://a.example/new").mock(return_value=page())
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/old"))
    assert result.status == "ok"
    assert result.final_url == "https://a.example/new"
    assert result.url == "https://a.example/old"


@respx.mock
async def test_synthetic_a_redirect_to_a_host_that_forbids_us_is_refused_at_the_destination() -> (
    None
):
    """robots.txt must apply to where the request *lands*, not only where it started."""
    robots_ok("a.example")
    robots_ok("b.example", body="User-agent: *\nDisallow: /\n")
    respx.get("https://a.example/go").mock(
        return_value=httpx.Response(302, headers={"location": "https://b.example/secret"})
    )
    destination = respx.get("https://b.example/secret").mock(return_value=page())
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/go"))
    assert result.status == "robots_disallowed"
    assert result.final_url == "https://b.example/secret"
    assert not destination.called


@respx.mock
async def test_synthetic_a_redirect_loop_stops_at_the_cap() -> None:
    robots_ok()
    loop = respx.get("https://a.example/loop").mock(
        return_value=httpx.Response(302, headers={"location": "/loop"})
    )
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/loop"))
    assert result.status == "http_error"
    assert result.note is not None
    assert "redirect" in result.note
    assert loop.call_count == MAX_REDIRECTS + 1


# =========================================================================== bot walls and errors
@respx.mock
@pytest.mark.parametrize("status", [401, 403, 429, 503, 999])
async def test_synthetic_a_bot_wall_is_skipped_with_a_note_and_never_retried(status: int) -> None:
    """Modelled on the real wsj.com/reuters.com answer: HTTP 401 and a 'please enable JS' page."""
    robots_ok()
    wall = respx.get("https://a.example/x").mock(
        return_value=httpx.Response(status, text="<html>Please enable JS</html>")
    )
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/x"))
    assert result.status == "blocked"
    assert result.text == ""
    assert result.http_status == status
    assert result.note is not None
    assert "skipped" in result.note
    assert wall.call_count == 1


@respx.mock
async def test_synthetic_a_200_that_is_a_challenge_page_is_blocked_not_read_as_content() -> None:
    robots_ok()
    respx.get("https://a.example/x").mock(
        return_value=page("<html><title>Just a moment...</title><body>Checking</body></html>")
    )
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/x"))
    assert result.status == "blocked"
    assert result.text == ""


@respx.mock
@pytest.mark.parametrize("status", [404, 410, 500])
async def test_synthetic_other_statuses_are_reported_as_http_errors(status: int) -> None:
    robots_ok()
    respx.get("https://a.example/x").mock(return_value=httpx.Response(status))
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/x"))
    assert (result.status, result.http_status) == ("http_error", status)


@respx.mock
async def test_synthetic_a_pdf_is_not_html_and_its_body_is_not_read() -> None:
    robots_ok()
    respx.get("https://a.example/f.pdf").mock(
        return_value=httpx.Response(
            200, content=b"%PDF-1.6", headers={"content-type": "application/pdf"}
        )
    )
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/f.pdf"))
    assert result.status == "not_html"
    assert result.note is not None
    assert "application/pdf" in result.note


@respx.mock
async def test_synthetic_a_timeout_and_a_connection_failure_are_results_not_crashes() -> None:
    robots_ok()
    respx.get("https://a.example/slow").mock(side_effect=httpx.ReadTimeout("slow"))
    respx.get("https://a.example/down").mock(side_effect=httpx.ConnectError("refused"))
    async with fetcher() as f:
        slow = await f.fetch(surfaced("https://a.example/slow"))
        down = await f.fetch(surfaced("https://a.example/down"))
    assert (slow.status, down.status) == ("unreachable", "unreachable")
    assert slow.note is not None
    assert "timed out" in slow.note


@respx.mock
async def test_synthetic_the_wall_clock_cap_ends_a_fetch_that_never_answers() -> None:
    robots_ok()

    async def never(request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    respx.get("https://a.example/hang").mock(side_effect=never)
    async with fetcher(timeout_s=0.02) as f:
        result = await f.fetch(surfaced("https://a.example/hang"))
    assert result.status == "unreachable"
    assert result.note is not None
    assert "timed out after 0.02s" in result.note


# =========================================================================== caps
@respx.mock
async def test_synthetic_a_body_past_the_byte_cap_is_cut_and_marked() -> None:
    robots_ok()
    big = "<html><title>Big</title><body>" + "<p>word </p>" * 5000 + "</body></html>"
    respx.get("https://a.example/big").mock(return_value=page(big))
    async with fetcher(max_bytes=2_000) as f:
        result = await f.fetch(surfaced("https://a.example/big"))
    assert result.status == "ok"
    assert result.truncated
    assert result.note is not None
    assert "2000 bytes" in result.note
    assert len(result.text) < 2_000


@respx.mock
async def test_synthetic_text_past_the_character_cap_is_cut_at_a_word_and_marked() -> None:
    robots_ok()
    body = "<html><body>" + "<p>alpha beta gamma</p>" * 100 + "</body></html>"
    respx.get("https://a.example/long").mock(return_value=page(body))
    async with fetcher(max_chars=100) as f:
        result = await f.fetch(surfaced("https://a.example/long"))
    assert result.truncated
    assert len(result.text) <= 101
    assert result.text.endswith("…")
    assert "100 characters" in (result.note or "")


@respx.mock
async def test_synthetic_a_small_page_is_not_marked_truncated() -> None:
    robots_ok()
    respx.get("https://a.example/s").mock(return_value=page())
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/s"))
    assert (result.truncated, result.note) == (False, None)


@respx.mock
async def test_synthetic_a_declared_latin1_page_is_decoded_with_its_charset() -> None:
    robots_ok()
    respx.get("https://a.example/l").mock(
        return_value=httpx.Response(
            200,
            content="<html><body><p>café</p></body></html>".encode("latin-1"),
            headers={"content-type": "text/html; charset=iso-8859-1"},
        )
    )
    async with fetcher() as f:
        result = await f.fetch(surfaced("https://a.example/l"))
    assert "café" in result.text


# =========================================================================== extraction
def test_extraction_keeps_body_text_and_drops_scripts_styles_and_page_chrome() -> None:
    html = """
    <html><head><title> My  Page </title><style>.x{color:red}</style>
    <script>var secret = 1;</script></head>
    <body><header>Site header</header><nav>Home | About</nav>
      <article><h1>Headline</h1><p>First   paragraph &amp; more.</p><p>Second.</p></article>
      <aside>Related links</aside><form><input value="x">Subscribe</form>
      <footer>Copyright</footer><noscript>Enable JS</noscript></body></html>
    """
    title, text = extract_text(html)
    assert title == "My Page"
    assert text == "Headline\nFirst paragraph & more.\nSecond."


def test_extraction_survives_malformed_html_and_empty_documents() -> None:
    assert extract_text("") == ("", "")
    title, text = extract_text("<p>unclosed <b>bold <i>tags<div>and more")
    assert title == ""
    assert "unclosed" in text
    assert "and more" in text


def test_nested_skipped_elements_do_not_leak_text_when_they_close() -> None:
    _, text = extract_text("<nav><nav>inner</nav>still nav</nav><p>body</p>")
    assert text == "body"


# =========================================================================== cache and metering
@respx.mock
async def test_synthetic_a_successful_page_is_cached_and_served_without_a_request() -> None:
    robots_ok()
    target = respx.get("https://a.example/x").mock(return_value=page())
    clock = FakeClock(RECORDED_AT)
    with SqliteCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as cache:
        async with fetcher(clock, cache=cache) as f:
            first = await f.fetch(surfaced("https://a.example/x"))
            second = await f.fetch(surfaced("https://a.example/x?utm_source=feed"))
    assert (first.from_cache, second.from_cache) == (False, True)
    assert second.text == first.text
    assert target.call_count == 1  # the tracking-parameter spelling hit the same canonical key


@respx.mock
async def test_synthetic_a_blocked_or_refused_page_is_not_cached() -> None:
    robots_ok()
    wall = respx.get("https://a.example/x").mock(return_value=httpx.Response(403))
    clock = FakeClock(RECORDED_AT)
    with SqliteCache(":memory:", ttl_config=load_ttl_config(), clock=clock) as cache:
        async with fetcher(clock, cache=cache) as f:
            await f.fetch(surfaced("https://a.example/x"))
            await f.fetch(surfaced("https://a.example/x"))
    assert wall.call_count == 2


@respx.mock
async def test_synthetic_every_request_is_metered_against_the_webfetch_budget() -> None:
    robots_ok()
    respx.get("https://a.example/x").mock(return_value=page())
    clock = FakeClock(RECORDED_AT)
    store = QuotaStore(":memory:", clock=clock)
    try:
        governor = BudgetGovernor(budgets=load_budgets_config(), store=store, clock=clock)
        async with fetcher(clock, guard=ProviderGuard("webfetch", governor=governor)) as f:
            await f.fetch(surfaced("https://a.example/x"))
        assert store.used("webfetch", "requests", "day", now=clock.now()) == 2  # robots + page
    finally:
        store.close()


@respx.mock
async def test_synthetic_a_spent_fetch_allowance_is_raised_not_swallowed() -> None:
    clock = FakeClock(RECORDED_AT)
    store = QuotaStore(":memory:", clock=clock)
    try:
        governor = BudgetGovernor(budgets=load_budgets_config(), store=store, clock=clock)
        governor.mark_exhausted("webfetch", "test")
        async with fetcher(clock, guard=ProviderGuard("webfetch", governor=governor)) as f:
            with pytest.raises(QuotaExhaustedError):
                await f.fetch(surfaced("https://a.example/x"))
    finally:
        store.close()


def test_a_fetched_page_validates_as_its_own_model() -> None:
    sample = FetchedPage(
        url="https://a.example/x",
        canonical_url="https://a.example/x",
        status="ok",
        publisher="a.example",
        tier=5,
        tier_basis="unclassified",
        retrieved_at=RECORDED_AT,
    )
    assert FetchedPage.model_validate(sample.model_dump(mode="json")) == sample


@respx.mock
async def test_synthetic_the_allowance_is_checked_before_each_page_request_not_only_robots() -> (
    None
):
    """After robots.txt is cached, a spent allowance must still stop the *page* request."""
    robots_ok()
    target = respx.get(url__regex=r"https://a\.example/p\d").mock(return_value=page())
    clock = FakeClock(RECORDED_AT)
    store = QuotaStore(":memory:", clock=clock)
    try:
        governor = BudgetGovernor(budgets=load_budgets_config(), store=store, clock=clock)
        async with fetcher(clock, guard=ProviderGuard("webfetch", governor=governor)) as f:
            await f.fetch(surfaced("https://a.example/p1"))  # reads and caches robots.txt
            governor.mark_exhausted("webfetch", "test")
            with pytest.raises(QuotaExhaustedError):
                await f.fetch(surfaced("https://a.example/p2"))
        assert target.call_count == 1
    finally:
        store.close()
