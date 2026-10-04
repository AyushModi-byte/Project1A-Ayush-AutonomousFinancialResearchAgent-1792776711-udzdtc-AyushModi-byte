"""GDELT DOC 2.0 fallback for ``web_search`` (T02): news articles with real publication dates.

GDELT's ``ArtList`` mode returns recent news articles - URL, title, ``seendate``
(``YYYYMMDDTHHMMSSZ``), domain - but **no snippet**, so a GDELT result carries an empty excerpt
rather than an invented one. Its value in the chain is a keyless source of *dated* news, which
DuckDuckGo cannot give.

**Status: implemented against the documented schema, disabled by default, not live-verified.** From
the development host every request was answered HTTP 429 (observed 2026-10-05, again at P09), the
documented limit being one request per five seconds, so no cassette of a real response exists. The
budget entry is ``enabled: false`` (``config/budgets.yaml``): the governor refuses the call before
any request, the tool records GDELT as *skipped*, and the chain moves on. Enabling it is a
configuration change plus recording a cassette from a host that is not throttled - ``TD-041``.
"""

from __future__ import annotations

from typing import Any, Final

from ara.errors import SchemaValidationError
from tools.provider_http import ProviderHttp
from tools.search_models import SearchProvider
from tools.search_providers import AdapterOutput, RawHit, SearchRequest

__all__ = ["GDELT_URL", "GdeltAdapter", "parse_gdelt"]

GDELT_URL: Final[str] = "https://api.gdeltproject.org/api/v2/doc/doc"
_MAX_RECORDS: Final[int] = 250


class GdeltAdapter:
    """GDELT DOC 2.0 article search (see the module docstring).

    Args:
        http: Metered HTTP for provider ``gdelt`` (budget key ``gdelt``).
    """

    name: SearchProvider = "gdelt"

    def __init__(self, http: ProviderHttp) -> None:
        self._http = http

    async def search(self, request: SearchRequest) -> AdapterOutput:
        """Search GDELT for news articles.

        Raises:
            ara.errors.ConfigError: GDELT is disabled in ``config/budgets.yaml`` (the default).
            ara.errors.ToolRateLimitError: HTTP 429 (GDELT allows one request per five seconds).
            ara.errors.SchemaValidationError: The body was not the documented shape.
        """
        params = {
            "query": request.query,
            "mode": "ArtList",
            "format": "json",
            "maxrecords": str(min(request.num_results, _MAX_RECORDS)),
            "sort": "DateDesc",
        }
        if request.start is not None:
            params["startdatetime"] = request.start.strftime("%Y%m%d") + "000000"
        if request.end is not None:
            params["enddatetime"] = request.end.strftime("%Y%m%d") + "235959"
        response = await self._http.get(GDELT_URL, params=params)
        self._http.check(response)
        return AdapterOutput(hits=parse_gdelt(self._http.json(response)))


def parse_gdelt(payload: Any) -> tuple[RawHit, ...]:
    """Read GDELT's ``articles`` array; an absent array is an empty search, a bad one an error."""
    if not isinstance(payload, dict):
        raise SchemaValidationError(
            "GDELT returned a body that is not a JSON object", context={"provider": "gdelt"}
        )
    articles = payload.get("articles", [])
    if not isinstance(articles, list):
        raise SchemaValidationError(
            "GDELT 'articles' is not an array", context={"provider": "gdelt"}
        )
    hits: list[RawHit] = []
    for row in articles:
        if not isinstance(row, dict) or not isinstance(row.get("url"), str):
            continue
        seen = row.get("seendate")
        hits.append(
            RawHit(
                url=row["url"],
                title=str(row.get("title") or ""),
                snippet="",
                published=seen if isinstance(seen, str) else None,
            )
        )
    return tuple(hits)
