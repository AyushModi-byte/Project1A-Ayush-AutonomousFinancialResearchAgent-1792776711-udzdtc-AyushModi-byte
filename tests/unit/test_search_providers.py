"""The three ``web_search`` provider adapters, against real recorded payloads (P09).

Tavily and DuckDuckGo are replayed from cassettes recorded on 2026-10-05
(``scripts/record_search_cassettes.py``). Where a case needs a response no real call could be made
to produce on demand - Tavily's 432 plan-limit status (documented, never provoked, so as not to
spend the allowance), a DuckDuckGo bot challenge, a layout change, GDELT's schema (the host is
throttled, TD-041) - a **synthetic** response is built here and marked as such. Synthetic bodies
exist only under ``tests/`` (CLAUDE.md section 0.2).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
import pytest
import respx

from ara.budget import BudgetGovernor
from ara.config import load_budgets_config
from ara.errors import (
    ConfigError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
    ToolRateLimitError,
    ToolUnavailableError,
)
from ara.quota import QuotaStore
from ara.ratelimit import ProviderRateLimiter
from tests.component.search_support import RECORDED_AT, replay, search_settings
from tests.fixtures.tools import FakeClock, FakeSleeper
from tools.provider_http import ProviderGuard, ProviderHttp
from tools.search_ddg import DDG_URL, DuckDuckGoAdapter, parse_ddg_html
from tools.search_gdelt import GDELT_URL, GdeltAdapter, parse_gdelt
from tools.search_providers import TAVILY_URL, TOOL_NAME, SearchRequest, TavilyAdapter

REQUEST = SearchRequest(query="Microsoft Azure growth fiscal 2026", num_results=10)
NONSENSE = '"asdkjhqwe zzzxcv unlikelyterm1234 qwertyuiop"'


@dataclass
class Wired:
    governor: BudgetGovernor
    clock: FakeClock

    def used(self, provider: str, metric: str, window: str) -> int:
        return self.governor.store.used(provider, metric, window)


@asynccontextmanager
async def wired(
    provider: str, sleeper: FakeSleeper, *, settings_overrides: dict[str, object] | None = None
) -> AsyncIterator[tuple[ProviderHttp, Wired]]:
    clock = sleeper.clock
    clock._now = RECORDED_AT
    budgets = load_budgets_config()
    store = QuotaStore(":memory:", clock=clock)
    governor = BudgetGovernor(budgets=budgets, store=store, clock=clock)
    limiter = ProviderRateLimiter(budgets, clock=clock, sleeper=sleeper)
    guard = ProviderGuard(provider, governor=governor, limiter=limiter)
    async with httpx.AsyncClient() as client:
        try:
            yield ProviderHttp(provider, guard, client, tool=TOOL_NAME), Wired(governor, clock)
        finally:
            store.close()
    del settings_overrides


# =========================================================================== Tavily
async def test_tavily_basic_search_returns_ranked_hits_with_scores_and_no_dates(
    fake_sleeper: FakeSleeper,
) -> None:
    async with wired("tavily", fake_sleeper) as (http, _):
        with replay("tavily__basic") as played:
            out = await TavilyAdapter(http, search_settings()).search(REQUEST)
    assert len(out.hits) == 10
    first = out.hits[0]
    assert first.url.startswith("https://finance.yahoo.com/")
    assert "Azure" in first.title
    assert first.score is not None
    assert 0 < first.score <= 1
    assert all(h.published is None for h in out.hits)
    assert out.credits_used == 1
    (request,) = played.requests
    assert (request.method, str(request.url)) == ("POST", TAVILY_URL)


async def test_tavily_request_carries_the_key_as_a_bearer_header_and_never_in_the_body(
    fake_sleeper: FakeSleeper,
) -> None:
    async with wired("tavily", fake_sleeper) as (http, _):
        with replay("tavily__basic") as played:
            await TavilyAdapter(http, search_settings()).search(REQUEST)
    (request,) = played.requests
    assert request.headers["authorization"] == "Bearer test-tavily-key"
    body = json.loads(request.content)
    assert "test-tavily-key" not in json.dumps(body)
    assert body == {
        "query": "Microsoft Azure growth fiscal 2026",
        "max_results": 10,
        "topic": "general",
        "search_depth": "basic",
    }


async def test_tavily_news_results_carry_rfc822_dates_and_the_window_is_sent(
    fake_sleeper: FakeSleeper,
) -> None:
    from datetime import date

    request = SearchRequest(
        query="Tesla recalls",
        num_results=5,
        topic="news",
        start=date(2026, 9, 28),
        end=date(2026, 10, 5),
    )
    async with wired("tavily", fake_sleeper) as (http, _):
        with replay("tavily__news_week") as played:
            out = await TavilyAdapter(http, search_settings()).search(request)
    assert out.hits
    assert all(h.published and "2026" in h.published for h in out.hits)
    assert out.hits[0].published == "Thu, 01 Oct 2026 12:45:48 GMT"
    body = json.loads(played.requests[0].content)
    assert (body["topic"], body["start_date"], body["end_date"]) == (
        "news",
        "2026-09-28",
        "2026-10-05",
    )


async def test_a_tavily_search_spends_one_request_and_one_credit(fake_sleeper: FakeSleeper) -> None:
    """ERROR_LOG R8: the credit pool is charged where the request is made."""
    async with wired("tavily", fake_sleeper) as (http, wired_):
        with replay("tavily__basic"):
            await TavilyAdapter(http, search_settings()).search(REQUEST)
        assert wired_.used("tavily", "credits", "month") == 1
        assert wired_.used("tavily", "requests", "day") == 1


async def test_an_invalid_key_is_a_permanent_auth_error_from_the_real_401(
    fake_sleeper: FakeSleeper,
) -> None:
    async with wired("tavily", fake_sleeper) as (http, _):
        with replay("tavily__badkey"), pytest.raises(ToolAuthError) as raised:
            await TavilyAdapter(http, search_settings()).search(REQUEST)
    assert raised.value.status_code == 401
    assert "test-tavily-key" not in str(raised.value)


async def test_a_missing_key_is_a_config_error_and_no_request_is_sent(
    fake_sleeper: FakeSleeper,
) -> None:
    async with wired("tavily", fake_sleeper) as (http, wired_):
        with replay("tavily__basic") as played, pytest.raises(ConfigError, match="TAVILY_API_KEY"):
            await TavilyAdapter(http, search_settings(tavily_api_key=None)).search(REQUEST)
        assert played.requests == []
        assert wired_.used("tavily", "credits", "month") == 0


async def test_a_spent_credit_pool_is_refused_before_any_request(fake_sleeper: FakeSleeper) -> None:
    async with wired("tavily", fake_sleeper) as (http, wired_):
        wired_.governor.consume("tavily", credits=1000)
        with replay("tavily__basic") as played, pytest.raises(QuotaExhaustedError, match="credits"):
            await TavilyAdapter(http, search_settings()).search(REQUEST)
        assert played.requests == []


@respx.mock
async def test_synthetic_432_is_a_spent_allowance_and_blocks_the_rest_of_the_month(
    fake_sleeper: FakeSleeper,
) -> None:
    """SYNTHETIC: Tavily's plan-limit status is documented but was not provoked."""
    respx.post(TAVILY_URL).mock(return_value=httpx.Response(432, json={"detail": "plan limit"}))
    async with wired("tavily", fake_sleeper) as (http, wired_):
        adapter = TavilyAdapter(http, search_settings())
        with pytest.raises(QuotaExhaustedError, match="432"):
            await adapter.search(REQUEST)
        calls = respx.calls.call_count
        with pytest.raises(QuotaExhaustedError, match="exhausted"):
            await adapter.search(REQUEST)
        assert respx.calls.call_count == calls  # remembered; the second call never left the process
        assert wired_.governor.remaining("tavily").blocked


