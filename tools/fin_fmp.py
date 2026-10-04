"""Financial Modeling Prep adapter - the primary provider for T04 (docs/API_VIABILITY.md section 5).

Everything here is observed behaviour of FMP's ``/stable`` API on the free plan, verified live on
2026-10-05, not documentation recalled:

* Values are **raw currency units** (``revenue: 331839000000``), not thousands or millions.
* Cash outflows are **negative** (``capitalExpenditure: -115948000000``); the metric table flips
  them to the canonical positive-means-spent.
* ``limit`` above 5 answers HTTP **402** "Premium Query Parameter", so the adapter never asks for
  more and says so (``limited_by``) when a caller wanted more.
* An unknown or uncovered symbol also answers **402** - not 404 and not an empty list - with
  "...'symbol' is not available under your current subscription". It is reported as
  :class:`~ara.errors.EntityNotFoundError`, hedged, because the response cannot distinguish a typo
  from a non-US or premium-only company.
* The daily allowance is 250 requests and no rate-limit headers are sent, so the budget governor
  counts locally; a ``429`` or a "limit reach" message marks the provider exhausted.

**Schema drift is expected, and survivable.** A row without a usable ``date`` is skipped and
counted; a field that vanishes from every row is named in ``notes`` ("schema drift suspected");
only a payload with *no* usable row raises :class:`~ara.errors.SchemaValidationError`.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any, Final

from ara.clock import Clock, SystemClock
from ara.config import Settings
from ara.errors import (
    EntityNotFoundError,
    QuotaExhaustedError,
    SchemaValidationError,
    ToolAuthError,
)
from ara.models.enums import Unit
from tools.fin_metrics import NON_GAAP_RATIOS, RATIO_METRICS
from tools.fin_normalize import to_decimal
from tools.fin_providers import (
    PROFILES,
    TOOL_NAME,
    FetchRequest,
    ProviderFetch,
    ProviderHttp,
    RawPeriod,
    RawValue,
    canonical_value,
)

__all__ = ["FMP_MAX_LIMIT", "FmpAdapter"]

BASE_URL: Final[str] = "https://financialmodelingprep.com/stable"
#: ``limit`` ceiling on the free plan (live: 402 above it).
FMP_MAX_LIMIT: Final[int] = 5
_ENDPOINTS: Final[dict[str, str]] = {
    "income": "income-statement",
    "balance": "balance-sheet-statement",
    "cashflow": "cash-flow-statement",
    "ratios": "ratios",
}
_LABEL_PERIOD = re.compile(r"^(?:FY|Q[1-4])$")
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class FmpAdapter:
    """Fetches one statement from FMP and parses it into raw rows.

    Args:
        http: Metered HTTP for provider ``fmp``.
        settings: Supplies ``FMP_API_KEY``.
        clock: Injected time source for ``retrieved_at``.
    """

    profile = PROFILES["fmp"]

    def __init__(
        self, http: ProviderHttp, settings: Settings, *, clock: Clock | None = None
    ) -> None:
        self._http = http
        self._settings = settings
        self._clock = clock or SystemClock()

    async def fetch(self, request: FetchRequest) -> ProviderFetch:
        """Fetch ``request`` from FMP.

        Raises:
            ara.errors.ConfigError: ``FMP_API_KEY`` is unset, or FMP is disabled in the budgets.
            ara.errors.QuotaExhaustedError: The 250/day allowance is spent.
            ara.errors.EntityNotFoundError: FMP has no data for the symbol on this plan.
            ara.errors.ToolAuthError: Bad key, or an endpoint the plan does not include.
            ara.errors.SchemaValidationError: No row of the payload was usable.
        """
        key = self._settings.require_secret(
            "fmp_api_key", "FMP_API_KEY", "Financial Modeling Prep statements"
        ).get_secret_value()
        limit = min(request.count, FMP_MAX_LIMIT)
        endpoint = _ENDPOINTS["ratios" if request.want_ratios else request.statement_type]
        params = {
            "symbol": request.ticker,
            "period": "annual" if request.kind == "annual" else "quarter",
            "limit": str(limit),
        }
        response = await self._http.get(f"{BASE_URL}/{endpoint}", {**params, "apikey": key})
        self._interpret_status(response.status_code, response.text, request)
        self._http.check(response)
        rows = self._rows(self._http.json(response), request)

        fetch = ProviderFetch(
            provider="fmp",
            periods=[],
            requested=request.count,
            url=f"{BASE_URL}/{endpoint}?symbol={request.ticker}&period={params['period']}&limit={limit}",
            retrieved_at=self._clock.now(),
        )
        if request.count > FMP_MAX_LIMIT:
            fetch.limited_by = (
                f"FMP free plan returns at most {FMP_MAX_LIMIT} periods (asked for {request.count})"
            )
        unparseable: set[str] = set()
        fetch.cik = next((str(r["cik"]) for r in rows if str(r.get("cik", "")).isdigit()), None)
        for row in rows:
            period = self._period(row, request, unparseable)
            if period is not None:
                fetch.periods.append(period)
        fetch.salvaged = len(rows) - len(fetch.periods)
        if unparseable:
            fetch.notes.append(
                "FMP sent a non-numeric value for " + ", ".join(sorted(unparseable)) + "; skipped"
            )
        self._note_drift(rows, request, fetch)
        if request.want_ratios:
            _check_yield_units(rows, fetch)
        if not fetch.periods:
            raise SchemaValidationError(
                "FMP returned rows but none had a usable date; the response shape may have changed",
                context={"provider": "fmp", "fields": sorted(rows[0])[:12] if rows else []},
            )
        return fetch

    # ------------------------------------------------------------------ status interpretation
    def _interpret_status(self, status: int, body: str, request: FetchRequest) -> None:
        """Map FMP's overloaded 402/429 onto typed errors, before the generic handling."""
        lowered = body.lower()
        if status == 402:
            if "'symbol'" in lowered or ("symbol" in lowered and "subscription" in lowered):
                raise EntityNotFoundError(
                    f"FMP's free plan has no {request.statement_type} data for {request.ticker!r}: "
                    "the symbol is unknown, non-US, or premium-only",
                    tool=TOOL_NAME,
                    status_code=402,
                    context={"ticker": request.ticker, "provider": "fmp"},
                )
            raise ToolAuthError(
                f"FMP's free plan does not include this request ({_first_sentence(body)})",
                tool=TOOL_NAME,
                status_code=402,
            )
        if status == 429 or "limit reach" in lowered:
            self._http.guard.mark_exhausted("FMP reported its daily limit reached")
            raise QuotaExhaustedError(
                "FMP reported its allowance exhausted (250 requests/day on the free plan)",
                tool=TOOL_NAME,
                status_code=status,
                context={"provider": "fmp"},
            )

    # ------------------------------------------------------------------ parsing
    @staticmethod
    def _rows(payload: Any, request: FetchRequest) -> list[dict[str, Any]]:
        """Return the payload's rows, or raise the right error for a non-list body."""
        if isinstance(payload, dict):
            message = str(payload.get("Error Message") or payload.get("message") or "")
            if "limit" in message.lower():
                raise QuotaExhaustedError(
                    f"FMP reported a limit: {message[:120]}",
                    tool=TOOL_NAME,
                    context={"provider": "fmp"},
                )
            if "api key" in message.lower():
                raise ToolAuthError("FMP rejected the API key", tool=TOOL_NAME, status_code=401)
            raise SchemaValidationError(
                "FMP returned an object where a list of periods was expected",
                context={"provider": "fmp", "keys": sorted(payload)[:8]},
            )
        if not isinstance(payload, list):
            raise SchemaValidationError(
                f"FMP returned {type(payload).__name__}, expected a list of periods",
                context={"provider": "fmp"},
            )
        if not payload:
            raise EntityNotFoundError(
                f"FMP returned no {request.statement_type} periods for {request.ticker!r}",
                tool=TOOL_NAME,
                context={"ticker": request.ticker, "provider": "fmp"},
            )
        return [row for row in payload if isinstance(row, dict)]

    def _period(
        self, row: dict[str, Any], request: FetchRequest, bad_fields: set[str]
    ) -> RawPeriod | None:
        """Parse one row into a :class:`RawPeriod`, or None when its date is unusable.

        Fields present but not numeric are added to ``bad_fields`` and skipped, so one corrupt
        value costs one datapoint, not the period.
        """
        try:
            end = date.fromisoformat(str(row["date"])[:10])
        except (KeyError, ValueError):
            return None
        currency = row.get("reportedCurrency")
        period = RawPeriod(
            end=end,
            label=_label(row),
            currency=currency if isinstance(currency, str) and _CURRENCY.match(currency) else None,
        )
        if request.want_ratios:
            period.values.extend(self._ratio_values(row, bad_fields))
        else:
            for definition in request.metrics:
                if definition.fmp is None or definition.fmp not in row:
                    continue
                value = _decimal(row[definition.fmp], definition.fmp, bad_fields)
                if value is not None:
                    period.values.append(canonical_value(definition, "fmp", value, definition.fmp))
        return period

    @staticmethod
    def _ratio_values(row: dict[str, Any], bad_fields: set[str]) -> list[RawValue]:
        values: list[RawValue] = []
        for metric, field in RATIO_METRICS.items():
            if field not in row:
                continue
            value = _decimal(row[field], field, bad_fields)
            if value is not None:
                values.append(
                    RawValue(
                        metric=metric,
                        value=value,
                        unit=Unit.RATIO,
                        source_field=field,
                        gaap=False if metric in NON_GAAP_RATIOS else None,
                    )
                )
        return values

    @staticmethod
    def _note_drift(
        rows: list[dict[str, Any]], request: FetchRequest, fetch: ProviderFetch
    ) -> None:
        """Name any expected field that no row carries: the signature of a renamed field."""
        if request.want_ratios:
            expected = set(RATIO_METRICS.values())
        else:
            expected = {m.fmp for m in request.metrics if m.fmp}
        present = {name for row in rows for name in row}
        gone = sorted(expected - present)
        if gone:
            fetch.notes.append(
                f"schema drift suspected: FMP returned no value for {', '.join(gone)} in any period"
            )
        if fetch.salvaged:
            fetch.notes.append(f"{fetch.salvaged} FMP row(s) were unusable and skipped")


