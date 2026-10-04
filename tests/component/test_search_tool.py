"""``web_search`` end to end over recorded Tavily and DuckDuckGo traffic (P09).

Every test here runs the production wiring - the real executor, budget governor, rate limiter and
cache, with a fake clock - and answers HTTP from cassettes recorded on 2026-10-05. What the
results *say* is whatever the providers said that day; what is asserted is what the tool does with
it: normalise, tier, date-filter, meter, fall back, broaden, cache.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from ara.errors import ConfigError
from ara.models.enums import ToolStatus
from tests.component.search_support import RECORDED_AT, make_rig, replay
from tests.fixtures.tools import FakeSleeper
from tools.search_models import WebSearchArgs, WebSearchData

QUERY = "Microsoft Azure growth fiscal 2026"


def data_of(result: object) -> WebSearchData:
    return WebSearchData.model_validate(result.data)  # type: ignore[attr-defined]


# =========================================================================== Tavily, via executor
async def test_a_tavily_search_returns_normalised_tiered_results(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic"):
            result = await rig.executor.execute("web_search", {"query": QUERY})
    data = data_of(result)
    assert result.status is ToolStatus.OK
    assert len(data.results) == 10
    assert [r.rank for r in data.results] == list(range(1, 11))
    for found in data.results:
        assert found.retrieved_at == RECORDED_AT
        assert found.url.startswith("http")
        assert found.canonical_url.startswith("https://")
        assert 1 <= found.tier <= 5
        assert found.provider == "tavily"
        assert found.snippet
        assert len(found.snippet) <= 500
    assert len({r.canonical_url for r in data.results}) == len(data.results)
    assert len(result.provenance) == 10


async def test_the_real_results_are_tiered_by_publisher_and_say_why(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic"):
            result = await rig.executor.execute("web_search", {"query": QUERY})
    by_host = {r.publisher: r for r in data_of(result).results}
    assert by_host["finance.yahoo.com"].tier == 4
    assert by_host["finance.yahoo.com"].tier_basis == "mapped"
    unlisted = [r for r in by_host.values() if r.tier_basis == "unclassified"]
    assert unlisted, "the recording includes publishers outside the table"
    assert all(r.tier == 5 for r in unlisted)


async def test_a_tavily_search_spends_one_credit_and_one_request_through_the_governor(
    fake_sleeper: FakeSleeper,
) -> None:
    """ERROR_LOG R8, end to end: credits are charged when Tavily is called, in credits."""
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic"):
            await rig.executor.execute("web_search", {"query": QUERY})
        snapshot = rig.governor.remaining("tavily")
        assert snapshot.used["credits"] == 1
        assert snapshot.limits["credits"] == 1000
        assert rig.governor.remaining("duckduckgo").used["requests"] == 0


async def test_an_identical_search_within_24h_is_served_from_cache_and_costs_nothing(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic") as played:
            first = await rig.executor.execute("web_search", {"query": QUERY})
            second = await rig.executor.execute("web_search", {"query": QUERY})
        assert len(played.requests) == 1
        assert (first.cache_hit, second.cache_hit) == (False, True)
        assert data_of(second) == data_of(first)
        assert rig.governor.remaining("tavily").used["credits"] == 1


async def test_the_cache_entry_expires_after_24_hours(fake_sleeper: FakeSleeper) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic", "tavily__basic") as played:
            await rig.executor.execute("web_search", {"query": QUERY})
            rig.clock.advance(86_400 - 1)
            hit = await rig.executor.execute("web_search", {"query": QUERY})
            rig.clock.advance(2)
            miss = await rig.executor.execute("web_search", {"query": QUERY})
        assert (hit.cache_hit, miss.cache_hit) == (True, False)
        assert len(played.requests) == 2


async def test_a_different_query_or_window_is_a_different_cache_entry(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic", "tavily__news_week") as played:
            await rig.executor.execute("web_search", {"query": QUERY, "providers": ["tavily"]})
            await rig.executor.execute(
                "web_search",
                {"query": QUERY, "providers": ["tavily"], "date_range": {"start": "2026-09-28"}},
            )
        assert len(played.requests) == 2


async def test_a_news_search_over_a_window_returns_dated_results_inside_it(
    fake_sleeper: FakeSleeper,
) -> None:
    window = {"start": "2026-09-28", "end": "2026-10-05"}
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__news_week") as played:
            result = await rig.executor.execute(
                "web_search",
                {
                    "query": "Tesla recalls",
                    "num_results": 5,
                    "topic": "news",
                    "date_range": window,
                    "providers": ["tavily"],
                },
            )
    data = data_of(result)
    assert data.results
    for found in data.results:
        assert found.published_at is not None
        assert date(2026, 9, 28) <= found.published_at.date() <= date(2026, 10, 5)
    assert data.results[0].published_at == datetime(2026, 10, 1, 12, 45, 48, tzinfo=UTC)
    import json

    sent = json.loads(played.requests[0].content)
    assert (sent["start_date"], sent["end_date"], sent["topic"]) == (
        "2026-09-28",
        "2026-10-05",
        "news",
    )


async def test_the_date_filter_also_applies_to_what_the_provider_returns(
    fake_sleeper: FakeSleeper,
) -> None:
    """A window narrower than the one recorded drops every result - reported, not returned empty."""
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__news_week"):
            result = await rig.executor.execute(
                "web_search",
                {
                    "query": "Tesla battery supply",
                    "num_results": 5,
                    "topic": "news",
                    "date_range": {"start": "2026-10-04", "end": "2026-10-05"},
                    "providers": ["tavily"],
                },
            )
        assert rig.cache.size() == 0  # an error is never cached as data
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "no usable result" in result.error
    assert "out_of_range" in result.error
    assert result.data == {}


# =========================================================================== fallback
async def test_a_bad_tavily_key_falls_back_to_duckduckgo_and_says_so(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__badkey", "duckduckgo__basic") as played:
            result = await rig.executor.execute("web_search", {"query": QUERY})
    data = data_of(result)
    assert result.status is ToolStatus.PARTIAL
    assert [(a.provider, a.status, a.error_class) for a in data.attempts[:2]] == [
        ("tavily", "error", "permanent"),
        ("duckduckgo", "ok", None),
    ]
    assert "rejected the credentials" in (data.attempts[0].error or "")
    assert len(data.results) == 10
    assert {r.provider for r in data.results} == {"duckduckgo"}
    assert all(r.published_at is None for r in data.results)
    assert [r.url.host for r in played.requests] == ["api.tavily.com", "html.duckduckgo.com"]


async def test_a_spent_credit_pool_skips_tavily_without_a_request_and_uses_duckduckgo(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        rig.governor.consume("tavily", credits=1000)
        with replay("duckduckgo__basic") as played:
            result = await rig.executor.execute("web_search", {"query": QUERY})
    data = data_of(result)
    assert (data.attempts[0].provider, data.attempts[0].status) == ("tavily", "skipped")
    assert data.attempts[0].error_class == "quota"
    assert [r.url.host for r in played.requests] == ["html.duckduckgo.com"]
    assert data.results


async def test_a_missing_tavily_key_is_skipped_as_configuration_not_hidden(
    fake_sleeper: FakeSleeper,
) -> None:
    from tests.component.search_support import search_settings

    async with make_rig(fake_sleeper, settings=search_settings(tavily_api_key=None)) as rig:
        with replay("duckduckgo__basic") as played:
            result = await rig.executor.execute("web_search", {"query": QUERY})
    data = data_of(result)
    assert data.attempts[0].status == "skipped"
    assert "TAVILY_API_KEY" in (data.attempts[0].error or "")
    assert all(r.url.host != "api.tavily.com" for r in played.requests)


async def test_gdelt_is_skipped_as_disabled_when_it_is_reached_and_the_call_still_works(
    fake_sleeper: FakeSleeper,
) -> None:
    """TD-041: the governor refuses disabled GDELT before any request; the chain moves on."""
    async with make_rig(fake_sleeper) as rig:
        with replay("duckduckgo__basic") as played:
            result = await rig.executor.execute(
                "web_search", {"query": QUERY, "providers": ["gdelt", "duckduckgo"]}
            )
    data = data_of(result)
    assert [(a.provider, a.status) for a in data.attempts] == [
        ("gdelt", "skipped"),
        ("duckduckgo", "ok"),
    ]
    assert "disabled" in (data.attempts[0].error or "")
    assert [r.url.host for r in played.requests] == ["html.duckduckgo.com"]
    assert result.status is ToolStatus.PARTIAL


async def test_naming_only_gdelt_while_it_is_disabled_is_a_config_error_not_an_empty_result(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic") as played, pytest.raises(ConfigError, match="disabled"):
            await rig.tool.run(WebSearchArgs(query=QUERY, providers=("gdelt",)))
    assert played.requests == []


# =========================================================================== DuckDuckGo
async def test_duckduckgo_results_are_undated_so_a_date_range_drops_them_and_says_so(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("duckduckgo__basic"):
            result = await rig.executor.execute(
                "web_search",
                {
                    "query": QUERY,
                    "providers": ["duckduckgo"],
                    "date_range": {"start": "2026-09-01"},
                },
            )
    assert result.status is ToolStatus.ERROR
    assert result.error is not None
    assert "dropped {'undated': 10}" in result.error


async def test_an_empty_search_is_broadened_once_by_stripping_quotes_and_the_change_is_disclosed(
    fake_sleeper: FakeSleeper,
) -> None:
    """The real 'No results found' page, then the real results for the unquoted words."""
    quoted = '"asdkjhqwe zzzxcv unlikelyterm1234 qwertyuiop"'
    async with make_rig(fake_sleeper) as rig:
        with replay("duckduckgo__quoted_nonsense") as played:
            result = await rig.executor.execute(
                "web_search", {"query": quoted, "providers": ["duckduckgo"]}
            )
    data = data_of(result)
    assert data.broadened
    assert data.query == quoted
    assert data.effective_query == "asdkjhqwe zzzxcv unlikelyterm1234 qwertyuiop"
    assert [(a.status, a.broadened) for a in data.attempts] == [("empty", False), ("ok", True)]
    assert len(played.requests) == 2
    assert any("retried once, broadened" in n for n in data.notes)
    assert data.results


# =========================================================================== wiring
async def test_the_tool_resolves_through_the_registry_with_no_executor_level_provider(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        spec = rig.executor._registry.spec("web_search")
    assert spec.provider is None
    assert spec.cache_class == "web_search"
    assert spec.timeout_s == 45.0
    assert spec.fallbacks == ("news_sentiment", "vector_db_search")


async def test_the_result_survives_the_pipelines_own_revalidation(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic"):
            result = await rig.executor.execute("web_search", {"query": QUERY})
    assert data_of(result).model_dump(mode="json") == result.data
    assert result.attempts
    assert result.latency_ms >= 0


async def test_the_clock_advances_are_not_needed_for_a_search_so_no_real_time_is_spent(
    fake_sleeper: FakeSleeper,
) -> None:
    async with make_rig(fake_sleeper) as rig:
        with replay("tavily__basic"):
            await rig.executor.execute("web_search", {"query": QUERY})
        assert rig.clock.now() - RECORDED_AT < timedelta(seconds=5)
