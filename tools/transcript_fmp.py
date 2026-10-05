"""FMP earnings-call transcripts: the primary source, and an honest 402 on the free plan.

Financial Modeling Prep sells transcripts. ``/stable/earning-call-transcript`` answers HTTP **402**
"Restricted Endpoint: This endpoint is not available under your current subscription" on the free
plan - verified 2026-10-01 (``docs/API_VIABILITY.md`` §5) and again 2026-10-05 for ``MSFT``, with
and without ``year``/``quarter``. The adapter is real and is attempted first because a paid key
would make it the best source; on the free plan it reports *paywalled* and the chain moves on.
Nothing is substituted silently.

**What is verified and what is not.** The 402 is recorded against the live service. The *success*
shape (a list of ``{symbol, quarter, year, date, content}`` rows) is FMP's documented one and cannot
be observed without a paid key, so that path is tested with a synthetic body marked as such
(TD-048). One safety is built in regardless: if a row names a quarter or year, it must equal the
one asked for, otherwise it is a *fiscal-quarter mismatch* and is refused - FMP's fiscal-year
naming for a company is not assumed to match ours.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Final

from ara.config import Settings
from ara.errors import FilingNotFoundError, SchemaValidationError, ToolAuthError
from tools.provider_http import ProviderHttp
from tools.transcript_parse import RawTranscript

__all__ = ["FMP_URL", "TOOL_NAME", "FmpTranscriptAdapter"]

TOOL_NAME: Final[str] = "earnings_transcript"
FMP_URL: Final[str] = "https://financialmodelingprep.com/stable/earning-call-transcript"
_LABEL: Final[str] = "Financial Modeling Prep earnings-call transcript"


class FmpTranscriptAdapter:
    """Fetches a transcript from FMP.

    Args:
        http: Metered HTTP for budget provider ``fmp`` (the same 250/day allowance as T04).
        settings: Where ``FMP_API_KEY`` is read, per request.
    """

    def __init__(self, http: ProviderHttp, settings: Settings) -> None:
        self._http = http
        self._settings = settings

    async def fetch(self, ticker: str, fiscal_year: int, quarter: int) -> RawTranscript:
        """Return the transcript for the fiscal quarter, or raise a typed reason it is unavailable.

        Raises:
            ara.errors.ConfigError: ``FMP_API_KEY`` is unset, or FMP is disabled in the budgets.
            ara.errors.QuotaExhaustedError: The 250/day allowance is spent.
            ara.errors.ToolAuthError: HTTP 402 (paywalled on this plan) or 401/403 (bad key).
            ara.errors.FilingNotFoundError: FMP has no transcript for it, or names another quarter.
            ara.errors.SchemaValidationError: The body was not the documented shape.
        """
        key = self._settings.require_secret(
            "fmp_api_key", "FMP_API_KEY", "Financial Modeling Prep earnings-call transcripts"
        ).get_secret_value()
        response = await self._http.get(
            FMP_URL,
            {"symbol": ticker, "year": str(fiscal_year), "quarter": str(quarter), "apikey": key},
        )
        if response.status_code == 402:
            raise ToolAuthError(
                "FMP's plan does not include earnings-call transcripts (HTTP 402, a paid "
                "endpoint); the free plan cannot supply one",
                tool=TOOL_NAME,
                status_code=402,
            )
        self._http.check(response)
        row = _first_row(self._http.json(response))
        if row is None:
            raise FilingNotFoundError(
                f"FMP has no transcript for {ticker} fiscal {fiscal_year} Q{quarter}",
                tool=TOOL_NAME,
                context={"ticker": ticker},
            )
        _check_period(row, ticker, fiscal_year, quarter)
        return RawTranscript(
            text=str(row["content"]),
            call_date=_parse_date(row.get("date")),
            url=f"{FMP_URL}?symbol={ticker}&year={fiscal_year}&quarter={quarter}",
            label=_LABEL,
        )


def _first_row(payload: Any) -> dict[str, Any] | None:
    if not isinstance(payload, list):
        raise SchemaValidationError(
            "FMP returned a transcript body that is not a list", context={"provider": "fmp"}
        )
    for row in payload:
        if isinstance(row, dict) and isinstance(row.get("content"), str) and row["content"].strip():
            return row
    return None


def _check_period(row: dict[str, Any], ticker: str, fiscal_year: int, quarter: int) -> None:
    """Refuse a row that names a different quarter or year than the one asked for."""
    said_quarter = str(row.get("quarter") or row.get("period") or "").upper().lstrip("Q")
    said_year = row.get("year")
    if (said_quarter and said_quarter != str(quarter)) or (
        said_year is not None and str(said_year) != str(fiscal_year)
    ):
        raise FilingNotFoundError(
            f"fiscal-quarter mismatch: asked for {ticker} {fiscal_year} Q{quarter}, FMP returned "
            f"year={said_year!r} quarter={row.get('quarter') or row.get('period')!r}",
            tool=TOOL_NAME,
            context={"ticker": ticker},
        )


def _parse_date(value: object) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.strip()[:19]).date()
    except ValueError:
        return None
