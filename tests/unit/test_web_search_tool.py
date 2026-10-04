"""The ``web_search`` provider chain, broadening, status and provenance (P09).

The adapters here are **scripted doubles** (CLAUDE.md section 0.2 allows doubles under ``tests/``):
each call pops the next scripted outcome. They exist to drive the *tool's* decisions - which
provider is tried next, when the query is broadened, what status a call earns - with exact control.
What the real providers return is tested against recordings in ``test_search_providers.py`` and
``tests/component/test_search_tool.py``.
"""

from __future__ import annotations

import re
from collections import deque
from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from ara.errors import (
    AraError,
    ConfigError,
    DataQualityError,
    QuotaExhaustedError,
    ToolAuthError,
    ToolRateLimitError,
    ToolUnavailableError,
)
from ara.models.enums import DocType, ToolStatus
from tests.fixtures.tools import FakeClock
from tools.search_models import SearchProvider, WebSearchArgs, WebSearchData
from tools.search_providers import AdapterOutput, RawHit, SearchAdapter, SearchRequest
from tools.web_search import WebSearchTool

NOW = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


def hits(*urls: str, published: str | None = None) -> AdapterOutput:
    return AdapterOutput(
        hits=tuple(
            RawHit(url=u, title=f"title {u}", snippet="snippet", published=published) for u in urls
        )
    )


class Scripted:
    """An adapter that returns, or raises, its scripted outcomes in order."""

    def __init__(self, name: SearchProvider, *outcomes: AdapterOutput | AraError) -> None:
        self.name: SearchProvider = name
        self._outcomes = deque(outcomes)
        self.requests: list[SearchRequest] = []

    async def search(self, request: SearchRequest) -> AdapterOutput:
        self.requests.append(request)
        outcome = self._outcomes.popleft()
        if isinstance(outcome, AraError):
            raise outcome
        return outcome


def tool_of(*adapters: Scripted) -> WebSearchTool:
    return WebSearchTool(
        {a.name: a for a in adapters},
        clock=FakeClock(NOW),
    )


async def search(tool: WebSearchTool, query: str = "Tesla battery", **more: object):  # type: ignore[no-untyped-def]
    result = await tool.run(WebSearchArgs.model_validate({"query": query, **more}))
    return result, WebSearchData.model_validate(result.data)


# =========================================================================== the happy path
async def test_the_first_provider_answering_is_the_only_one_asked_and_the_call_is_ok() -> None:
    tavily = Scripted("tavily", hits("https://reuters.com/a", "https://reddit.com/r/b"))
    ddg = Scripted("duckduckgo", hits("https://never.example/"))
    result, data = await search(tool_of(tavily, ddg))
    assert result.status is ToolStatus.OK
    assert [r.publisher for r in data.results] == ["reuters.com", "reddit.com"]
    assert [r.tier for r in data.results] == [4, 5]
    assert ddg.requests == []
    assert [(a.provider, a.status) for a in data.attempts] == [("tavily", "ok")]
    assert not data.broadened
    assert data.effective_query == data.query == "Tesla battery"


async def test_every_result_carries_retrieved_at_url_tier_and_a_matching_provenance_entry() -> None:
    """Acceptance criterion, end to end through the tool."""
    out = hits("https://reuters.com/a", "https://blog.example/b")
    result, data = await search(tool_of(Scripted("tavily", out)))
    assert len(result.provenance) == len(data.results) == 2
    for found, prov in zip(data.results, result.provenance, strict=True):
        assert found.retrieved_at == NOW
        assert found.url
        assert 1 <= found.tier <= 5
        assert (prov.url, prov.tier, prov.retrieved_at) == (found.url, found.tier, NOW)
        assert prov.tool == "web_search"


async def test_provenance_marks_dated_results_as_news_and_undated_as_web_pages() -> None:
    tavily = Scripted(
        "tavily",
        AdapterOutput(
            hits=(
                RawHit("https://a.example/dated", "t", "s" * 600, published="2026-10-01T08:00:00Z"),
                RawHit("https://a.example/undated", "t", "s"),
            )
        ),
    )
    result, _ = await search(tool_of(tavily))
    dated, undated = result.provenance
    assert (dated.doc_type, dated.as_of) == (DocType.NEWS_ARTICLE, date(2026, 10, 1))
    assert (undated.doc_type, undated.as_of) == (DocType.WEB_PAGE, None)
    assert dated.snippet is not None
    assert len(dated.snippet) <= 300


async def test_num_results_caps_the_list_and_ranks_are_dense() -> None:
    many = hits(*(f"https://a.example/{i}" for i in range(8)))
    _, data = await search(tool_of(Scripted("tavily", many)), num_results=3)
    assert [r.rank for r in data.results] == [1, 2, 3]


