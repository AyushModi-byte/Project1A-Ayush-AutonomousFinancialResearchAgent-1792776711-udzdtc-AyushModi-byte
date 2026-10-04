"""Record the cassettes ``tests/fixtures/web_search/`` replays (P09; Blueprint section 11).

Run **once**, with network access and ``TAVILY_API_KEY`` set (a few Tavily credits are spent)::

    python -m scripts.record_search_cassettes

Two kinds of scenario, both through the production classes:

* **Search**: the real :class:`~tools.web_search.WebSearchTool` against *one* provider, so a
  cassette holds exactly the requests an offline test replays. Two record a *failure* on purpose
  because its real shape is what the error handling must be tested against: Tavily's HTTP 401 for a
  bad key, and DuckDuckGo's real "no results" page for a nonsense query.
* **Fetch**: the real :class:`~tools.web_fetch.PageFetcher` on one URL - a permissive site, a site
  whose ``robots.txt`` disallows crawlers (no page request must follow), and a major news site whose
  robots.txt prohibits automated collection. (A *bot-blocked* page is not recorded: every site
  probed that walled the client off with HTTP 401 - Reuters, MarketWatch, Barron's, WSJ - also
  disallowed it in robots.txt, so a polite fetcher never reaches the wall; TD-043.)

The Tavily key never reaches a cassette (the scrubber drops ``Authorization``); the script checks
anyway and deletes a cassette that contains it. The operator's contact address in request headers
is replaced as in the SEC recordings. The script refuses to overwrite an existing cassette
(``--force`` overrides): recorded once.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Final

from pydantic import SecretStr

from ara.config import Settings, load_budgets_config
from ara.errors import AraError
from ara.http import build_async_client, default_user_agent
from ara.ratelimit import ProviderRateLimiter
from scripts.record_sec_cassettes import redact_contact
from tests.cassettes import CassetteMode, cassette_path, play
from tools.provider_http import ProviderGuard
from tools.search_models import SearchResult, WebSearchArgs
from tools.search_normalize import normalize_hits
from tools.search_providers import RawHit
from tools.search_tiers import load_publisher_tiering
from tools.web_fetch import PageFetcher
from tools.web_search import WebSearchTool

__all__ = ["FETCHES", "SEARCHES", "TOOL", "FetchScenario", "SearchScenario", "main"]

TOOL: Final[str] = "web_search"
#: The reference time of the recording; tests that replay it inject the same instant.
RECORDED_AT: Final[datetime] = datetime(2026, 10, 5, 12, 0, tzinfo=UTC)


@dataclass(frozen=True, slots=True)
class SearchScenario:
    """One search cassette: a single-provider call."""

    name: str
    why: str
    args: dict[str, Any]
    settings: dict[str, str] = field(default_factory=dict)
    expect_error: bool = False


@dataclass(frozen=True, slots=True)
class FetchScenario:
    """One fetch cassette: a single page, robots.txt included."""

    name: str
    why: str
    url: str


def _one(provider: str, query: str, **more: Any) -> dict[str, Any]:
    return {"query": query, "providers": [provider], **more}


SEARCHES: Final[tuple[SearchScenario, ...]] = (
    SearchScenario(
        "tavily__basic",
        "Tavily general search: undated results, a mix of publishers",
        _one("tavily", "Microsoft Azure growth fiscal 2026"),
    ),
    SearchScenario(
        "tavily__news_week",
        "Tavily news search over a one-week window: dated (RFC 822) results",
        _one(
            "tavily",
            "Tesla recalls",
            topic="news",
            date_range={"start": "2026-09-28", "end": "2026-10-05"},
        ),
    ),
    SearchScenario(
        "tavily__badkey",
        "Tavily's real answer to an invalid key: HTTP 401",
        _one("tavily", "Microsoft Azure growth fiscal 2026"),
        settings={"tavily_api_key": "invalid"},
        expect_error=True,
    ),
    SearchScenario(
        "duckduckgo__basic",
        "DuckDuckGo HTML results: ten organic results, no dates",
        _one("duckduckgo", "Microsoft Azure growth fiscal 2026"),
    ),
    SearchScenario(
        "duckduckgo__quoted_nonsense",
        "DuckDuckGo's real 'No results found' page for a quoted nonsense phrase, then - after the "
        "tool strips the quotes (its one broadening) - the unrelated results DuckDuckGo gives "
        "the same words unquoted",
        _one("duckduckgo", '"asdkjhqwe zzzxcv unlikelyterm1234 qwertyuiop"'),
    ),
)

FETCHES: Final[tuple[FetchScenario, ...]] = (
    FetchScenario(
        "fetch__example", "no robots.txt (404 = allow all), tiny page", "https://example.com/"
    ),
    FetchScenario(
        "fetch__reddit_disallowed",
        "robots.txt disallows crawlers: no page request may follow",
        "https://www.reddit.com/r/stocks/",
    ),
    FetchScenario(
        "fetch__reuters_disallowed",
        "a major news site whose robots.txt prohibits automated collection",
        "https://www.reuters.com/markets/",
    ),
)


def _surfaced(url: str) -> SearchResult:
    """A SearchResult for ``url``, built by the production normaliser (as a search would)."""
    normalized = normalize_hits(
        [("tavily", [RawHit(url=url, title="surfaced by a search", snippet="")])],
        tiering=load_publisher_tiering(),
        retrieved_at=RECORDED_AT,
        date_range=None,
        limit=1,
    )
    return normalized.results[0]


def _finish(
    path: Any, name: str, why: str, contact: str, secrets: Sequence[SecretStr | None]
) -> str:
    text, replaced = redact_contact(path.read_text(encoding="utf-8"), contact)
    for secret in secrets:
        if secret is not None and secret.get_secret_value() in text:
            path.unlink()
            raise SystemExit(f"{name}: a credential reached the cassette; deleted it")
    path.write_text(text, encoding="utf-8")
    interactions = json.loads(text)["interactions"]
    return (
        f"record {name}: {path.stat().st_size / 1024:.0f} KB, {len(interactions)} request(s), "
        f"{replaced} contact address(es) replaced - {why}"
    )


async def _record(
    searches: Sequence[SearchScenario], fetches: Sequence[FetchScenario], *, force: bool
) -> list[str]:
    base = Settings()
    contact = base.sec_contact_email or "sec-contact@example.invalid"
    limiter = ProviderRateLimiter(load_budgets_config(base.config_dir))
    report: list[str] = []
    for scenario in searches:
        path = cassette_path(TOOL, scenario.name)
        if path.exists() and not force:
            report.append(f"skip   {scenario.name}: exists (recorded once; --force to redo)")
            continue
        settings = base.model_copy(
            update={name: SecretStr(value) for name, value in scenario.settings.items()}
        )
        tool = WebSearchTool.create(settings, limiter=limiter)
        try:
            with play(TOOL, scenario.name, mode=CassetteMode.RECORD):
                try:
                    await tool.run(WebSearchArgs.model_validate(scenario.args))
                except AraError:
                    if not scenario.expect_error:
                        raise
        finally:
            await tool.aclose()
        report.append(_finish(path, scenario.name, scenario.why, contact, [base.tavily_api_key]))
    for fetch in fetches:
        path = cassette_path(TOOL, fetch.name)
        if path.exists() and not force:
            report.append(f"skip   {fetch.name}: exists (recorded once; --force to redo)")
            continue
        client = build_async_client(
            settings=base, user_agent=default_user_agent(base), timeout_s=20.0
        )
        try:
            with play(TOOL, fetch.name, mode=CassetteMode.RECORD):
                fetcher = PageFetcher(client, guard=ProviderGuard("webfetch", limiter=limiter))
                page = await fetcher.fetch(_surfaced(fetch.url))
                report.append(f"       {fetch.name}: status={page.status} http={page.http_status}")
        finally:
            await client.aclose()
        report.append(_finish(path, fetch.name, fetch.why, contact, [base.tavily_api_key]))
    return report


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description="Record the web_search cassettes.")
    parser.add_argument("--force", action="store_true", help="re-record cassettes that exist")
    parser.add_argument("--only", nargs="*", help="scenario names to record (default: all)")
    options = parser.parse_args(argv)

    def wanted(name: str) -> bool:
        return not options.only or name in options.only

    searches = [s for s in SEARCHES if wanted(s.name)]
    fetches = [f for f in FETCHES if wanted(f.name)]
    for line in asyncio.run(_record(searches, fetches, force=options.force)):
        sys.stdout.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
