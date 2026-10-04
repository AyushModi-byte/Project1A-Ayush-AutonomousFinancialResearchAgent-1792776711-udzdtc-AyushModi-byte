"""Yahoo Finance adapter for T04: **unofficial, low-reliability** (ADR-032; API_VIABILITY §14).

This reads the same ``fundamentals-timeseries`` endpoint the ``yfinance`` package wraps, directly
with ``httpx``. The package was not adopted because it brings pandas, numpy and a
browser-impersonating HTTP stack for what is one unauthenticated JSON request, and because it
would bypass this project's User-Agent, pacing, quota and cassette machinery (ADR-014: every client
is an ``httpx.AsyncClient``).

What is *not* promised, and is therefore marked on every datapoint (``official=False``, tier 2
behind FMP by provider priority): Yahoo publishes no terms for this endpoint, no rate limit and no
schema. Observed on 2026-10-05 and handled here:

* It answers an honest ``ARA-1`` User-Agent with data, and a generic one with HTTP 429.
* Only about **4 annual** and **5 quarterly** periods come back; a longer request is reported as
  ``limited_by``.
* **Period ends are snapped to the month end**: Apple's 27 Sep 2025 is ``2025-09-30``, NVIDIA's
  25 Jan 2026 is ``2026-01-31``. The adapter keeps Yahoo's date as ``reported_period_end`` and lets
  the period resolver join it to the exact date from another provider; ``exact_dates=False`` stops
  its dates from being used to infer a 52/53-week calendar.
* An unknown symbol is an **empty HTTP 200** (series with a ``meta`` and no data), reported as
  :class:`~ara.errors.EntityNotFoundError`.
* Each value carries both ``raw`` and a display string (``"331.84B"``); the display scale is kept as
  ``reported_scale`` and cross-checked against ``raw`` so a magnitude error cannot pass silently.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Final

from ara.clock import Clock, SystemClock
from ara.errors import EntityNotFoundError, SchemaValidationError
from tools.fin_metrics import MetricDef
from tools.fin_normalize import display_consistent, parse_scaled_number, to_decimal
from tools.fin_providers import (
    PROFILES,
    TOOL_NAME,
    FetchRequest,
    ProviderFetch,
    ProviderHttp,
    RawPeriod,
    canonical_value,
)

__all__ = ["YahooAdapter"]

BASE_URL: Final[str] = (
    "https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries"
)
#: A fixed window (2015-01-01 to 2050-01-01) rather than one derived from the clock: the request is
#: then identical on every run, which is what lets a recorded cassette match it. The upper bound
#: matters: a ``period2`` in the year 2100 returns the *same empty 200* as an unknown symbol
#: (observed 2026-10-05), so a too-generous window would make every company look nonexistent.
PERIOD1: Final[str] = "1420070400"
PERIOD2: Final[str] = "2524608000"
_PERIOD_TYPE: Final[dict[str, str]] = {"annual": "12M", "quarterly": "3M"}


class YahooAdapter:
    """Fetches fundamentals from Yahoo's unauthenticated timeseries endpoint.

    Args:
        http: Metered HTTP for provider ``yahoo`` (carrying the honest ``User-Agent``).
        clock: Injected time source.
    """

    profile = PROFILES["yahoo"]

    def __init__(self, http: ProviderHttp, *, clock: Clock | None = None) -> None:
        self._http = http
        self._clock = clock or SystemClock()

    async def fetch(self, request: FetchRequest) -> ProviderFetch:
        """Fetch ``request`` from Yahoo.

        Raises:
            ara.errors.EntityNotFoundError: Yahoo returned no series for the symbol.
            ara.errors.SchemaValidationError: The payload is not a timeseries result.
            ara.errors.ToolRateLimitError: HTTP 429 (Yahoo throttles quickly).
        """
        prefix = "annual" if request.kind == "annual" else "quarterly"
        by_type = {f"{prefix}{m.yahoo}": m for m in request.metrics if m.yahoo}
        params = {"type": ",".join(by_type), "period1": PERIOD1, "period2": PERIOD2}
        response = await self._http.get(f"{BASE_URL}/{request.ticker}", params)
        self._http.check(response)
        results = _results(self._http.json(response))

        fetch = ProviderFetch(
            provider="yahoo",
            periods=[],
            requested=request.count,
            url=f"{BASE_URL}/{request.ticker}?type={params['type']}",
            retrieved_at=self._clock.now(),
        )
        periods: dict[date, RawPeriod] = {}
        inconsistent: set[str] = set()
        any_data = False
        for entry in results:
            type_name = _type_name(entry)
            definition = by_type.get(type_name) if type_name else None
            rows = entry.get(type_name) if type_name else None
            if definition is None or not isinstance(rows, list):
                continue
            for row in rows:
                if self._add(periods, definition, row, request, inconsistent):
                    any_data = True
        if not any_data:
            raise EntityNotFoundError(
                f"Yahoo Finance returned no {request.statement_type} data for {request.ticker!r}",
                tool=TOOL_NAME,
                context={"ticker": request.ticker, "provider": "yahoo"},
            )
        fetch.periods = [periods[end] for end in sorted(periods, reverse=True)[: request.count]]
        if len(periods) < request.count:
            fetch.limited_by = (
                f"Yahoo's free fundamentals returned {len(periods)} {request.kind} period(s) "
                f"(asked for {request.count})"
            )
        if inconsistent:
            fetch.notes.append(
                "raw value and display string disagreed for "
                + ", ".join(sorted(inconsistent))
                + "; the raw value was used"
            )
        fetch.notes.append(
            "Yahoo Finance is unofficial: no published terms, limits or schema; period ends are "
            "snapped to month end"
        )
        return fetch

    @staticmethod
    def _add(
        periods: dict[date, RawPeriod],
        definition: MetricDef,
        row: Any,
        request: FetchRequest,
        inconsistent: set[str],
    ) -> bool:
        """Parse one observation into its period; False when the row is empty or off-kind."""
        if not isinstance(row, dict) or row.get("periodType") != _PERIOD_TYPE[request.kind]:
            return False
        try:
            end = date.fromisoformat(str(row["asOfDate"]))
            reported = row["reportedValue"]
            value = to_decimal(reported["raw"])
        except (KeyError, TypeError, ValueError):
            return False
        if value is None:
            return False
        period = periods.setdefault(end, RawPeriod(end=end))
        currency = row.get("currencyCode")
        if period.currency is None and isinstance(currency, str) and len(currency) == 3:
            period.currency = currency
        display = reported.get("fmt")
        scale, text = None, None
        if isinstance(display, str):
            text = display
            try:
                scale = parse_scaled_number(display)[1]
            except ValueError:
                scale = None
            if not display_consistent(value, display):
                inconsistent.add(definition.name)
        period.values.append(
            canonical_value(
                definition,
                "yahoo",
                value,
                f"{'annual' if request.kind == 'annual' else 'quarterly'}{definition.yahoo}",
                reported_scale=scale,
                as_reported=text,
            )
        )
        return True


def _results(payload: Any) -> list[dict[str, Any]]:
    """Return the ``timeseries.result`` list, or raise for a payload that is not one."""
    series = payload.get("timeseries") if isinstance(payload, dict) else None
    if not isinstance(series, dict):
        raise SchemaValidationError(
            "Yahoo returned a body with no 'timeseries' object; the endpoint may have changed",
            context={"provider": "yahoo"},
        )
    error = series.get("error")
    if error:
        raise SchemaValidationError(
            f"Yahoo reported an error: {str(error)[:120]}", context={"provider": "yahoo"}
        )
    result = series.get("result")
    if not isinstance(result, list):
        raise SchemaValidationError(
            "Yahoo timeseries had no 'result' list", context={"provider": "yahoo"}
        )
    return [item for item in result if isinstance(item, dict)]


def _type_name(entry: dict[str, Any]) -> str | None:
    """The series' type name from its ``meta``, e.g. ``annualTotalRevenue``."""
    meta = entry.get("meta")
    types = meta.get("type") if isinstance(meta, dict) else None
    return types[0] if isinstance(types, list) and types and isinstance(types[0], str) else None