@respx.mock
async def test_synthetic_429_is_a_rate_limit_with_its_retry_hint(fake_sleeper: FakeSleeper) -> None:
    respx.post(TAVILY_URL).mock(return_value=httpx.Response(429, headers={"retry-after": "7"}))
    async with wired("tavily", fake_sleeper) as (http, _):
        with pytest.raises(ToolRateLimitError) as raised:
            await TavilyAdapter(http, search_settings()).search(REQUEST)
    assert raised.value.retry_after_s == 7.0


@respx.mock
async def test_synthetic_5xx_is_unavailable_and_a_timeout_is_a_timeout(
    fake_sleeper: FakeSleeper,
) -> None:
    from ara.errors import ToolTimeoutError

    respx.post(TAVILY_URL).mock(return_value=httpx.Response(503))
    async with wired("tavily", fake_sleeper) as (http, wired_):
        with pytest.raises(ToolUnavailableError):
            await TavilyAdapter(http, search_settings()).search(REQUEST)
        respx.post(TAVILY_URL).mock(side_effect=httpx.ReadTimeout("slow"))
        with pytest.raises(ToolTimeoutError):
            await TavilyAdapter(http, search_settings()).search(REQUEST)
        # a request that may have reached Tavily is still counted
        assert wired_.used("tavily", "requests", "day") == 2


