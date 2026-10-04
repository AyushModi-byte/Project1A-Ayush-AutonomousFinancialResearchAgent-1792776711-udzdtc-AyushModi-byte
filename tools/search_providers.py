"""What every ``web_search`` provider adapter shares, and the Tavily adapter (T02).

An adapter does one job: turn one provider's response into :class:`RawHit` rows - URL, title,
snippet, the provider's *unparsed* date string and its own score - and say how many credits the call
cost. Everything after that (canonical URLs, de-duplication, tiering, date parsing and filtering,
ordering) is shared in :mod:`tools.search_normalize`, so a third provider cannot grow its own idea
of what a duplicate is.

Metering is per provider, inside the adapter, exactly as for T04 (ADR-033): one logical search may
touch Tavily and then DuckDuckGo, and the executor can charge only one provider per call.

**Tavily** (``POST https://api.tavily.com/search``, Bearer key) is the primary: a ranked, cleaned
result set with a publication date for news. The free plan is a monthly *credit* pool (1,000); a
``basic`` search costs 1 credit (observed 2026-10-05), and this adapter never asks for ``advanced``
(2 credits) or ``include_raw_content`` - page text comes from :mod:`tools.web_fetch`, only for pages
a search surfaced. Tavily's own limit statuses (432 plan limit, 433 pay-as-you-go limit) are a spent
allowance, not an outage, and are reported as such.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Final, Literal, Protocol

from ara.config import Settings
from ara.errors import QuotaExhaustedError, SchemaValidationError
from tools.provider_http import ProviderHttp
from tools.search_models import SearchProvider

__all__ = [
    "TAVILY_URL",
    "TOOL_NAME",
    "AdapterOutput",
    "RawHit",
    "SearchAdapter",
    "SearchRequest",
    "TavilyAdapter",
]

TOOL_NAME: Final[str] = "web_search"
TAVILY_URL: Final[str] = "https://api.tavily.com/search"
_TAVILY_PLAN_LIMIT_STATUSES: Final[frozenset[int]] = frozenset({432, 433})
_BASIC_SEARCH_CREDITS: Final[int] = 1


@dataclass(frozen=True, slots=True)
class SearchRequest:
    """One provider-neutral search."""

    query: str
    num_results: int
    topic: Literal["general", "news"] = "general"
    start: date | None = None
    end: date | None = None


@dataclass(frozen=True, slots=True)
class RawHit:
    """One result as a provider returned it, before normalisation."""

    url: str
    title: str
    snippet: str
    published: str | None = None
    score: float | None = None


@dataclass(frozen=True, slots=True)
class AdapterOutput:
    """A provider's hits, what the call cost, and anything worth telling the reader."""

    hits: tuple[RawHit, ...]
    credits_used: int = 0
    notes: tuple[str, ...] = ()


class SearchAdapter(Protocol):
    """The contract the tool depends on."""

    name: SearchProvider

    async def search(self, request: SearchRequest) -> AdapterOutput:
        """Run one search; raise a typed :class:`~ara.errors.ToolError` on failure."""
        ...


class TavilyAdapter:
    """Tavily search (see the module docstring).

    Args:
        http: Metered HTTP for provider ``tavily`` (budget key ``tavily``).
        settings: Where ``TAVILY_API_KEY`` is read, per request, so a missing key is a typed error
            when Tavily is tried and not a crash at construction.
    """

    name: SearchProvider = "tavily"

    def __init__(self, http: ProviderHttp, settings: Settings) -> None:
        self._http = http
        self._settings = settings

    async def search(self, request: SearchRequest) -> AdapterOutput:
        """Search Tavily.

        Raises:
            ara.errors.ConfigError: ``TAVILY_API_KEY`` is unset, or Tavily is disabled in budgets.
            ara.errors.QuotaExhaustedError: The monthly credit pool is spent (locally counted, or
                Tavily's 432/433).
            ara.errors.ToolAuthError: Tavily rejected the key (401/403).
            ara.errors.ToolRateLimitError: HTTP 429.
            ara.errors.SchemaValidationError: The body was not the documented shape.
        """
        key = self._settings.require_secret(
            "tavily_api_key", "TAVILY_API_KEY", "Tavily web search"
        ).get_secret_value()
        body: dict[str, Any] = {
            "query": request.query,
            "max_results": request.num_results,
            "topic": request.topic,
            "search_depth": "basic",
        }
        if request.start is not None:
            body["start_date"] = request.start.isoformat()
        if request.end is not None:
            body["end_date"] = request.end.isoformat()

        response = await self._http.post_json(
            TAVILY_URL,
            body,
            credits=_BASIC_SEARCH_CREDITS,
            headers={"Authorization": f"Bearer {key}"},
        )
        if response.status_code in _TAVILY_PLAN_LIMIT_STATUSES:
            self._http.guard.mark_exhausted(
                f"Tavily reported its plan limit (HTTP {response.status_code})", window="month"
            )
            raise QuotaExhaustedError(
                f"Tavily reported its plan limit exceeded (HTTP {response.status_code}); the free "
                "plan is 1,000 credits per month",
                tool=TOOL_NAME,
                status_code=response.status_code,
                context={"provider": "tavily"},
            )
        self._http.check(response)
        return AdapterOutput(
            hits=_parse_tavily(self._http.json(response)), credits_used=_BASIC_SEARCH_CREDITS
        )


def _parse_tavily(payload: Any) -> tuple[RawHit, ...]:
    """Read Tavily's ``results`` array; a result with no usable URL is skipped, not invented."""
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise SchemaValidationError(
            "Tavily returned a body without a 'results' array", context={"provider": "tavily"}
        )
    hits: list[RawHit] = []
    for row in payload["results"]:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        score = row.get("score")
        published = row.get("published_date")
        hits.append(
            RawHit(
                url=row["url"],
                title=str(row.get("title") or ""),
                snippet=str(row.get("content") or ""),
                published=published if isinstance(published, str) else None,
                score=float(score) if isinstance(score, int | float) else None,
            )
        )
    return tuple(hits)