def _label(row: dict[str, Any]) -> str | None:
    """Build ``FY2025`` / ``FY2025Q3`` from FMP's ``fiscalYear`` and ``period`` if sound."""
    year, period = str(row.get("fiscalYear", "")), str(row.get("period", ""))
    if not (year.isdigit() and len(year) == 4 and _LABEL_PERIOD.match(period)):
        return None
    return f"FY{year}" if period == "FY" else f"FY{year}{period}"


def _decimal(raw: object, field: str, bad_fields: set[str]) -> Decimal | None:
    """Convert a field, recording (not raising on) a value that is present but not a number."""
    try:
        return to_decimal(raw)
    except ValueError:
        bad_fields.add(field)
        return None


def _check_yield_units(rows: list[dict[str, Any]], fetch: ProviderFetch) -> None:
    """Cross-check ``dividendYield`` (a fraction) against ``dividendYieldPercentage`` (percent).

    FMP publishes both in one payload. If a change ever made them disagree by more than the ratio
    rounding, a silent 100x unit error would follow, so it is noted rather than trusted.
    """
    for row in rows:
        fraction = _decimal(row.get("dividendYield"), "dividendYield", set())
        percent = _decimal(row.get("dividendYieldPercentage"), "dividendYieldPercentage", set())
        if fraction is None or percent is None or percent == 0:
            continue
        if abs(fraction * 100 - percent) / abs(percent) > Decimal("0.01"):
            fetch.notes.append(
                "FMP dividendYield and dividendYieldPercentage disagree by more than 1%: "
                "possible unit drift"
            )
            return


def _first_sentence(body: str) -> str:
    return body.strip().split(".")[0][:140]
