"""Argument and result models for ``financial_data_api`` (T04; docs/tools/financial_data_api.md).

Every provider's payload is translated into the same three shapes — :class:`DataPoint`,
:class:`PeriodRecord`, :class:`ProviderReport` — so that synthesis (P27-P29) compares *figures*, not
provider dialects. A figure is never a bare number: it is a :class:`~ara.models.primitives.Quantity`
(value, unit, scale, currency), tied to a period that carries its fiscal convention, and to the
provider and source field it came from, so a discrepancy can be traced to the exact line that
produced it (Blueprint §5; PRD §32, §36).

All values are normalised to **base units** (``Scale.UNITS``): a revenue of $331.8 billion is the
Decimal ``331839000000``, never ``331.839`` "in billions". ``reported_scale`` records what the
source *displayed*, when it said, which is the one place a thousands/millions/billions distinction
is kept.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ara.models.base import AraModel
from ara.models.enums import Scale
from ara.models.primitives import Period, Quantity

__all__ = [
    "MAX_YEARS",
    "NORMALIZER_VERSION",
    "CompanyRef",
    "DataPoint",
    "Discrepancy",
    "DiscrepancyStatus",
    "FinancialData",
    "FinancialDataArgs",
    "PeriodKind",
    "PeriodRecord",
    "ProviderName",
    "ProviderReport",
    "ProviderValue",
    "StatementType",
]

#: Bumped whenever a mapping, sign rule or period rule changes a normalised value.
NORMALIZER_VERSION = "1"
#: Upper bound on ``years``. FMP's free plan returns at most 5 periods; XBRL and Yahoo can return
#: more, and a request beyond a provider's reach is reported as ``limited_by``, not silently cut.
MAX_YEARS = 10

StatementType = Literal["income", "balance", "cashflow", "ratios"]
PeriodKind = Literal["annual", "quarterly"]
ProviderName = Literal["fmp", "sec_xbrl", "yahoo", "alphavantage"]
DiscrepancyStatus = Literal[
    "match",
    "minor",
    "flagged",
    "scale_mismatch",
    "sign_mismatch",
    "not_comparable",
    "single_source",
]


def _default_providers() -> list[ProviderName]:
    """The primary provider alone: a caller opts in to more (and to their quota cost)."""
    return ["fmp"]


class FinancialDataArgs(BaseModel):
    """Arguments for ``financial_data_api``.

    ``ticker``, ``statement_type``, ``period`` and ``years`` are the source's fields (Blueprint §6
    T04) and are all required; the rest are optional extensions.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ticker: str = Field(
        min_length=1,
        max_length=16,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,15}$",
        description="Stock ticker symbol, e.g. MSFT.",
    )
    statement_type: StatementType = Field(
        description="income statement, balance sheet, cash-flow statement, or financial ratios."
    )
    period: PeriodKind = Field(description="annual fiscal years, or quarterly periods.")
    years: int = Field(
        ge=1,
        le=MAX_YEARS,
        description="How many fiscal years of history. Quarterly asks for four periods per year. "
        "The free FMP plan returns at most 5 periods; the result says when a provider was limited.",
    )
    providers: list[ProviderName] = Field(
        default_factory=_default_providers,
        min_length=1,
        max_length=4,
        description="Data sources to use, in preference order. fmp (primary), sec_xbrl (SEC "
        "filings, highest reliability), yahoo (unofficial, lower reliability), alphavantage "
        "(optional, tiny quota). Give two or more to compare them.",
    )
    metrics: list[str] | None = Field(
        default=None,
        max_length=60,
        description="Optional canonical metric names to keep (e.g. Revenue, NetIncome).",
    )
    reconcile: bool = Field(
        default=True,
        description="When two or more providers returned data, report the discrepancy per "
        "metric and period.",
    )

    @model_validator(mode="after")
    def _providers_unique(self) -> FinancialDataArgs:
        """A provider listed twice would be fetched twice and billed twice."""
        if len(set(self.providers)) != len(self.providers):
            raise ValueError("providers must not repeat a provider")
        return self


class CompanyRef(AraModel):
    """The company the ticker resolved to."""

    ticker: str
    cik: str | None = None
    name: str | None = None


class PeriodRecord(AraModel):
    """One reporting period of the result, with its fiscal convention (PRD §36).

    Args:
        period: Start, end, canonical fiscal label and convention.
        start_estimated: True when the provider gave only the end date and the start was derived.
            Comparisons key on the *end* date, which every provider states.
        label_source: ``provider`` when a provider stated the fiscal label, ``derived`` when it was
            computed from the period end (rule documented in docs/tools/financial_data_api.md).
    """

    period: Period
    start_estimated: bool = False
    label_source: Literal["provider", "derived"] = "derived"


