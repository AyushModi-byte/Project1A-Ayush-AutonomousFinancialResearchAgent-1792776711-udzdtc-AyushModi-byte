"""DuckDuckGo fallback for ``web_search`` (T02): the keyless HTML endpoint, parsed with the stdlib.

The prompt names "the DuckDuckGo library" (the ``duckduckgo-search`` / ``ddgs`` package). That
package is a wrapper over this same endpoint and brings a heavy dependency set for ~60 lines of
parsing, so ARA-1 calls the endpoint directly through the shared ``httpx`` client, where the budget
governor, the rate limiter and the cassettes already apply (ADR-032, ADR-027, ADR-039).

What this fallback can and cannot do, stated so a caller is not surprised:

* **No API contract.** The page is HTML for browsers; DuckDuckGo publishes no schema or quota. The
  parser reads the stable class names (``result__a``, ``result__snippet``, ``result--ad``) and a
  layout change fails *loudly* (:class:`~ara.errors.SchemaValidationError`: results present, none
  parseable) rather than returning an empty list that looks like "nothing found".
* **No publication dates.** A result arrives with a title, URL and snippet only. With a
  ``date_range`` the normaliser therefore drops DuckDuckGo hits as undated and says so.
* **A bot challenge is not "no results".** Heavy use is answered with a challenge page; that is
  reported as the provider being unavailable so the chain moves on.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Final
from urllib.parse import parse_qs, unquote, urlsplit

from ara.errors import SchemaValidationError, ToolUnavailableError
from tools.provider_http import ProviderHttp
from tools.search_models import SearchProvider
from tools.search_providers import TOOL_NAME, AdapterOutput, RawHit, SearchRequest

__all__ = ["DDG_URL", "DuckDuckGoAdapter", "parse_ddg_html"]

DDG_URL: Final[str] = "https://html.duckduckgo.com/html/"
_NO_RESULTS_MARKERS: Final[tuple[str, ...]] = ("No results.", "no-results")
_CHALLENGE_MARKERS: Final[tuple[str, ...]] = ("anomaly-modal", "Unfortunately, bots use DuckDuckGo")


class DuckDuckGoAdapter:
    """DuckDuckGo HTML search (see the module docstring).

    Args:
        http: Metered HTTP for provider ``duckduckgo`` (budget key ``duckduckgo``).
    """

    name: SearchProvider = "duckduckgo"

    def __init__(self, http: ProviderHttp) -> None:
        self._http = http

    async def search(self, request: SearchRequest) -> AdapterOutput:
        """Search DuckDuckGo and return up to ``request.num_results`` organic results.

        Raises:
            ara.errors.ToolUnavailableError: A bot challenge, or an HTTP 5xx.
            ara.errors.ToolRateLimitError: HTTP 429.
            ara.errors.SchemaValidationError: Result markup was present but none was parseable.
        """
        response = await self._http.get(DDG_URL, params={"q": request.query})
        # A challenge is answered 202 with a page; it must be recognised before the generic status
        # check, which would call it an "unexpected HTTP 202".
        if response.status_code == 202 or any(m in response.text for m in _CHALLENGE_MARKERS):
            raise ToolUnavailableError(
                "DuckDuckGo served a bot challenge instead of results", tool=TOOL_NAME
            )
        self._http.check(response)
        text = response.text
        hits = parse_ddg_html(text)
        if not hits and "result__a" in text:
            raise SchemaValidationError(
                "DuckDuckGo returned result markup the parser could not read; the page layout "
                "has probably changed",
                context={"provider": "duckduckgo"},
            )
        notes = ("DuckDuckGo supplies no publication dates",) if hits else ()
        return AdapterOutput(hits=hits[: request.num_results], notes=notes)


class _ResultParser(HTMLParser):
    """Collect ``(href, title, snippet)`` triples from DuckDuckGo's result blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[dict[str, str]] = []
        self._open: dict[str, str] | None = None
        self._capture: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        classes = (values.get("class") or "").split()
        if tag == "div" and "result" in classes:
            self._open = {
                "href": "",
                "title": "",
                "snippet": "",
                "ad": "1" if "result--ad" in classes else "",
            }
            self.rows.append(self._open)
        if self._open is None or tag != "a":
            return
        if "result__a" in classes:
            self._open["href"] = values.get("href") or ""
            self._capture = "title"
        elif "result__snippet" in classes:
            self._capture = "snippet"

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self._capture = None

    def handle_data(self, data: str) -> None:
        if self._open is not None and self._capture is not None:
            self._open[self._capture] += data

    def organic(self) -> list[dict[str, str]]:
        """Rows that have a link, excluding ads."""
        return [row for row in self.rows if row["href"] and not row["ad"]]


def parse_ddg_html(text: str) -> tuple[RawHit, ...]:
    """Parse a DuckDuckGo HTML results page into hits (ads and link-less blocks skipped)."""
    parser = _ResultParser()
    parser.feed(text)
    parser.close()
    hits: list[RawHit] = []
    for row in parser.organic():
        url = _unwrap(row["href"])
        if url is None:
            continue
        hits.append(
            RawHit(
                url=url,
                title=" ".join(row["title"].split()),
                snippet=" ".join(row["snippet"].split()),
            )
        )
    return tuple(hits)


def _unwrap(href: str) -> str | None:
    """Return the target URL, resolving DuckDuckGo's ``/l/?uddg=`` redirect wrapper."""
    link = "https:" + href if href.startswith("//") else href
    parts = urlsplit(link)
    if parts.path.startswith("/l/") or parts.hostname == "duckduckgo.com":
        target = parse_qs(parts.query).get("uddg")
        return unquote(target[0]) if target else None
    return link if parts.scheme in {"http", "https"} else None
