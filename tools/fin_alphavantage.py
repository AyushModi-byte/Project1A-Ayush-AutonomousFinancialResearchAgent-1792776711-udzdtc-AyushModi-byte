"""Alpha Vantage adapter for T04: optional, and honest about its tiny allowance (API_VIABILITY §7).

The free tier is **25 requests/day** and statements cost one request *each* (income, balance and
cash flow are separate functions), so a ratios request costs two. No key is configured for this
project and ``config/budgets.yaml`` ships Alpha Vantage ``enabled: false``; the adapter works the
moment both are changed, and until then raises a typed error that the chain treats as "skip".

Behaviour recorded from the live API on 2026-10-05:

* Every figure is a **string**, and a missing one is the string ``"None"``.
* Errors arrive as **HTTP 200** with a one-key JSON object - ``Information`` (rate limit or the demo
  key), ``Note`` (older rate-limit wording) or ``Error Message`` (bad symbol) - never a 4xx. Reading
  such a body as data is the classic way to "succeed" with nothing, so the keys are checked first.
* The public ``demo`` key answers only for IBM; any other symbol gets an ``Information`` message
  saying so. That is how the cassettes were recorded without a personal key.
* Capital expenditure and dividends are **positive** here (unlike FMP and Yahoo): the canonical
  sign.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Final

from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import (
    DataQualityError,
    EntityNotFoundError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
)
from tools.fin_normalize import to_decimal
from tools.fin_providers import (
    PROFILES,
    TOOL_NAME,
    FetchRequest,
    ProviderFetch,
    ProviderHttp,
    RawPeriod,
    canonical_value,
)

__all__ = ["AlphaVantageAdapter"]

BASE_URL: Final[str] = "https://www.alphavantage.co/query"
_FUNCTIONS: Final[dict[str, str]] = {
    "income": "INCOME_STATEMENT",
    "balance": "BALANCE_SHEET",
    "cashflow": "CASH_FLOW",
}
_CURRENCY = re.compile(r"^[A-Z]{3}$")
_LIMIT_WORDS = (
    "rate limit",
    "requests per day",
    "call frequency",
    "api call volume",
    "25 requests",
)


class AlphaVantageAdapter:
    """Fetches statements from Alpha Vantage.

    Args:
        http: Metered HTTP for provider ``alphavantage``.
        settings: Supplies ``ALPHAVANTAGE_API_KEY``.
        clock: Injected time source.
    """

    profile = PROFILES["alphavantage"]

    def __init__(
        self, http: ProviderHttp, settings: Settings, *, clock: Clock | None = None
    ) -> None:
        self._http = http
        self._settings = settings
        self._clock = clock or SystemClock()

    async def fetch(self, request: FetchRequest) -> ProviderFetch:
        """Fetch each statement ``request`` needs (one request per statement).

        Raises:
            ara.errors.ConfigError: No key configured, or the provider is disabled in the budgets.
            ara.errors.QuotaExhaustedError: Alpha Vantage reported its allowance used up.
            ara.errors.ToolAuthError: The demo key was used for a symbol other than IBM, or the key
                was rejected.
            ara.errors.EntityNotFoundError: No such symbol.
        """
        key = self._settings.require_secret(
            "alphavantage_api_key", "ALPHAVANTAGE_API_KEY", "Alpha Vantage statements"
        ).get_secret_value()
        statements = [s for s in _FUNCTIONS if any(m.statement == s for m in request.metrics)]
        functions = "+".join(_FUNCTIONS[s] for s in statements)
        fetch = ProviderFetch(
            provider="alphavantage",
            periods=[],
            requested=request.count,
            url=f"{BASE_URL}?function={functions}&symbol={request.ticker}",
            retrieved_at=self._clock.now(),
        )
        periods: dict[date, RawPeriod] = {}
        for statement in statements:
            response = await self._http.get(
                BASE_URL,
                {"function": _FUNCTIONS[statement], "symbol": request.ticker, "apikey": key},
            )
            self._http.check(response)
            reports = self._reports(self._http.json(response), request)
            for row in reports:
                self._add(periods, row, statement, request)
        if not periods:
            raise DataQualityError(
                f"Alpha Vantage returned no usable {request.kind} {request.statement_type} periods "
                f"for {request.ticker!r}",
                context={"provider": "alphavantage"},
            )
        fetch.periods = [periods[end] for end in sorted(periods, reverse=True)[: request.count]]
        if len(periods) < request.count:
            fetch.limited_by = f"Alpha Vantage returned {len(periods)} {request.kind} period(s)"
        return fetch

    def _reports(self, payload: Any, request: FetchRequest) -> list[dict[str, Any]]:
        """Return the report rows, translating Alpha Vantage's 200-with-a-message errors."""
        if not isinstance(payload, dict):
            raise SchemaValidationError(
                "Alpha Vantage returned a non-object body", context={"provider": "alphavantage"}
            )
        if "annualReports" not in payload and "quarterlyReports" not in payload:
            self._raise_message(payload, request)
        rows = payload.get("annualReports" if request.kind == "annual" else "quarterlyReports")
        if not isinstance(rows, list):
            raise SchemaValidationError(
                "Alpha Vantage payload had no report list for this period kind",
                context={"provider": "alphavantage", "keys": sorted(payload)[:6]},
            )
        return [row for row in rows if isinstance(row, dict)]

    def _raise_message(self, payload: dict[str, Any], request: FetchRequest) -> None:
        """Raise the typed error for an ``Information`` / ``Note`` / ``Error Message`` body."""
        message = str(payload.get("Information") or payload.get("Note") or "")
        lowered = message.lower()
        if "demo" in lowered:
            raise ToolAuthError(
                "Alpha Vantage's public demo key serves only IBM; configure ALPHAVANTAGE_API_KEY",
                tool=TOOL_NAME,
                context={"provider": "alphavantage"},
            )
        if any(word in lowered for word in _LIMIT_WORDS):
            self._http.guard.mark_exhausted("Alpha Vantage reported its allowance used up")
            raise QuotaExhaustedError(
                "Alpha Vantage reported its allowance exhausted (25 requests/day on the free tier)",
                tool=TOOL_NAME,
                context={"provider": "alphavantage"},
            )
        if "invalid api" in lowered or "apikey" in lowered:
            raise ToolAuthError(
                "Alpha Vantage rejected the API key", tool=TOOL_NAME, status_code=401
            )
        if payload.get("Error Message") or not payload:
            raise EntityNotFoundError(
                f"Alpha Vantage has no data for {request.ticker!r}",
                tool=TOOL_NAME,
                context={"ticker": request.ticker, "provider": "alphavantage"},
            )
        raise SchemaValidationError(
            "Alpha Vantage answered with an unrecognised message instead of statements",
            context={"provider": "alphavantage", "keys": sorted(payload)[:6]},
        )

    @staticmethod
    def _add(
        periods: dict[date, RawPeriod], row: dict[str, Any], statement: str, request: FetchRequest
    ) -> None:
        """Merge one report row's metrics for ``statement`` into its period."""
        try:
            end = date.fromisoformat(str(row["fiscalDateEnding"]))
        except (KeyError, ValueError):
            return
        period = periods.setdefault(end, RawPeriod(end=end))
        currency = row.get("reportedCurrency")
        if period.currency is None and isinstance(currency, str) and _CURRENCY.match(currency):
            period.currency = currency
        for definition in request.metrics:
            if definition.statement != statement or definition.alphavantage is None:
                continue
            try:
                value = to_decimal(row.get(definition.alphavantage))
            except ValueError:
                continue
            if value is not None:
                period.values.append(
                    canonical_value(definition, "alphavantage", value, definition.alphavantage)
                )
