"""Financial Modeling Prep adapter for ``company_profile`` (T08).

Four ``/stable`` endpoints, all on the free plan *for covered symbols* (observed live 2026-10-06):

* ``profile`` - name, CIK, exchange, sector, industry, description, address, employees, IPO date,
  price, market cap. **The market cap has no date here**, and the description is a provider-written
  summary, not the company's words.
* ``market-capitalization`` - the same market cap **with a date**.
* ``shares-float`` - ``outstandingShares`` and the URL of the SEC filing FMP read it from: the
  share-count source the profile has to cite.
* ``key-executives`` - names, titles and an ``active`` flag. Mixes statutory officers with vice
  presidents and investor-relations staff, and is not dated; ARA-1 dates it by retrieval.

``profile`` is required. The other three are best effort: a symbol FMP does not cover answers HTTP
402 ("Special Endpoint ... not available under your current subscription") on them while still
answering ``profile`` (a real, very recent listing did exactly that), and each failure is a
note, not an error. An unknown symbol answers ``profile`` with ``[]`` (HTTP 200).
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Final

from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import (
    AraError,
    EntityNotFoundError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
)
from tools.provider_http import ProviderHttp

__all__ = [
    "BASE_URL",
    "TOOL_NAME",
    "FmpExecutive",
    "FmpProfile",
    "FmpProfileAdapter",
    "fmp_get",
]

TOOL_NAME: Final[str] = "company_profile"
BASE_URL: Final[str] = "https://financialmodelingprep.com/stable"


@dataclass(frozen=True, slots=True)
class FmpExecutive:
    """One row of ``key-executives``."""

    name: str
    title: str
    active: bool


@dataclass(slots=True)
class FmpProfile:
    """Everything FMP gave for one symbol, parsed; absent means FMP did not say."""

    retrieved_at: datetime
    url: str
    symbol: str
    name: str | None = None
    cik: str | None = None
    exchange: str | None = None
    sector: str | None = None
    industry: str | None = None
    description: str | None = None
    currency: str | None = None
    price: float | None = None
    market_cap: float | None = None
    market_cap_date: date | None = None
    employees: int | None = None
    ipo_date: date | None = None
    street: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None
    outstanding_shares: int | None = None
    shares_date: date | None = None
    shares_source_url: str | None = None
    executives: tuple[FmpExecutive, ...] = ()
    notes: list[str] = field(default_factory=list)


async def fmp_get(http: ProviderHttp, endpoint: str, params: dict[str, str], subject: str) -> Any:
    """One metered FMP ``/stable`` GET with FMP's overloaded statuses mapped to typed errors.

    ``subject`` is the symbol (or symbols) the call is about, for messages. Shared with the peer
    adapter (:mod:`tools.peer_fmp`), so the 402 and limit rules live in one place.

    Raises:
        ara.errors.EntityNotFoundError: HTTP 402 naming the symbol (unknown, non-US or premium).
        ara.errors.ToolAuthError: Any other HTTP 402 (an endpoint the plan excludes) or a bad key.
        ara.errors.QuotaExhaustedError: HTTP 429 or a "limit reach" body; the provider is marked
            exhausted.
    """
    response = await http.get(f"{BASE_URL}/{endpoint}", params)
    body = response.text.lower()
    if response.status_code == 402:
        if "symbol" in body and "subscription" in body:
            raise EntityNotFoundError(
                f"FMP's free plan has no {endpoint} data for {subject!r}: the symbol is "
                "unknown, non-US, or premium-only",
                tool=TOOL_NAME,
                status_code=402,
                context={"ticker": subject, "provider": "fmp"},
            )
        raise ToolAuthError(
            f"FMP's free plan does not include {endpoint}", tool=TOOL_NAME, status_code=402
        )
    if response.status_code == 429 or "limit reach" in body:
        http.guard.mark_exhausted("FMP reported its daily limit reached")
        raise QuotaExhaustedError(
            "FMP reported its allowance exhausted (250 requests/day on the free plan)",
            tool=TOOL_NAME,
            status_code=response.status_code,
            context={"provider": "fmp"},
        )
    http.check(response)
    return http.json(response)


class FmpProfileAdapter:
    """Fetches and parses a company's FMP profile bundle.

    Args:
        http: Metered HTTP for provider ``fmp`` (each of the four requests is counted).
        settings: Supplies ``FMP_API_KEY``.
        clock: Stamps ``retrieved_at``.
    """

    def __init__(
        self, http: ProviderHttp, settings: Settings, *, clock: Clock | None = None
    ) -> None:
        self._http = http
        self._settings = settings
        self._clock = clock or SystemClock()

    async def fetch(self, symbol: str) -> FmpProfile:
        """Fetch the bundle for ``symbol``.

        Raises:
            ara.errors.ConfigError: ``FMP_API_KEY`` is unset, or FMP is disabled in the budgets.
            ara.errors.QuotaExhaustedError: The 250/day allowance is spent.
            ara.errors.EntityNotFoundError: FMP has no profile for the symbol.
            ara.errors.ToolAuthError: Bad key, or a plan that excludes the profile endpoint.
            ara.errors.SchemaValidationError: The profile payload was not the documented shape.
        """
        key = self._settings.require_secret(
            "fmp_api_key", "FMP_API_KEY", "Financial Modeling Prep company profile"
        ).get_secret_value()
        profile_row = await self._profile(symbol, key)
        out = _parse_profile(symbol, profile_row, self._clock.now())
        rest = await asyncio.gather(
            self._optional("market-capitalization", symbol, key),
            self._optional("shares-float", symbol, key),
            self._optional("key-executives", symbol, key),
        )
        for label, rows, note in rest:
            if note:
                out.notes.append(note)
            if rows:
                _APPLY[label](out, rows)
        return out

    # ------------------------------------------------------------------------- requests
    async def _get(self, endpoint: str, symbol: str, key: str) -> Any:
        return await fmp_get(self._http, endpoint, {"symbol": symbol, "apikey": key}, symbol)

    async def _profile(self, symbol: str, key: str) -> dict[str, Any]:
        payload = await self._get("profile", symbol, key)
        if isinstance(payload, dict):
            raise SchemaValidationError(
                "FMP returned an object where a list was expected for the profile",
                context={"provider": "fmp", "keys": sorted(payload)[:8]},
            )
        if not isinstance(payload, list) or not payload:
            raise EntityNotFoundError(
                f"FMP has no profile for {symbol!r}",
                tool=TOOL_NAME,
                context={"ticker": symbol, "provider": "fmp"},
            )
        row = payload[0]
        if not isinstance(row, dict):
            raise SchemaValidationError("FMP profile row is not an object")
        return row

    async def _optional(
        self, endpoint: str, symbol: str, key: str
    ) -> tuple[str, list[dict[str, Any]], str | None]:
        """One best-effort endpoint: its rows, or a note saying why there are none."""
        try:
            payload = await self._get(endpoint, symbol, key)
        except (EntityNotFoundError, ToolAuthError):
            return endpoint, [], f"FMP's free plan did not return {endpoint} for {symbol}"
        except AraError as exc:
            if isinstance(exc, QuotaExhaustedError):
                raise
            return endpoint, [], f"FMP {endpoint} failed: {type(exc).__name__}"
        rows = [r for r in payload if isinstance(r, dict)] if isinstance(payload, list) else []
        return endpoint, rows, None if rows else f"FMP returned no {endpoint} rows for {symbol}"


# ================================================================================ parsing
def _text(value: Any) -> str | None:
    return str(value).strip() or None if value not in (None, "") else None


def _number(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number > 0 else None


def _date(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _parse_profile(symbol: str, row: dict[str, Any], now: datetime) -> FmpProfile:
    employees = _number(row.get("fullTimeEmployees"))
    cik = _text(row.get("cik"))
    return FmpProfile(
        retrieved_at=now,
        url=f"{BASE_URL}/profile?symbol={symbol}",
        symbol=symbol,
        name=_text(row.get("companyName")),
        cik=f"{int(cik):010d}" if cik and cik.isdigit() else None,
        exchange=_text(row.get("exchange")),
        sector=_text(row.get("sector")),
        industry=_text(row.get("industry")),
        description=_text(row.get("description")),
        currency=_text(row.get("currency")),
        price=_number(row.get("price")),
        market_cap=_number(row.get("marketCap")),
        employees=int(employees) if employees else None,
        ipo_date=_date(row.get("ipoDate")),
        street=_text(row.get("address")),
        city=_text(row.get("city")),
        state=_text(row.get("state")),
        postal_code=_text(row.get("zip")),
        country=_text(row.get("country")),
    )


def _apply_market_cap(out: FmpProfile, rows: list[dict[str, Any]]) -> None:
    row = rows[0]
    value = _number(row.get("marketCap"))
    if value is not None:
        out.market_cap = value
        out.market_cap_date = _date(row.get("date"))


def _apply_shares(out: FmpProfile, rows: list[dict[str, Any]]) -> None:
    row = rows[0]
    shares = _number(row.get("outstandingShares"))
    out.outstanding_shares = int(shares) if shares else None
    out.shares_date = _date(row.get("date"))
    out.shares_source_url = _text(row.get("source"))


def _apply_executives(out: FmpProfile, rows: list[dict[str, Any]]) -> None:
    people: list[FmpExecutive] = []
    for row in rows:
        name, title = _text(row.get("name")), _text(row.get("title"))
        if name and title:
            people.append(FmpExecutive(name, title, row.get("active") is not False))
    out.executives = tuple(people)


_APPLY = {
    "market-capitalization": _apply_market_cap,
    "shares-float": _apply_shares,
    "key-executives": _apply_executives,
}