# =========================================================================== the chain
async def test_a_provider_that_fails_is_reported_and_the_next_one_answers() -> None:
    tavily = Scripted("tavily", ToolAuthError("Tavily rejected the key", tool="web_search"))
    ddg = Scripted("duckduckgo", hits("https://example.com/a"))
    result, data = await search(tool_of(tavily, ddg))
    assert [(a.provider, a.status) for a in data.attempts] == [
        ("tavily", "error"),
        ("duckduckgo", "ok"),
    ]
    assert data.attempts[0].error_class == "permanent"
    assert "rejected" in (data.attempts[0].error or "")
    assert data.results[0].provider == "duckduckgo"
    assert result.status is ToolStatus.PARTIAL  # served, but not by the first provider


@pytest.mark.parametrize(
    ("error", "status", "error_class"),
    [
        (ToolRateLimitError("429", tool="web_search"), "error", "transient"),
        (ToolUnavailableError("503", tool="web_search"), "error", "transient"),
        (QuotaExhaustedError("spent", tool="web_search"), "skipped", "quota"),
        (ConfigError("TAVILY_API_KEY is required"), "skipped", "permanent"),
    ],
)
async def test_each_kind_of_failure_is_classified_and_the_chain_continues(
    error: AraError, status: str, error_class: str
) -> None:
    ddg = Scripted("duckduckgo", hits("https://example.com/a"))
    _, data = await search(tool_of(Scripted("tavily", error), ddg))
    assert (data.attempts[0].status, data.attempts[0].error_class) == (status, error_class)
    assert data.results


async def test_an_empty_answer_moves_to_the_next_provider() -> None:
    tavily = Scripted("tavily", AdapterOutput(hits=()))
    ddg = Scripted("duckduckgo", hits("https://example.com/a"))
    _, data = await search(tool_of(tavily, ddg))
    assert [(a.provider, a.status) for a in data.attempts] == [
        ("tavily", "empty"),
        ("duckduckgo", "ok"),
    ]


async def test_the_callers_provider_order_is_respected() -> None:
    tavily = Scripted("tavily", hits("https://t.example/"))
    ddg = Scripted("duckduckgo", hits("https://d.example/"))
    _, data = await search(tool_of(tavily, ddg), providers=["duckduckgo", "tavily"])
    assert data.results[0].provider == "duckduckgo"
    assert tavily.requests == []


async def test_a_provider_with_no_adapter_is_skipped_not_a_crash() -> None:
    ddg = Scripted("duckduckgo", hits("https://example.com/a"))
    _, data = await search(tool_of(ddg))  # default chain names tavily first
    assert data.attempts[0].provider == "tavily"
    assert data.attempts[0].status == "skipped"
    assert "no adapter" in (data.attempts[0].error or "")


async def test_when_no_provider_could_answer_the_first_providers_own_error_is_raised() -> None:
    """So the executor can classify a spent quota as a budget skip and a bad key as auth."""
    tavily = Scripted("tavily", QuotaExhaustedError("tavily spent", tool="web_search"))
    ddg = Scripted("duckduckgo", ToolUnavailableError("ddg down", tool="web_search"))
    with pytest.raises(QuotaExhaustedError, match="tavily spent"):
        await search(tool_of(tavily, ddg, Scripted("gdelt", ConfigError("disabled"))))


async def test_a_wrong_argument_type_is_a_programming_error() -> None:
    from tools.search_models import DateRange

    with pytest.raises(TypeError, match="WebSearchArgs"):
        await tool_of().run(DateRange(start=date(2026, 10, 1)))


# =========================================================================== broadening
async def test_an_empty_search_is_broadened_once_and_the_new_query_is_disclosed() -> None:
    tavily = Scripted("tavily", AdapterOutput(hits=()), hits("https://reuters.com/a"))
    result, data = await search(tool_of(tavily), query="Tesla recalls", providers=["tavily"])
    assert [r.query for r in tavily.requests] == ["Tesla recalls", "Tesla safety recalls"]
    assert data.broadened
    assert (data.query, data.effective_query) == ("Tesla recalls", "Tesla safety recalls")
    assert [(a.status, a.broadened) for a in data.attempts] == [("empty", False), ("ok", True)]
    assert any("broadened to 'Tesla safety recalls'" in n for n in data.notes)
    assert data.results
    assert (
        result.status is ToolStatus.OK
    )  # the first provider answered, the second pass found results


async def test_an_empty_search_that_stays_empty_is_reported_as_such_and_never_looped() -> None:
    """Not an empty *success*: the executor would cache it and replay it as ``ok`` (TD-031)."""
    tavily = Scripted("tavily", AdapterOutput(hits=()), AdapterOutput(hits=()))
    ddg = Scripted("duckduckgo", AdapterOutput(hits=()), AdapterOutput(hits=()))
    with pytest.raises(DataQualityError) as raised:
        await search(
            tool_of(tavily, ddg), query="Tesla recalls", providers=["tavily", "duckduckgo"]
        )
    assert len(tavily.requests) == len(ddg.requests) == 2  # exactly two passes, no third
    message = str(raised.value)
    assert "no usable result for 'Tesla recalls', then 'Tesla safety recalls'" in message
    assert "tavily: empty; duckduckgo: empty; tavily (broadened): empty" in message
    assert "No result is invented" in message
    assert len(message) <= 500
    assert raised.value.error_class.value == "quality"


