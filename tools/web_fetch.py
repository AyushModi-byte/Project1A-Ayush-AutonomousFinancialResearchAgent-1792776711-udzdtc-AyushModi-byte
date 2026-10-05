"""``fetch_page`` for ``web_search`` (T02): read a page a search surfaced, politely and boundedly.

A search result carries a snippet; sometimes the claim needs the page. This helper fetches it, with
four commitments that are the whole point of it:

* **Only pages a search surfaced.** :meth:`PageFetcher.fetch` takes a
  :class:`~tools.search_models.SearchResult`, not a string. The agent cannot be pointed at an
  arbitrary URL, and a page's tier and publisher come from the result that surfaced it.
* **robots.txt is respected, on every hop.** The origin's ``robots.txt`` is read (once per origin
  per fetcher) and a disallowed path is *not requested* - the result is ``robots_disallowed`` with a
  note. Per RFC 9309 a 4xx on ``robots.txt`` means "no rules"; a 5xx or an unreachable host means
  "assume disallowed", because guessing the other way is the discourteous error. Redirects are
  followed by hand (at most :data:`MAX_REDIRECTS`) precisely so the robots check applies to the
  *destination*, not just the first URL.
* **Bounded.** A byte cap (the body is read as a stream and abandoned at the cap), a character cap
  on the extracted text, and a wall-clock cap per fetch. Anything cut is marked ``truncated``.
* **Blocked is a result, not a crash.** A page that answers 403/429/503 or serves a bot challenge is
  ``blocked`` with a note, never retried and never worked around (no header spoofing): the caller
  moves on to another surfaced page, as the prompt specifies ("bot-blocked pages -> skip with
  note").

Text extraction is the standard library's ``html.parser`` (ADR-027, ADR-039): ``bs4`` is not a
dependency, and what is wanted - readable body text without scripts, navigation and chrome - needs
no selector engine.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from datetime import datetime
from html.parser import HTMLParser
from typing import Final, Literal
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx
from pydantic import Field

from ara.cache import SqliteCache, cache_key
from ara.clock import Clock, SystemClock
from ara.models.base import AraModel
from tools.provider_http import ProviderGuard
from tools.search_models import SearchResult
from tools.search_providers import TOOL_NAME
from tools.search_tiers import PublisherTiering, TierBasis
from tools.search_urls import canonicalize_url, host_of
from tools.sec_html import decode_html

__all__ = [
    "MAX_REDIRECTS",
    "ROBOTS_AGENT",
    "FetchedPage",
    "PageFetcher",
    "PageStatus",
    "extract_text",
]

PageStatus = Literal["ok", "robots_disallowed", "blocked", "not_html", "http_error", "unreachable"]
#: The product token matched against ``User-Agent:`` groups in robots.txt.
ROBOTS_AGENT: Final[str] = "ARA-1"
MAX_REDIRECTS: Final[int] = 3
CACHE_CLASS: Final[str] = "web_page"
_BLOCK_STATUSES: Final[frozenset[int]] = frozenset({401, 403, 429, 503, 999})
_CHALLENGE_MARKERS: Final[tuple[str, ...]] = (
    "Just a moment...",
    "cf-browser-verification",
    "Attention Required! | Cloudflare",
    "Verify you are human",
    "Are you a robot",
)
_SKIP_TAGS: Final[frozenset[str]] = frozenset(
    {"script", "style", "noscript", "svg", "template", "nav", "header", "footer", "aside", "form"}
)
_BLOCK_TAGS: Final[frozenset[str]] = frozenset(
    {"p", "div", "section", "article", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6"}
)
_SPACES = re.compile(r"[ \t\r\f\v]+")


@dataclass(frozen=True, slots=True)
class _Target:
    """What the fetcher needs to know about a page it was asked to read."""

    url: str
    canonical_url: str
    publisher: str
    tier: int
    tier_basis: TierBasis


class FetchedPage(AraModel):
    """The outcome of fetching one surfaced page. ``text`` is empty unless ``status == "ok"``."""

    url: str
    canonical_url: str
    final_url: str | None = Field(default=None, description="After redirects, if different.")
    status: PageStatus
    publisher: str
    tier: int = Field(ge=1, le=5)
    tier_basis: TierBasis
    title: str = ""
    text: str = ""
    truncated: bool = False
    http_status: int | None = None
    retrieved_at: datetime
    note: str | None = Field(default=None, description="Why a page was skipped, or what was cut.")
    from_cache: bool = False


class _TextExtractor(HTMLParser):
    """Readable body text and the ``<title>``, skipping scripts, styles and page chrome."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self._skip = 0
        self._in_title = False
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _SKIP_TAGS:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK_TAGS:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skip:
            self._parts.append(data)

    def text(self) -> str:
        """Lines of whitespace-normalised text, blank lines dropped."""
        lines = (_SPACES.sub(" ", line).strip() for line in "".join(self._parts).split("\n"))
        return "\n".join(line for line in lines if line)


