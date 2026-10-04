"""What every T04 provider adapter shares: profiles, metering, HTTP, and the raw-row contract.

An adapter does one job: turn one provider's payload into :class:`RawPeriod` rows of
:class:`RawValue` — already in canonical *sign* and base units, tagged with the provider's own field
name. Everything after that (aligning periods across providers, labelling them, deriving ratios,
reconciling) is shared in :mod:`tools.fin_assemble`, so a fourth provider cannot grow its own
slightly different idea of a fiscal year.

**Metering is per provider, inside the adapter.** One logical ``financial_data_api`` call may touch
FMP, SEC and Yahoo, and the executor can only charge one provider per call. Charging FMP at the
executor would bill a 250-per-day allowance for a call that never reached FMP, and refuse an
XBRL-only call because FMP is spent. So the tool declares no executor-level provider, and each
adapter asks its own :class:`ProviderGuard` before every request — the same budget governor and rate
limiter, charged exactly when a request is made.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final, Protocol

import httpx

from ara.budget import BudgetGovernor
from ara.errors import (
    SchemaValidationError,
    ToolAuthError,
    ToolError,
    ToolRateLimitError,
    ToolTimeoutError,
    ToolUnavailableError,
)
from ara.models.enums import Scale, Unit
from ara.ratelimit import ProviderRateLimiter
from tools.fin_metrics import MetricDef
from tools.fin_models import PeriodKind, ProviderName, StatementType

__all__ = [
    "PROFILES",
    "FetchRequest",
    "ProviderAdapter",
    "ProviderFetch",
    "ProviderGuard",
    "ProviderHttp",
    "ProviderProfile",
    "RawPeriod",
    "RawValue",
    "canonical_value",
]

TOOL_NAME: Final[str] = "financial_data_api"
_SECRET_QUERY = re.compile(r"(?i)(apikey|api_key|key|token)=[^&\s]+")


@dataclass(frozen=True, slots=True)
class ProviderProfile:
    """A provider's standing, carried on every datapoint it contributes.

    Args:
        name: Registry name.
        label: Human name for reports.
        tier: Source tier 1-5 from ``config/source_tiers.yaml``. SEC XBRL is tier 1 (regulatory
            filing); FMP, Yahoo and Alpha Vantage are tier 2 ("structured financial data
            providers", where that file lists all three).
        official: False for an unsupported endpoint. Yahoo's is one: no published terms or limits.
        priority: Tie-break within a tier and the order periods are aligned in; lower is trusted
            more ("primary over derived", ``source_tiers.yaml`` policy).
        exact_dates: Whether period end dates are the real fiscal dates. Yahoo snaps 52/53-week
            ends to month end, so its dates cannot be used to infer the fiscal convention.
        budget_key: Key in ``config/budgets.yaml``, or None where the client meters itself (SEC).
    """

    name: ProviderName
    label: str
    tier: int
    official: bool
    priority: int
    exact_dates: bool
    budget_key: str | None


PROFILES: Final[dict[ProviderName, ProviderProfile]] = {
    "sec_xbrl": ProviderProfile(
        name="sec_xbrl",
        label="SEC EDGAR XBRL (companyfacts)",
        tier=1,
        official=True,
        priority=1,
        exact_dates=True,
        budget_key=None,
    ),
    "fmp": ProviderProfile(
        name="fmp",
        label="Financial Modeling Prep",
        tier=2,
        official=True,
        priority=2,
        exact_dates=True,
        budget_key="fmp",
    ),
    "alphavantage": ProviderProfile(
        name="alphavantage",
        label="Alpha Vantage",
        tier=2,
        official=True,
        priority=3,
        exact_dates=True,
        budget_key="alphavantage",
    ),
    "yahoo": ProviderProfile(
        name="yahoo",
        label="Yahoo Finance (unofficial)",
        tier=2,
        official=False,
        priority=4,
        exact_dates=False,
        budget_key="yahoo",
    ),
}


@dataclass(frozen=True, slots=True)
class RawValue:
    """One figure from a provider, already canonical in sign and base units.

    Args:
        metric: Canonical metric name.
        value: Base units, canonical sign.
        unit: What it measures.
        source_field: Provider field or XBRL concept (``derived: ...`` for computed ones).
        gaap: Basis flag from the metric definition.
        reported_scale: What the source displayed it in, when it said.
        as_reported: Source text for the number, when it was text.
        filed, accession, restated: SEC provenance for XBRL values.
    """

    metric: str
    value: Decimal
    unit: Unit
    source_field: str
    gaap: bool | None
    reported_scale: Scale | None = None
    as_reported: str | None = None
    filed: date | None = None
    accession: str | None = None
    restated: bool = False


@dataclass(slots=True)
class RawPeriod:
    """One period of one provider: its dates, any label it stated, and its values."""

    end: date
    start: date | None = None
    label: str | None = None
    currency: str | None = None
    values: list[RawValue] = field(default_factory=list)


@dataclass(slots=True)
class ProviderFetch:
    """Everything one adapter returned for one request."""

    provider: ProviderName
    periods: list[RawPeriod]
    requested: int
    url: str | None = None
    retrieved_at: datetime | None = None
    limited_by: str | None = None
    notes: list[str] = field(default_factory=list)
    salvaged: int = 0
    cik: str | None = None
    company_name: str | None = None


@dataclass(frozen=True, slots=True)
class FetchRequest:
    """What an adapter is asked for.

    Args:
        ticker: Upper-case ticker.
        statement_type: Which statement; for ``ratios`` the adapter fetches the statements the
            derivations need (``metrics`` already lists them).
        kind: Annual or quarterly.
        count: Number of periods wanted (``years`` x 1 or 4).
        metrics: Canonical metrics to extract.
        want_ratios: True when the statement type is ``ratios``.
    """

    ticker: str
    statement_type: StatementType
    kind: PeriodKind
    count: int
    metrics: tuple[MetricDef, ...]
    want_ratios: bool = False


class ProviderAdapter(Protocol):
    """The one method every provider adapter implements."""

    profile: ProviderProfile

    async def fetch(self, request: FetchRequest) -> ProviderFetch:
        """Fetch and parse ``request``; raise a typed :class:`~ara.errors.ToolError` on failure."""
        ...


def canonical_value(
    definition: MetricDef,
    provider: ProviderName,
    raw: Decimal,
    source_field: str,
    **extra: Any,
) -> RawValue:
    """Build a :class:`RawValue`, applying the provider's sign convention for this metric."""
    return RawValue(
        metric=definition.name,
        value=raw * definition.sign_for(provider),
        unit=definition.unit,
        source_field=source_field,
        gaap=definition.gaap,
        **extra,
    )


class ProviderGuard:
    """Meters one provider: quota check and pacing before a request, consumption after.

    Both collaborators are optional. With neither, the guard is a no-op, which is correct for a unit
    test of a parser and wrong for production — the tool's factory wires both.

    Args:
        provider: Key in ``config/budgets.yaml``.
        governor: Persisted quota counters.
        limiter: Shared per-provider pacing.
    """

    def __init__(
        self,
        provider: str,
        *,
        governor: BudgetGovernor | None = None,
        limiter: ProviderRateLimiter | None = None,
    ) -> None:
        self.provider = provider
        self._governor = governor
        self._limiter = limiter

    async def before(self) -> None:
        """Refuse when the allowance is spent; otherwise wait for a pacing permit.

        Raises:
            ara.errors.QuotaExhaustedError: The provider's published allowance is used up.
            ara.errors.ConfigError: The provider is disabled in ``config/budgets.yaml``.
        """
        if self._governor is not None:
            self._governor.check(self.provider)
        if self._limiter is not None:
            await self._limiter.acquire(self.provider)

    def after(self) -> None:
        """Record that a request was made, whether or not it succeeded."""
        if self._governor is not None:
            self._governor.consume(self.provider)

    def mark_exhausted(self, reason: str) -> None:
        """Remember that the provider itself said its allowance is spent."""
        if self._governor is not None:
            self._governor.mark_exhausted(self.provider, reason)


class ProviderHttp:
    """GET with metering, transport-error mapping and default status handling.

    Args:
        provider: Provider name, used in messages.
        guard: Metering for that provider.
        client: The :class:`httpx.AsyncClient` (injected so cassettes replay).
        headers: Headers sent on every request - notably the descriptive ``User-Agent``.
    """

    def __init__(
        self,
        provider: ProviderName,
        guard: ProviderGuard,
        client: httpx.AsyncClient,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        self.provider = provider
        self.guard = guard
        self._client = client
        self._headers = dict(headers or {})

    async def get(self, url: str, params: Mapping[str, str] | None = None) -> httpx.Response:
        """Perform a metered GET and return the response (status not yet interpreted).

        Raises:
            ara.errors.ToolTimeoutError: On timeout.
            ara.errors.ToolUnavailableError: On a connection failure.
        """
        await self.guard.before()
        try:
            response = await self._client.get(url, params=params, headers=self._headers)
        except httpx.TimeoutException as exc:
            self.guard.after()
            raise ToolTimeoutError(
                f"{self.provider} did not answer in time for {_where(url)}", tool=TOOL_NAME
            ) from exc
        except httpx.TransportError as exc:
            self.guard.after()
            raise ToolUnavailableError(
                f"could not reach {self.provider} for {_where(url)}: {type(exc).__name__}",
                tool=TOOL_NAME,
            ) from exc
        self.guard.after()
        return response

    def check(self, response: httpx.Response) -> None:
        """Raise the typed error for a non-200 response; return for 200.

        Handles only what is true of every provider; an adapter interprets its own special cases
        (FMP's 402, Alpha Vantage's 200-with-a-message) *before* calling this.
        """
        status = response.status_code
        if status == 200:
            return
        where = _where(str(response.request.url))
        retry_after = response.headers.get("retry-after", "")
        hint = float(retry_after) if retry_after.strip().isdigit() else None
        if status == 429:
            raise ToolRateLimitError(
                f"{self.provider} rate-limited the request for {where} (HTTP 429)",
                tool=TOOL_NAME,
                status_code=429,
                retry_after_s=hint,
            )
        if status in {401, 403}:
            raise ToolAuthError(
                f"{self.provider} rejected the credentials for {where} (HTTP {status})",
                tool=TOOL_NAME,
                status_code=status,
            )
        if status >= 500:
            raise ToolUnavailableError(
                f"{self.provider} returned HTTP {status} for {where}",
                tool=TOOL_NAME,
                status_code=status,
                retry_after_s=hint,
            )
        raise ToolError(
            f"unexpected HTTP {status} from {self.provider} for {where}",
            tool=TOOL_NAME,
            status_code=status,
        )

    def json(self, response: httpx.Response) -> Any:
        """Parse a JSON body, reporting a non-JSON one as a schema error (never a crash)."""
        try:
            return response.json()
        except ValueError as exc:
            raise SchemaValidationError(
                f"{self.provider} returned a non-JSON body for {_where(str(response.request.url))}",
                context={"provider": self.provider},
            ) from exc


def _where(url: str) -> str:
    """The URL without host query: a credential in a query string must never reach a message."""
    return _SECRET_QUERY.sub(r"\1=***", url.split("//", 1)[-1]).split("?", 1)[0]