@respx.mock
@pytest.mark.parametrize(
    "body",
    [httpx.Response(200, text="<html>not json</html>"), httpx.Response(200, json={"nope": []})],
)
async def test_synthetic_a_body_that_is_not_the_documented_shape_is_a_schema_error(
    fake_sleeper: FakeSleeper, body: httpx.Response
) -> None:
    respx.post(TAVILY_URL).mock(return_value=body)
    async with wired("tavily", fake_sleeper) as (http, _):
        with pytest.raises(SchemaValidationError):
            await TavilyAdapter(http, search_settings()).search(REQUEST)


@respx.mock
async def test_synthetic_a_row_without_a_url_is_skipped_not_invented(
    fake_sleeper: FakeSleeper,
) -> None:
    payload = {
        "results": [
            {"title": "no url", "content": "x"},
            {"url": "https://ok.example/1", "title": "ok", "content": "y", "score": "n/a"},
            "garbage",
        ]
    }
    respx.post(TAVILY_URL).mock(return_value=httpx.Response(200, json=payload))
    async with wired("tavily", fake_sleeper) as (http, _):
        out = await TavilyAdapter(http, search_settings()).search(REQUEST)
    assert [h.url for h in out.hits] == ["https://ok.example/1"]
    assert out.hits[0].score is None  # a non-numeric score is dropped, not coerced


# =========================================================================== DuckDuckGo
async def test_duckduckgo_parses_the_real_results_page(fake_sleeper: FakeSleeper) -> None:
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        with replay("duckduckgo__basic") as played:
            out = await DuckDuckGoAdapter(http).search(REQUEST)
    assert len(out.hits) == 10
    assert all(h.url.startswith("http") for h in out.hits)
    assert all(h.title for h in out.hits)
    assert all(h.snippet for h in out.hits)
    assert all(h.published is None and h.score is None for h in out.hits)
    assert any("microsoft.com" in h.url for h in out.hits)
    assert "supplies no publication dates" in out.notes[0]
    assert out.credits_used == 0
    assert str(played.requests[0].url).startswith(DDG_URL)


async def test_duckduckgo_honours_num_results(fake_sleeper: FakeSleeper) -> None:
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        with replay("duckduckgo__basic"):
            out = await DuckDuckGoAdapter(http).search(
                SearchRequest(query=REQUEST.query, num_results=3)
            )
    assert len(out.hits) == 3


async def test_duckduckgo_says_no_results_for_a_quoted_nonsense_phrase(
    fake_sleeper: FakeSleeper,
) -> None:
    """The real 'No results found' page is an empty search, not an error."""
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        with replay("duckduckgo__quoted_nonsense"):
            out = await DuckDuckGoAdapter(http).search(
                SearchRequest(query=NONSENSE, num_results=10)
            )
    assert out.hits == ()
    assert out.notes == ()


