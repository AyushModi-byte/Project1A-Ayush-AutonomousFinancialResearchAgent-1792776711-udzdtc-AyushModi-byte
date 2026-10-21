"""The EDGAR HTTP client: every request SEC sees from ARA-1 goes through here (SEC-003; T01).

Three obligations, each enforced here rather than left to a caller to remember:

**Identify yourself.** SEC's access policy mandates a descriptive ``User-Agent`` with a contact
address and answers ``403`` without one (docs/API_VIABILITY.md §2). The header is built once from
``SEC_CONTACT_EMAIL`` at construction — which raises :class:`~ara.errors.ConfigError` if the email
is unset, *before* a single request exists — and is then attached to **every request explicitly**,
not inherited from whatever :class:`httpx.AsyncClient` was injected. An injected client built
without a ``User-Agent`` therefore cannot cause an undeclared request.

**Stay under the published rate.** SEC's ceiling is 10 requests/second across all machines sharing
an IP (same document). Each physical request takes a permit from the shared per-provider bucket, and
construction refuses a bucket configured above the ceiling, so the cap cannot be raised by editing
YAML. The executor charges one permit per *logical* call; a call here makes several requests
(ticker map, submissions, the document), which is why pacing must also happen per request.

**Say what went wrong, precisely.** SEC reports an undeclared User-Agent and an exceeded rate limit
both as ``403``, with different bodies. They are opposite problems — one is a permanent
configuration fault, the other clears in seconds — so conflating them would either retry a request
that can never succeed or abandon one that would. The mapping is by status code first and by the
body's own wording second, and is covered by a test per branch.

Nothing here retries. Retry policy belongs to the executor's hook (ERR-001, P33); this module only
classifies, so the policy has accurate input.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from typing import Any, Final

import httpx

from ara.cache import SqliteCache, cache_key
from ara.clock import Clock, SystemClock
from ara.config import Settings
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
from ara.http import build_async_client
from ara.ratelimit import ProviderRateLimiter, Sleeper, TokenBucket
from tools.sec_html import decode_html
from tools.sec_index import (
    CompanyRef,
    FilingRecord,
    OlderFile,
    Submissions,
    first_filing_date,
    older_files,
    optional_text,
    parse_address,
    parse_filing_block,
    parse_tickers,
    tickers_from_cache,
    tickers_to_cache,
)

__all__ = [
    "MAX_DOCUMENT_BYTES",
    "SEC_DEFAULT_RPS",
    "SEC_PROVIDER",
    "SEC_PUBLISHED_RPS",
    "TOOL_NAME",
    "CompanyRef",
    "EdgarClient",
    "FilingRecord",
    "Submissions",
]

TOOL_NAME: Final[str] = "sec_filing_search"
#: Budget key in ``config/budgets.yaml``.
SEC_PROVIDER: Final[str] = "sec"
#: SEC's published ceiling (docs/API_VIABILITY.md §2, DOC: sec.gov Internet Security Policy).
#: A configured rate above this is refused rather than honoured.
SEC_PUBLISHED_RPS: Final[float] = 10.0
#: Rate applied when no shared limiter paces ``sec``: half the ceiling, matching
#: ``config/budgets.yaml``. A client with no limiter must still be polite, not unpaced.
SEC_DEFAULT_RPS: Final[float] = 5.0
#: Hard cap on a downloaded document, in bytes. The largest filing checked (MSFT FY2026 10-K) is
#: 8.6 MB; 30 MB leaves ample headroom while still bounding memory against a pathological response.
MAX_DOCUMENT_BYTES: Final[int] = 30 * 1024 * 1024

_ARCHIVES = "https://www.sec.gov/Archives/edgar/data"
_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
_SUBMISSIONS_URL = "https://data.sec.gov/submissions"
_FACTS_URL = "https://data.sec.gov/api/xbrl"

_TICKER_TTL_S: Final[float] = 7 * 86400.0
_RATE_LIMIT_BODY = re.compile(r"rate threshold|too many requests|exceed(?:ed)? .{0,30}rate", re.I)
_UNDECLARED_BODY = re.compile(r"undeclared|user[- ]agent", re.I)


class EdgarClient:
    """Paced, identified, error-classifying access to SEC EDGAR.

    Args:
        settings: Supplies the contact email for the ``User-Agent``.
        http: An :class:`httpx.AsyncClient` to use — injected so tests replay cassettes. When
            ``None`` one is built lazily from :func:`ara.http.build_async_client` and owned (and
            closed) by this object.
        limiter: Shared per-provider limiter. Its ``sec`` bucket must not exceed
            :data:`SEC_PUBLISHED_RPS`. When absent, or when it does not pace ``sec``, the client
            paces itself at :data:`SEC_DEFAULT_RPS` rather than going out unpaced.
        sleeper: Waiter for that self-pacing bucket; injected so tests never sleep for real.
        cache: Optional store for the ticker map and filing indexes. A cache failure degrades to a
            live fetch, never to an error.
        clock: Injected time source.
        timeout_s: Per-request timeout for a client this object builds.
        max_document_bytes: Cap on a downloaded document.

    Raises:
        ara.errors.ConfigError: If ``SEC_CONTACT_EMAIL`` is unset, or the ``sec`` bucket is paced
            faster than SEC publishes.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx.AsyncClient | None = None,
        limiter: ProviderRateLimiter | None = None,
        cache: SqliteCache | None = None,
        clock: Clock | None = None,
        sleeper: Sleeper | None = None,
        timeout_s: float = 45.0,
        max_document_bytes: int = MAX_DOCUMENT_BYTES,
    ) -> None:
        self._settings = settings
        self._user_agent = settings.sec_user_agent()  # raises ConfigError before any request
        self._http = http
        self._owns_http = http is None
        self._limiter = limiter
        self._cache = cache
        self._clock = clock or SystemClock()
        self._timeout_s = timeout_s
        self._max_document_bytes = max_document_bytes
        self._tickers: tuple[float, dict[str, CompanyRef]] | None = None
        self._check_rate_ceiling()
        # Chosen once, so every request is paced by exactly one bucket and there is no path that
        # sends unpaced: the shared one when it paces ``sec``, otherwise a private one.
        self._pacer: Callable[[], Awaitable[float]]
        if limiter is not None and limiter.paced(SEC_PROVIDER):
            self._pacer = partial(limiter.acquire, SEC_PROVIDER)
        else:
            own = TokenBucket(
                SEC_DEFAULT_RPS, clock=self._clock, sleeper=sleeper, name="sec (client default)"
            )
            self._pacer = own.acquire

    # =========================================================================== lifecycle
    @property
    def user_agent(self) -> str:
        """Return the ``User-Agent`` attached to every request."""
        return self._user_agent

    async def aclose(self) -> None:
        """Close the underlying client if this object created it."""
        if self._http is not None and self._owns_http:
            await self._http.aclose()
            self._http = None

    def _check_rate_ceiling(self) -> None:
        """Refuse a limiter configured faster than SEC allows."""
        bucket = None if self._limiter is None else self._limiter.bucket(SEC_PROVIDER)
        if bucket is not None and bucket.rate_per_second > SEC_PUBLISHED_RPS:
            raise ConfigError(
                f"the {SEC_PROVIDER!r} rate limit is {bucket.rate_per_second:g} requests/second "
                f"but SEC's published ceiling is {SEC_PUBLISHED_RPS:g} (docs/API_VIABILITY.md §2); "
                "exceeding it gets the IP blocked for 10 minutes.",
                context={"configured": bucket.rate_per_second, "ceiling": SEC_PUBLISHED_RPS},
            )

    def _client(self) -> httpx.AsyncClient:
        """Return the HTTP client, building the owned one on first use."""
        if self._http is None:
            self._http = build_async_client(
                settings=self._settings, user_agent=self._user_agent, timeout_s=self._timeout_s
            )
        return self._http

    def _headers(self) -> dict[str, str]:
        """Return the headers every request carries, whatever the injected client defaults to."""
        return {"User-Agent": self._user_agent, "Accept-Encoding": "gzip, deflate"}

    async def _pace(self) -> None:
        """Take a permit before a physical request, from whichever bucket this client uses."""
        await self._pacer()

    # =========================================================================== transport
    async def get_json(self, url: str) -> Any:
        """GET ``url`` and parse the JSON body.

        Raises:
            ara.errors.ToolError: A classified subclass for every non-200 outcome (see
                :meth:`_classify_status`).
            ara.errors.SchemaValidationError: If the body is not JSON.
        """
        await self._pace()
        try:
            response = await self._client().get(url, headers=self._headers())
        except httpx.TimeoutException as exc:
            raise ToolTimeoutError(
                f"SEC did not answer within the timeout for {_short(url)}", tool=TOOL_NAME
            ) from exc
        except httpx.TransportError as exc:
            raise ToolUnavailableError(
                f"could not reach SEC for {_short(url)}: {type(exc).__name__}", tool=TOOL_NAME
            ) from exc
        self._classify_status(response.status_code, response.headers, response.text[:600], url)
        try:
            return response.json()
        except ValueError as exc:
            raise SchemaValidationError(
                f"SEC returned a non-JSON body for {_short(url)}", context={"url": _short(url)}
            ) from exc

    async def get_document(self, url: str) -> tuple[str, bytes]:
        """Stream a filing document and return ``(decoded text, raw bytes)``.

        Streamed so the size cap is enforced *while* downloading: a hostile or broken response is
        abandoned at the cap instead of being buffered whole. The cap applies to decoded bytes, so a
        compression bomb is bounded too.

        Raises:
            ara.errors.DataQualityError: If the document exceeds the cap.
            ara.errors.ToolError: A classified subclass for every non-200 outcome.
        """
        await self._pace()
        try:
            async with self._client().stream("GET", url, headers=self._headers()) as response:
                if response.status_code != 200:
                    body = (await response.aread())[:600].decode("utf-8", "replace")
                    self._classify_status(response.status_code, response.headers, body, url)
                declared = response.headers.get("content-length")
                if declared is not None and declared.isdigit() and int(declared) > self._cap():
                    raise self._too_large(url, int(declared))
                chunks: list[bytes] = []
                received = 0
                async for chunk in response.aiter_bytes():
                    received += len(chunk)
                    if received > self._cap():
                        raise self._too_large(url, received)
                    chunks.append(chunk)
                charset = response.charset_encoding
        except httpx.TimeoutException as exc:
            raise ToolTimeoutError(
                f"SEC did not finish sending {_short(url)} within the timeout", tool=TOOL_NAME
            ) from exc
        except httpx.TransportError as exc:
            raise ToolUnavailableError(
                f"connection to SEC failed while fetching {_short(url)}: {type(exc).__name__}",
                tool=TOOL_NAME,
            ) from exc
        raw = b"".join(chunks)
        return decode_html(raw, declared=charset), raw

    def _cap(self) -> int:
        return self._max_document_bytes

    def _too_large(self, url: str, size: int) -> DataQualityError:
        return DataQualityError(
            f"{_short(url)} is at least {size / 1_048_576:.1f} MB, over the "
            f"{self._max_document_bytes / 1_048_576:.0f} MB cap; use the XBRL numeric fallback "
            "instead of parsing it",
            context={"url": _short(url), "bytes": size, "cap": self._max_document_bytes},
        )

    @staticmethod
    def _classify_status(status: int, headers: Mapping[str, str], body: str, url: str) -> None:
        """Raise the typed error for a non-success status; return for 200.

        403 is the one status SEC overloads: the same code means "you did not identify yourself"
        and "you are going too fast", and the body is the only thing that tells them apart.
        """
        if status == 200:
            return
        retry_after = _retry_after(headers)
        where = _short(url)
        if status == 429 or (status == 403 and _RATE_LIMIT_BODY.search(body)):
            raise ToolRateLimitError(
                f"SEC rate-limited the request for {where} (HTTP {status}); the rate cap must "
                "hold the request rate under 10/s — back off before retrying",
                tool=TOOL_NAME,
                status_code=status,
                retry_after_s=retry_after,
            )
        if status in {401, 403}:
            hint = (
                "SEC treats the request as an undeclared automated tool; check SEC_CONTACT_EMAIL"
                if _UNDECLARED_BODY.search(body)
                else "SEC refused the request"
            )
            raise ToolAuthError(
                f"{hint} (HTTP {status} for {where})", tool=TOOL_NAME, status_code=status
            )
        if status == 404:
            raise FilingNotFoundError(
                f"SEC has no resource at {where} (HTTP 404)", tool=TOOL_NAME, status_code=404
            )
        if status >= 500:
            raise ToolUnavailableError(
                f"SEC returned HTTP {status} for {where}",
                tool=TOOL_NAME,
                status_code=status,
                retry_after_s=retry_after,
            )
        raise ToolError(
            f"unexpected HTTP {status} from SEC for {where}", tool=TOOL_NAME, status_code=status
        )

    # =========================================================================== resolution
    async def resolve_ticker(self, ticker: str) -> CompanyRef:
        """Resolve a ticker to its registrant using SEC's own company-tickers file.

        The mapping comes from SEC and nowhere else: a CIK guessed by a language model is how a
        report ends up describing the wrong company (PRD §14).

        Raises:
            ara.errors.EntityNotFoundError: If SEC lists no registrant under that ticker — a typo, a
                private company, a very recent listing, or a non-SEC filer.
        """
        wanted = ticker.strip().upper()
        mapping = await self._ticker_map()
        for candidate in (wanted, wanted.replace(".", "-")):
            if candidate in mapping:
                return mapping[candidate]
        raise EntityNotFoundError(
            f"SEC lists no registrant with ticker {wanted!r}. It may be mistyped, a private "
            "company, too newly listed to appear yet, or a filer outside SEC's registry.",
            tool=TOOL_NAME,
            context={"ticker": wanted},
        )

    async def tickers(self) -> dict[str, CompanyRef]:
        """Return the SEC ticker registry (ticker to registrant), cached like ``resolve_ticker``.

        The public form of the lookup table the query analyzer builds its entity resolver from.
        """
        return await self._ticker_map()

    async def _ticker_map(self) -> dict[str, CompanyRef]:
        """Return ticker → registrant, from memory, the cache, or SEC (in that order)."""
        now = self._clock.monotonic()
        if self._tickers is not None and now - self._tickers[0] < _TICKER_TTL_S:
            return self._tickers[1]
        key = cache_key("sec_company_tickers", {})
        cached = self._cache_read(key)
        mapping = tickers_from_cache(cached) if cached is not None else None
        if mapping is None:
            payload = await self.get_json(_TICKERS_URL)
            mapping = parse_tickers(payload)
            self._cache_write(key, "sec_company_tickers", tickers_to_cache(mapping))
        self._tickers = (now, mapping)
        return mapping

    # =========================================================================== filing index
    async def submissions(
        self,
        cik: str,
        *,
        year: int | None = None,
        accession: str | None = None,
    ) -> Submissions:
        """Return identity facts and the filing index for ``cik``.

        SEC's ``recent`` block holds roughly the latest thousand filings; older ones are paged into
        separate files. Those are fetched only when the lookup could need them — a requested year or
        accession older than the recent window — so the ordinary "latest 10-K" call costs one
        request.

        Raises:
            ara.errors.EntityNotFoundError: If SEC has no submissions file for ``cik``.
        """
        padded = f"{int(cik):010d}"
        key = cache_key("sec_submissions", {"cik": padded})
        document = self._cache_read(key)
        if document is None:
            try:
                document = await self.get_json(f"{_SUBMISSIONS_URL}/CIK{padded}.json")
            except FilingNotFoundError as exc:
                raise EntityNotFoundError(
                    f"SEC has no submissions record for CIK {padded}",
                    tool=TOOL_NAME,
                    context={"cik": padded},
                ) from exc
            self._cache_write(key, "sec_submissions_index", document)
        filings = list(parse_filing_block(document.get("filings", {}).get("recent", {})))
        for older in older_files(document):
            if self._needs_older(older, year, accession):
                page = await self.get_json(f"{_SUBMISSIONS_URL}/{older.name}")
                filings.extend(parse_filing_block(page))
        return Submissions(
            cik=padded,
            name=str(document.get("name", "")),
            sic=optional_text(document.get("sic")),
            sic_description=optional_text(document.get("sicDescription")),
            fiscal_year_end=optional_text(document.get("fiscalYearEnd")),
            exchanges=tuple(str(item) for item in document.get("exchanges", []) if item),
            tickers=tuple(str(item) for item in document.get("tickers", []) if item),
            filings=tuple(filings),
            first_filing_date=first_filing_date(document),
            business_address=parse_address(document.get("addresses", {}).get("business")),
            state_of_incorporation=optional_text(document.get("stateOfIncorporation")),
            entity_type=optional_text(document.get("entityType")),
            former_names=tuple(
                str(item["name"])
                for item in document.get("formerNames", [])
                if isinstance(item, Mapping) and item.get("name")
            ),
        )

    @staticmethod
    def _needs_older(older: OlderFile, year: int | None, accession: str | None) -> bool:
        """Return True when an archived index page could contain the wanted filing."""
        if accession is not None:
            # The two digits after the first dash are the filing year; EDGAR starts in 1994.
            two_digits = int(accession[11:13])
            filing_year = 1900 + two_digits if two_digits >= 94 else 2000 + two_digits
            return older.filing_from.year <= filing_year <= older.filing_to.year
        if year is not None:
            # A 10-K for period year Y is filed in Y or Y+1, so either filing year can hold it.
            return older.filing_from.year <= year + 1 and older.filing_to.year >= year
        return False

    # =========================================================================== documents
    def document_url(self, cik: str, accession: str, primary_document: str) -> str:
        """Return the Archives URL of a filing's primary document."""
        return f"{_ARCHIVES}/{int(cik)}/{accession.replace('-', '')}/{primary_document}"

    async def fetch_filing(self, cik: str, record: FilingRecord) -> tuple[str, str, bytes]:
        """Download a filing's primary document.

        Returns:
            ``(url, decoded text, raw bytes)``.

        Raises:
            ara.errors.FilingNotFoundError: If the index row names no primary document, or SEC has
                no document at its address.
        """
        if not record.primary_document:
            raise FilingNotFoundError(
                f"filing {record.accession} lists no primary document; filings before about 2001 "
                "exist on EDGAR only as a single plain-text submission this tool does not read",
                tool=TOOL_NAME,
                context={"accession": record.accession},
            )
        url = self.document_url(cik, record.accession, record.primary_document)
        text, raw = await self.get_document(url)
        return url, text, raw

    # =========================================================================== XBRL
    async def company_facts(self, cik: str) -> Mapping[str, Any]:
        """Return the ``companyfacts`` payload: every tagged fact the company has filed."""
        payload = await self.get_json(f"{_FACTS_URL}/companyfacts/CIK{int(cik):010d}.json")
        if not isinstance(payload, Mapping):
            raise SchemaValidationError("companyfacts payload is not an object")
        return payload

    async def company_concept(
        self, cik: str, concept: str, *, taxonomy: str = "us-gaap"
    ) -> Mapping[str, Any]:
        """Return the ``companyconcept`` payload for one tag — far smaller than ``companyfacts``."""
        url = f"{_FACTS_URL}/companyconcept/CIK{int(cik):010d}/{taxonomy}/{concept}.json"
        payload = await self.get_json(url)
        if not isinstance(payload, Mapping):
            raise SchemaValidationError("companyconcept payload is not an object")
        return payload

    # =========================================================================== cache plumbing
    def _cache_read(self, key: str) -> dict[str, Any] | None:
        """Read a fresh cache entry; a cache failure is a miss, never an error."""
        if self._cache is None:
            return None
        try:
            entry = self._cache.get(key)
        except CacheError:
            return None
        return None if entry is None else entry.payload

    def _cache_write(self, key: str, cache_class: str, payload: Mapping[str, Any]) -> None:
        """Store a payload; a cache failure costs a refetch later, so it is swallowed."""
        if self._cache is None:
            return
        try:
            self._cache.set(key, tool=TOOL_NAME, payload=payload, cache_class=cache_class)
        except CacheError:
            return


# =============================================================================== module helpers
def _short(url: str) -> str:
    """Return the path of ``url`` for messages, dropping the host and any query."""
    return url.split("//", 1)[-1].split("?", 1)[0]


def _retry_after(headers: Mapping[str, str]) -> float | None:
    """Parse a ``Retry-After`` header expressed in seconds, if present."""
    raw = headers.get("retry-after")
    if raw is not None and raw.strip().isdigit():
        return float(raw.strip())
    return None