async def test_no_broadening_rule_means_one_pass_and_an_honest_empty_report() -> None:
    tavily = Scripted("tavily", AdapterOutput(hits=()))
    with pytest.raises(DataQualityError, match="no usable result for 'Microsoft Azure growth' -"):
        await search(tool_of(tavily), query="Microsoft Azure growth", providers=["tavily"])
    assert len(tavily.requests) == 1


async def test_results_that_are_all_filtered_out_are_reported_with_what_was_dropped() -> None:
    tavily = Scripted("tavily", hits("https://a.example/1", "https://a.example/2"))
    with pytest.raises(DataQualityError, match=re.escape("dropped {'undated': 2}")):
        await search(
            tool_of(tavily),
            query="Microsoft Azure growth",
            providers=["tavily"],
            date_range={"start": "2026-09-01"},
        )


async def test_a_query_is_not_broadened_when_no_provider_answered_at_all() -> None:
    """If every provider *failed*, a different query would not help; the error is the answer."""
    tavily = Scripted("tavily", ToolUnavailableError("down", tool="web_search"))
    with pytest.raises(ToolUnavailableError):
        await search(tool_of(tavily), query="Tesla recalls", providers=["tavily"])
    assert len(tavily.requests) == 1


# =========================================================================== dates and drops
async def test_a_date_range_is_sent_to_the_provider_and_enforced_on_what_comes_back() -> None:
    tavily = Scripted(
        "tavily",
        AdapterOutput(
            hits=(
                RawHit("https://a.example/in", "t", "s", published="2026-10-02T00:00:00Z"),
                RawHit("https://a.example/out", "t", "s", published="2026-08-01T00:00:00Z"),
                RawHit("https://a.example/undated", "t", "s"),
            )
        ),
    )
    window = {"start": "2026-09-28", "end": "2026-10-05"}
    _, data = await search(tool_of(tavily), date_range=window)
    sent = tavily.requests[0]
    assert (sent.start, sent.end) == (date(2026, 9, 28), date(2026, 10, 5))
    assert [r.canonical_url for r in data.results] == ["https://a.example/in"]
    assert data.dropped == {"out_of_range": 1, "undated": 1}
    assert any(
        "1 result(s) dropped because the provider gave no publication date" in n for n in data.notes
    )


async def test_duplicates_and_unusable_urls_are_counted_in_dropped() -> None:
    out = hits("https://a.example/x", "http://www.a.example/x/", "not a url")
    _, data = await search(tool_of(Scripted("tavily", out)))
    assert len(data.results) == 1
    assert data.dropped == {"duplicate": 1, "no_usable_url": 1}


async def test_adapter_notes_reach_the_report_once() -> None:
    out = AdapterOutput(hits=hits("https://a.example/").hits, notes=("provider says hello",))
    _, data = await search(tool_of(Scripted("tavily", out)))
    assert data.notes.count("provider says hello") == 1


# =========================================================================== arguments
@pytest.mark.parametrize(
    "bad",
    [
        {"query": ""},
        {"query": "x"},
        {"query": "   "},
        {"query": "ok query", "num_results": 0},
        {"query": "ok query", "num_results": 21},
        {"query": "ok query", "providers": []},
        {"query": "ok query", "providers": ["tavily", "tavily"]},
        {"query": "ok query", "providers": ["bing"]},
        {"query": "ok query", "topic": "sports"},
        {"query": "ok query", "date_range": {}},
        {"query": "ok query", "date_range": {"start": "2026-10-05", "end": "2026-10-01"}},
        {"query": "ok query", "surprise": 1},
        {"query": "q" * 401},
    ],
)
def test_malformed_arguments_are_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        WebSearchArgs.model_validate(bad)


def test_the_documented_defaults_and_whitespace_collapse() -> None:
    args = WebSearchArgs(query="  Tesla   battery \n supply ")
    assert args.query == "Tesla battery supply"
    assert (args.num_results, args.topic, args.date_range) == (10, "general", None)
    assert args.providers == ("tavily", "duckduckgo", "gdelt")


def test_the_input_schema_is_the_documented_one() -> None:
    schema = WebSearchArgs.model_json_schema()
    assert {"query", "num_results", "date_range"} <= set(schema["properties"])
    assert schema["required"] == ["query"]
    assert schema["properties"]["num_results"]["default"] == 10


def test_a_tool_declares_no_executor_provider_so_each_adapter_meters_its_own() -> None:
    assert WebSearchTool.provider is None
    assert WebSearchTool.cost_requests == 0
    assert WebSearchTool.cache_class == "web_search"


def test_scripted_adapters_satisfy_the_adapter_protocol() -> None:
    adapter: SearchAdapter = Scripted("tavily")
    assert adapter.name == "tavily"