def test_the_recorded_page_parses_the_same_without_the_adapter() -> None:
    from tests.cassettes import Cassette, CassetteMode

    cassette = Cassette("web_search", "duckduckgo__basic", mode=CassetteMode.REPLAY)
    request = httpx.Request("GET", f"{DDG_URL}?q=Microsoft+Azure+growth+fiscal+2026")
    html = cassette.match(request).text
    assert len(parse_ddg_html(html)) == 10


def _page(*blocks: str) -> str:
    return "<html><body><div id='links' class='results'>" + "".join(blocks) + "</div></body></html>"


def _block(href: str, title: str, snippet: str, classes: str = "result results_links") -> str:
    return (
        f'<div class="{classes}"><h2><a class="result__a" href="{href}">{title}</a></h2>'
        f'<a class="result__snippet" href="{href}">{snippet}</a></div>'
    )


def test_synthetic_a_redirect_wrapped_link_is_unwrapped_to_its_target() -> None:
    wrapped = "//duckduckgo.com/l/?uddg=https%3A%2F%2Fa.example%2Fpath%3Fx%3D1&rut=abc"
    (hit,) = parse_ddg_html(_page(_block(wrapped, "T", "S")))
    assert hit.url == "https://a.example/path?x=1"


def test_synthetic_ads_and_link_less_blocks_are_skipped() -> None:
    page = _page(
        _block("/y.js?ad=1", "Ad", "buy", classes="result result--ad"),
        _block("https://advertiser.example/x", "Direct ad", "buy", classes="result result--ad"),
        '<div class="result"><h2>no link</h2></div>',
        _block("https://ok.example/1", "Real", "yes"),
        _block("mailto:a@b.c", "Mail", "no"),
        _block("//duckduckgo.com/l/?rut=only", "Wrapped without target", "no"),
    )
    assert [h.url for h in parse_ddg_html(page)] == ["https://ok.example/1"]


def test_synthetic_title_and_snippet_whitespace_and_entities_are_normalised() -> None:
    (hit,) = parse_ddg_html(
        _page(_block("https://a.example/1", "A  &amp;\n B", "x &#x27;y&#x27;   z"))
    )
    assert hit.title == "A & B"
    assert hit.snippet == "x 'y' z"


@respx.mock
async def test_synthetic_a_bot_challenge_is_unavailable_not_empty(
    fake_sleeper: FakeSleeper,
) -> None:
    respx.get(DDG_URL).mock(
        return_value=httpx.Response(200, text="<div class='anomaly-modal'>challenge</div>")
    )
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        with pytest.raises(ToolUnavailableError, match="bot challenge"):
            await DuckDuckGoAdapter(http).search(REQUEST)


@respx.mock
async def test_synthetic_a_202_is_treated_as_a_challenge(fake_sleeper: FakeSleeper) -> None:
    respx.get(DDG_URL).mock(return_value=httpx.Response(202, text="<html></html>"))
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        with pytest.raises(ToolUnavailableError):
            await DuckDuckGoAdapter(http).search(REQUEST)


@respx.mock
async def test_synthetic_a_layout_change_fails_loudly_rather_than_looking_like_no_results(
    fake_sleeper: FakeSleeper,
) -> None:
    page = '<html><body><a class="result__a" href="https://a.example">orphan</a></body></html>'
    respx.get(DDG_URL).mock(return_value=httpx.Response(200, text=page))
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        with pytest.raises(SchemaValidationError, match="layout"):
            await DuckDuckGoAdapter(http).search(REQUEST)


