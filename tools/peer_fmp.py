"""FMP's peer list and batch market capitalisation for ``peer_comparison`` (T09).

Two ``/stable`` endpoints, both on the free plan (observed live 2026-10-06):

* ``stock-peers?symbol=`` - FMP's own peer list for a symbol: ``symbol``, ``companyName``,
  ``price``, ``mktCap`` (undated). FMP does not say how it picks them (for Microsoft it returned
  Apple, Alphabet, Fortinet, GoDaddy and DigitalOcean), so they are *candidates*, never selected on
  FMP's say-so: SEC's SIC and the market-cap evidence decide.
* ``market-capitalization-batch?symbols=A,B,C`` - **dated** market caps for many symbols in one
  request (one request, not one per candidate: the free allowance is 250 a day).

(``company-screener`` and ``batch-quote-short`` answer HTTP 402 on the free plan; which is why
candidates are not enumerated by market cap.)
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Final

from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import SchemaValidationError
from tools.profile_fmp import BASE_URL, fmp_get
from tools.provider_http import ProviderHttp

__all__ = ["FmpPeerAdapter", "FmpPeerRow", "MarketCaps"]

_MAX_SYMBOLS: Final[int] = 40


@dataclass(frozen=True, slots=True)
class FmpPeerRow:
    """One row of FMP's peer list."""

    ticker: str
    name: str | None
    market_cap: float | None


@dataclass(slots=True)
class MarketCaps:
    """Dated market caps by ticker, and the request that produced them."""

    retrieved_at: datetime
    url: str
    caps: dict[str, tuple[float, date | None]] = field(default_factory=dict)


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


class FmpPeerAdapter:
    """Fetches FMP's peer list and batch market caps.

    Args:
        http: Metered HTTP for provider ``fmp`` (each request is counted).
        settings: Supplies ``FMP_API_KEY``.
        clock: Stamps ``retrieved_at``.
    """

    def __init__(
        self, http: ProviderHttp, settings: Settings, *, clock: Clock | None = None
    ) -> None:
        self._http = http
        self._settings = settings
        self._clock = clock or SystemClock()

    def _key(self) -> str:
        return self._settings.require_secret(
            "fmp_api_key", "FMP_API_KEY", "Financial Modeling Prep peers"
        ).get_secret_value()

    async def peers(self, symbol: str) -> tuple[list[FmpPeerRow], datetime, str]:
        """FMP's peer list for ``symbol`` (possibly empty), when it was fetched, and the URL.

        Raises:
            ara.errors.ConfigError: ``FMP_API_KEY`` is unset, or FMP is disabled in the budgets.
            ara.errors.QuotaExhaustedError: The 250/day allowance is spent.
            ara.errors.EntityNotFoundError: FMP has no peers for the symbol on this plan.
            ara.errors.SchemaValidationError: The payload was not a list.
        """
        payload = await fmp_get(
            self._http, "stock-peers", {"symbol": symbol, "apikey": self._key()}, symbol
        )
        if not isinstance(payload, list):
            raise SchemaValidationError(
                "FMP returned something other than a list for stock-peers",
                context={"provider": "fmp"},
            )
        rows: list[FmpPeerRow] = []
        for row in payload:
            ticker = str(row.get("symbol", "")).strip().upper() if isinstance(row, dict) else ""
            if ticker and ticker != symbol:
                name = row.get("companyName")
                rows.append(
                    FmpPeerRow(ticker, str(name) if name else None, _positive(row.get("mktCap")))
                )
        return rows, self._clock.now(), f"{BASE_URL}/stock-peers?symbol={symbol}"

    async def market_caps(self, symbols: Sequence[str]) -> MarketCaps:
        """Dated market caps for up to 40 symbols in one request. Unknown symbols are omitted.

        Raises:
            ara.errors.QuotaExhaustedError: The allowance is spent.
            ara.errors.EntityNotFoundError: FMP's plan does not cover the request.
            ara.errors.SchemaValidationError: The payload was not a list.
        """
        wanted = list(dict.fromkeys(s.upper() for s in symbols))[:_MAX_SYMBOLS]
        joined = ",".join(wanted)
        payload = await fmp_get(
            self._http,
            "market-capitalization-batch",
            {"symbols": joined, "apikey": self._key()},
            joined,
        )
        if not isinstance(payload, list):
            raise SchemaValidationError(
                "FMP returned something other than a list for market-capitalization-batch",
                context={"provider": "fmp"},
            )
        out = MarketCaps(
            retrieved_at=self._clock.now(),
            url=f"{BASE_URL}/market-capitalization-batch?symbols={joined}",
        )
        for row in payload:
            if not isinstance(row, dict):
                continue
            cap = _positive(row.get("marketCap"))
            if cap is None:
                continue
            stamp: date | None
            try:
                stamp = date.fromisoformat(str(row.get("date"))[:10])
            except ValueError:
                stamp = None
            out.caps[str(row.get("symbol", "")).upper()] = (cap, stamp)
        return out