class DataPoint(AraModel):
    """One normalised figure from one provider for one period.

    Args:
        metric: Canonical metric name (``Revenue``, ``NetIncome``…), identical across providers.
        quantity: Value in base units with its unit and currency.
        period_end: End of the period (or the balance-sheet date); the join key across providers.
        fiscal_label: Canonical label such as ``FY2024`` or ``FY2024Q3``.
        provider: Which adapter produced it.
        source_field: The provider's own field or XBRL concept - or ``derived: <formula>`` - so the
            figure can be traced to a line in the source.
        gaap: True for a GAAP line item, False for a provider-defined or non-GAAP figure (EBITDA,
            free cash flow), None when the source does not say. Comparing across bases is a
            definition difference, not a disagreement (Blueprint §8).
        derived: True when ARA-1 computed it (a ratio from two reported lines).
        reported_scale: What the source *displayed* the figure in, when it said so (Yahoo's
            ``72.36B``). The stored value is always in base units.
        reported_period_end: The period end *this provider* stated, when it differs from
            ``period_end`` (Yahoo says 30 Sep for Apple's 27 Sep year end).
        filed: When the source filing was filed, for XBRL points.
        accession: SEC accession of that filing.
        restated: True when filings disagree about this period's value (XBRL only).
        as_reported: The source's original text for the number, where it was text.
    """

    metric: str = Field(min_length=1, max_length=60)
    quantity: Quantity
    period_end: date
    fiscal_label: str = Field(min_length=6, max_length=10)
    provider: ProviderName
    source_field: str = Field(min_length=1, max_length=160)
    gaap: bool | None = None
    derived: bool = False
    reported_scale: Scale | None = None
    reported_period_end: date | None = None
    filed: date | None = None
    accession: str | None = None
    restated: bool = False
    as_reported: str | None = Field(default=None, max_length=40)


class ProviderReport(AraModel):
    """What one provider contributed - or why it did not.

    ``tier`` and ``official`` carry the source-reliability metadata the prompt requires of every
    fallback adapter: SEC XBRL is tier 1, the structured APIs tier 2, and ``official`` is False for
    Yahoo's unofficial endpoint so that its figures are never mistaken for a supported feed.
    """

    provider: ProviderName
    label: str
    tier: int = Field(ge=1, le=5)
    official: bool
    status: Literal["ok", "partial", "error"]
    periods_requested: int = Field(ge=0)
    periods_returned: int = Field(ge=0)
    period_ends: tuple[date, ...] = ()
    url: str | None = None
    retrieved_at: datetime | None = None
    limited_by: str | None = Field(
        default=None, description="A provider-side cap that cut the history short."
    )
    error_class: str | None = None
    error: str | None = Field(default=None, max_length=500)
    notes: tuple[str, ...] = ()


class ProviderValue(AraModel):
    """One provider's value for a metric and period, in a discrepancy."""

    provider: ProviderName
    value: Decimal


class Discrepancy(AraModel):
    """How far providers disagree about one metric in one period (PRD §35).

    Args:
        max_diff_pct: Largest pairwise difference as a percentage of the reference provider's value;
            ``None`` when there is nothing to compare.
        reference_provider: The provider the others are measured against: lowest tier number, then
            provider priority.
        status: ``match`` (within the 1% tolerance), ``minor`` (1-5%), ``flagged`` (over the 5%
            cross-source flag threshold), ``scale_mismatch`` (values differ by a power of 1000 -
            a units error, not a disagreement), ``sign_mismatch`` (equal magnitude, opposite sign -
            a cash-outflow convention), ``not_comparable`` (the providers define the metric
            differently), ``single_source``.
    """

    metric: str
    fiscal_label: str
    period_end: date
    values: tuple[ProviderValue, ...]
    reference_provider: ProviderName | None = None
    max_diff_pct: Decimal | None = None
    status: DiscrepancyStatus
    note: str | None = Field(default=None, max_length=300)


class FinancialData(AraModel):
    """Result payload of ``financial_data_api``."""

    company: CompanyRef
    statement_type: StatementType
    period_kind: PeriodKind
    years_requested: int
    retrieved_at: datetime
    providers: tuple[ProviderReport, ...]
    periods: tuple[PeriodRecord, ...] = ()
    datapoints: tuple[DataPoint, ...] = ()
    reconciliation: tuple[Discrepancy, ...] = ()
    missing_periods: tuple[str, ...] = Field(
        default=(),
        description="Periods a provider was expected to return but did not, e.g. 'fmp: FY2022'.",
    )
    notes: tuple[str, ...] = ()
    normalizer_version: str = NORMALIZER_VERSION