@respx.mock
async def test_synthetic_429_and_5xx_map_to_typed_errors(fake_sleeper: FakeSleeper) -> None:
    async with wired("duckduckgo", fake_sleeper) as (http, _):
        respx.get(DDG_URL).mock(return_value=httpx.Response(429))
        with pytest.raises(ToolRateLimitError):
            await DuckDuckGoAdapter(http).search(REQUEST)
        respx.get(DDG_URL).mock(return_value=httpx.Response(502))
        with pytest.raises(ToolUnavailableError):
            await DuckDuckGoAdapter(http).search(REQUEST)


# =========================================================================== GDELT
SYNTHETIC_GDELT = {
    "articles": [
        {
            "url": "https://www.reuters.com/world/x",
            "url_mobile": "",
            "title": "Tesla recalls cars",
            "seendate": "20261004T120000Z",
            "domain": "reuters.com",
            "language": "English",
        },
        {"title": "no url"},
        {"url": "https://b.example/1", "title": "", "seendate": 5},
    ]
}


def test_synthetic_gdelt_articles_parse_with_their_dates_and_no_invented_snippet() -> None:
    """SYNTHETIC: GDELT answers 429 from this host, so no real payload exists (TD-041)."""
    first, second = parse_gdelt(SYNTHETIC_GDELT)
    assert (first.url, first.title, first.published, first.snippet) == (
        "https://www.reuters.com/world/x",
        "Tesla recalls cars",
        "20261004T120000Z",
        "",
    )
    assert second.published is None  # a non-string date is dropped


@pytest.mark.parametrize("payload", [{}, {"articles": []}, {"articles": [{"title": "x"}]}])
def test_synthetic_gdelt_with_no_usable_articles_is_an_empty_search(payload: object) -> None:
    assert parse_gdelt(payload) == ()


@pytest.mark.parametrize("payload", [[], "text", {"articles": "oops"}])
def test_synthetic_gdelt_with_a_malformed_body_is_a_schema_error(payload: object) -> None:
    with pytest.raises(SchemaValidationError):
        parse_gdelt(payload)


async def test_gdelt_is_disabled_by_default_and_never_sends_a_request(
    fake_sleeper: FakeSleeper,
) -> None:
    """TD-041: the governor refuses a provider configured ``enabled: false``."""
    async with wired("gdelt", fake_sleeper) as (http, _):
        with replay("tavily__basic") as played, pytest.raises(ConfigError, match="disabled"):
            await GdeltAdapter(http).search(REQUEST)
        assert played.requests == []


@respx.mock
async def test_gdelt_request_shape_and_the_real_429_body(fake_sleeper: FakeSleeper) -> None:
    """The 429 text below is GDELT's real answer, captured from the development host."""
    real_429 = (
        "Please limit requests to one every 5 seconds or contact kalev.leetaru5@gmail.com for "
        "larger queries."
    )
    route = respx.get(GDELT_URL).mock(return_value=httpx.Response(429, text=real_429))
    budgets = load_budgets_config()
    enabled = budgets.model_copy(
        update={
            "providers": {
                **budgets.providers,
                "gdelt": budgets.providers["gdelt"].model_copy(update={"enabled": True}),
            }
        }
    )
    clock = fake_sleeper.clock
    store = QuotaStore(":memory:", clock=clock)
    try:
        guard = ProviderGuard(
            "gdelt", governor=BudgetGovernor(budgets=enabled, store=store, clock=clock)
        )
        async with httpx.AsyncClient() as client:
            from datetime import date

            http = ProviderHttp("gdelt", guard, client, tool=TOOL_NAME)
            with pytest.raises(ToolRateLimitError):
                await GdeltAdapter(http).search(
                    SearchRequest(
                        query="Tesla recall",
                        num_results=300,
                        start=date(2026, 9, 28),
                        end=date(2026, 10, 5),
                    )
                )
    finally:
        store.close()
    params = dict(route.calls.last.request.url.params)
    assert params["mode"] == "ArtList"
    assert params["format"] == "json"
    assert params["maxrecords"] == "250"  # clamped to GDELT's documented maximum
    assert params["startdatetime"] == "20260928000000"
    assert params["enddatetime"] == "20261005235959"