def extract_text(html: str) -> tuple[str, str]:
    """Return ``(title, body_text)`` extracted from an HTML document."""
    parser = _TextExtractor()
    parser.feed(html)
    parser.close()
    return " ".join(parser.title.split()), parser.text()


class PageFetcher:
    """Fetches surfaced pages (see the module docstring).

    Args:
        client: The shared :class:`httpx.AsyncClient`. Redirects are followed by this class, so the
            client's own ``follow_redirects`` setting is ignored.
        guard: Metering for budget provider ``webfetch`` - our own politeness cap, not a provider
            limit - covering robots.txt reads and page requests alike.
        clock: Stamps ``retrieved_at``.
        cache: Optional; a successful page is reused for the ``web_page`` TTL.
        max_bytes: Body read cap.
        max_chars: Extracted-text cap.
        timeout_s: Wall-clock cap for one page including its robots.txt read and redirects.
    """

    def __init__(
        self,
        client: httpx.AsyncClient,
        *,
        guard: ProviderGuard | None = None,
        clock: Clock | None = None,
        cache: SqliteCache | None = None,
        user_agent: str = ROBOTS_AGENT,
        max_bytes: int = 1_000_000,
        max_chars: int = 20_000,
        timeout_s: float = 20.0,
    ) -> None:
        self._client = client
        self._guard = guard or ProviderGuard("webfetch")
        self._clock = clock or SystemClock()
        self._cache = cache
        self._headers = {"User-Agent": user_agent, "Accept": "text/html,text/plain;q=0.8"}
        self._max_bytes = max_bytes
        self._max_chars = max_chars
        self._timeout_s = timeout_s
        self._robots: dict[str, RobotFileParser | None] = {}

    async def fetch(self, result: SearchResult) -> FetchedPage:
        """Fetch the page behind a search result; never raises for a page-level failure.

        Raises:
            ara.errors.QuotaExhaustedError: The local fetch allowance is spent.
            ara.errors.ConfigError: ``webfetch`` is disabled in ``config/budgets.yaml``.
        """
        return await self._fetch_target(
            _Target(
                result.url, result.canonical_url, result.publisher, result.tier, result.tier_basis
            )
        )

    async def fetch_allowlisted(self, url: str, *, tiering: PublisherTiering) -> FetchedPage:
        """Fetch a URL an operator has reviewed and listed in ``config/transcript_sources.yaml``.

        The one door besides :meth:`fetch`. It exists because an issuer's own transcript page is
        known in advance from a reviewed template, not surfaced by a search, and spending a search
        credit to rediscover it would be waste. **Callers must pass only URLs from reviewed
        configuration**; everything else - robots.txt, caps, metering, caching - is identical.

        Raises:
            ValueError: ``url`` is not an ``http(s)`` URL with a host.
            ara.errors.QuotaExhaustedError: The local fetch allowance is spent.
            ara.errors.ConfigError: ``webfetch`` is disabled in ``config/budgets.yaml``.
        """
        host = host_of(url)
        decision = tiering.tier_for(host)
        return await self._fetch_target(
            _Target(url, canonicalize_url(url), host, decision.tier, decision.basis)
        )

    async def _fetch_target(self, result: _Target) -> FetchedPage:
        key = cache_key(TOOL_NAME + ".fetch", {"url": result.canonical_url})
        if self._cache is not None:
            hit = self._cache.get(key)
            if hit is not None:
                return FetchedPage.model_validate({**hit.payload, "from_cache": True})
        try:
            async with asyncio.timeout(self._timeout_s):
                page = await self._fetch(result)
        except TimeoutError:
            page = self._page(result, "unreachable", note=f"timed out after {self._timeout_s:g}s")
        if self._cache is not None and page.status == "ok":
            self._cache.set(
                key,
                tool=TOOL_NAME + ".fetch",
                payload=page.model_dump(mode="json"),
                cache_class=CACHE_CLASS,
            )
        return page

    # ------------------------------------------------------------------ internals
    async def _fetch(self, result: _Target) -> FetchedPage:
        url = result.url
        for _hop in range(MAX_REDIRECTS + 1):
            allowed, why = await self._allowed(url)
            if not allowed:
                return self._page(result, "robots_disallowed", note=why, final=url)
            await self._guard.before()
            try:
                async with self._client.stream(
                    "GET", url, headers=self._headers, follow_redirects=False
                ) as response:
                    self._guard.after()
                    if response.is_redirect and "location" in response.headers:
                        url = urljoin(url, response.headers["location"])
                        continue
                    return await self._read(result, response, url)
            except httpx.TimeoutException:
                return self._page(result, "unreachable", note="request timed out", final=url)
            except httpx.TransportError as exc:
                return self._page(
                    result, "unreachable", note=f"could not connect ({type(exc).__name__})"
                )
        return self._page(result, "http_error", note=f"more than {MAX_REDIRECTS} redirects")

    async def _read(self, result: _Target, response: httpx.Response, url: str) -> FetchedPage:
        status = response.status_code
        if status in _BLOCK_STATUSES:
            return self._page(
                result, "blocked", status, f"bot-blocked or refused (HTTP {status}); skipped", url
            )
        if status != 200:
            return self._page(result, "http_error", status, f"HTTP {status}", url)
        kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
        if kind not in {"text/html", "application/xhtml+xml", "text/plain", ""}:
            return self._page(result, "not_html", status, f"content type {kind!r}", url)

        body = bytearray()
        capped = False
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) >= self._max_bytes:
                capped = True
                del body[self._max_bytes :]
                break
        charset = response.charset_encoding
        html = decode_html(bytes(body), declared=charset)
        if any(marker in html[:4000] for marker in _CHALLENGE_MARKERS):
            return self._page(result, "blocked", status, "served a bot challenge; skipped", url)
        title, text = extract_text(html)
        notes: list[str] = []
        if capped:
            notes.append(f"body cut at {self._max_bytes} bytes")
        if len(text) > self._max_chars:
            text = text[: self._max_chars].rsplit(" ", 1)[0] + "…"
            notes.append(f"text cut at {self._max_chars} characters")
        return self._page(
            result,
            "ok",
            status,
            "; ".join(notes) or None,
            url,
            title=title,
            text=text,
            truncated=bool(notes),
        )

    async def _allowed(self, url: str) -> tuple[bool, str | None]:
        """Whether robots.txt lets us request ``url``, and the reason when it does not."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        if origin not in self._robots:
            self._robots[origin] = await self._load_robots(origin)
        rules = self._robots[origin]
        if rules is None:
            return False, "robots.txt could not be read (server error); assumed disallowed"
        if rules.can_fetch(ROBOTS_AGENT, url):
            return True, None
        return False, f"robots.txt at {origin} disallows this path for {ROBOTS_AGENT}"

    async def _load_robots(self, origin: str) -> RobotFileParser | None:
        """Fetch and parse robots.txt; ``None`` means unreadable (treated as disallow-all)."""
        parser = RobotFileParser()
        await self._guard.before()
        try:
            response = await self._client.get(
                f"{origin}/robots.txt", headers=self._headers, follow_redirects=True
            )
        except httpx.HTTPError:
            self._guard.after()
            return None
        self._guard.after()
        if response.status_code >= 500:
            return None
        if response.status_code != 200:
            parser.parse([])  # RFC 9309: 4xx means "no rules"; everything is allowed.
            return parser
        parser.parse(response.text.splitlines())
        return parser

    def _page(
        self,
        result: _Target,
        status: PageStatus,
        http_status: int | None = None,
        note: str | None = None,
        final: str | None = None,
        *,
        title: str = "",
        text: str = "",
        truncated: bool = False,
    ) -> FetchedPage:
        return FetchedPage(
            url=result.url,
            canonical_url=result.canonical_url,
            final_url=final if final and final != result.url else None,
            status=status,
            publisher=result.publisher,
            tier=result.tier,
            tier_basis=result.tier_basis,
            title=title,
            text=text,
            truncated=truncated,
            http_status=http_status,
            retrieved_at=self._clock.now(),
            note=note,
        )
