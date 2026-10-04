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

from ara.models.enums import Scale, Unit
from tools.fin_metrics import MetricDef
from tools.fin_models import PeriodKind, ProviderName, StatementType
from tools.provider_http import ProviderGuard
from tools.provider_http import ProviderHttp as _GenericProviderHttp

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


class ProviderHttp(_GenericProviderHttp):
    """Metered HTTP for the financial-data providers.

    :class:`tools.provider_http.ProviderHttp` with this tool's id stamped on every error, kept so
    T04's call sites are unchanged.
    """

    def __init__(
        self,
        provider: ProviderName,
        guard: ProviderGuard,
        client: httpx.AsyncClient,
        *,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(provider, guard, client, tool=TOOL_NAME, headers=headers)
