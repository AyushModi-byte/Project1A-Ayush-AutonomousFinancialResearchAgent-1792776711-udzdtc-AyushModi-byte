"""SEC XBRL adapter for T04: the highest-reliability fallback (tier 1), built on T01's helper.

The figures are the filer's own tagged numbers from its 10-K and 10-Q, so this is the source the
others are measured against. What that costs is coverage and convenience, all disclosed:

* **Concepts, not columns.** ``Revenues`` and
  ``RevenueFromContractWithCustomerExcludingAssessedTax`` are both "revenue"; the metric table
  lists candidates and the first with data for a period wins, with the winning concept recorded as
  the datapoint's ``source_field``.
* **Fiscal Q4 flows do not exist.** A 10-K reports the full year, not the fourth quarter, so
  quarterly income and cash-flow metrics have no Q4 (it is derivable only by subtraction, which this
  adapter does not do — that would be a calculation presented as a reported figure). Balance-sheet
  items *do* have a Q4: the fiscal-year-end instant.
* **Several filings report each period** (module docstring of :mod:`tools.sec_xbrl`). The most
  recently filed value is used, ``restated`` is set when filings disagree, and the accession and
  filing date of the chosen observation travel with the datapoint.
* ``fy``/``fp`` describe the *filing*, never the period, so they are not used for labelling.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Final

from ara.clock import Clock, SystemClock
from ara.errors import DataQualityError, SchemaValidationError
from ara.models.enums import Unit
from tools.fin_metrics import MetricDef
from tools.fin_providers import (
    PROFILES,
    FetchRequest,
    ProviderFetch,
    RawPeriod,
    canonical_value,
)
from tools.sec_client import EdgarClient
from tools.sec_xbrl import XbrlSeries, parse_company_facts

__all__ = ["XbrlAdapter"]

_CURRENCY = re.compile(r"^[A-Z]{3}$")
_ANNUAL_FORMS: Final[tuple[str, ...]] = ("10-K",)
_FACTS_URL: Final[str] = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"


class XbrlAdapter:
    """Reads standardised us-gaap facts for a company from SEC's ``companyfacts``.

    Args:
        client: T01's :class:`~tools.sec_client.EdgarClient` - so the User-Agent, pacing and error
            mapping that already satisfy SEC-003 apply here without being re-implemented.
        clock: Injected time source.
    """

    profile = PROFILES["sec_xbrl"]

    def __init__(self, client: EdgarClient, *, clock: Clock | None = None) -> None:
        self._client = client
        self._clock = clock or SystemClock()

    async def fetch(self, request: FetchRequest) -> ProviderFetch:
        """Fetch ``request`` from SEC XBRL.

        Raises:
            ara.errors.EntityNotFoundError: The ticker is not an SEC registrant.
            ara.errors.SchemaValidationError: The payload is not shaped like ``companyfacts``.
            ara.errors.ToolError: Any classified SEC failure (rate limit, 5xx, timeout).
        """
        company = await self._client.resolve_ticker(request.ticker)
        payload = await self._client.company_facts(company.cik)
        concepts = {c for metric in request.metrics for c in metric.xbrl}
        series = parse_company_facts(payload, concepts=concepts)
        if not series:
            raise SchemaValidationError(
                f"SEC companyfacts for {request.ticker} held none of the {len(concepts)} requested "
                "us-gaap concepts; the company may report under IFRS or another taxonomy",
                context={"provider": "sec_xbrl", "cik": company.cik},
            )
        by_concept: dict[str, list[XbrlSeries]] = {}
        for item in series:
            by_concept.setdefault(item.concept, []).append(item)

        periods: dict[date, RawPeriod] = {}
        for metric in request.metrics:
            for end, value_series in self._candidates(metric, by_concept, request).items():
                self._add(periods, metric, end, value_series)

        if not periods:
            raise DataQualityError(
                f"SEC companyfacts for {request.ticker} had the concepts but no {request.kind} "
                f"{request.statement_type} periods; the company may not file that kind of period",
                context={"provider": "sec_xbrl", "cik": company.cik},
            )
        chosen = sorted(periods, reverse=True)[: request.count]
        fetch = ProviderFetch(
            provider="sec_xbrl",
            periods=[periods[end] for end in chosen],
            requested=request.count,
            url=_FACTS_URL.format(cik=company.cik),
            retrieved_at=self._clock.now(),
            cik=company.cik,
            company_name=company.name,
        )
        if request.kind == "quarterly" and any(not m.instant for m in request.metrics):
            fetch.notes.append(
                "SEC XBRL has no fiscal Q4 flow figures (a 10-K reports the full year); "
                "income and cash-flow metrics omit Q4, balance-sheet metrics include it"
            )
        return fetch

    # ------------------------------------------------------------------ selection
    def _candidates(
        self,
        metric: MetricDef,
        by_concept: dict[str, list[XbrlSeries]],
        request: FetchRequest,
    ) -> dict[date, XbrlSeries]:
        """For each period end, the series of the first candidate concept that has it."""
        found: dict[date, XbrlSeries] = {}
        for concept in metric.xbrl:
            for item in by_concept.get(concept, []):
                if not _wanted(item, metric, request) or not _unit_ok(item, metric):
                    continue
                found.setdefault(item.period_end, item)
        return found

    @staticmethod
    def _add(
        periods: dict[date, RawPeriod], metric: MetricDef, end: date, item: XbrlSeries
    ) -> None:
        """Attach one chosen series' latest observation to the period it belongs to."""
        period = periods.setdefault(end, RawPeriod(end=end))
        if period.start is None and item.period_start is not None:
            period.start = item.period_start
        if period.currency is None:
            period.currency = _currency(item.unit)
        observation = item.observations[-1]
        period.values.append(
            canonical_value(
                metric,
                "sec_xbrl",
                observation.value,
                item.concept,
                filed=observation.filed,
                accession=observation.accession,
                restated=item.restated,
            )
        )


def _wanted(item: XbrlSeries, metric: MetricDef, request: FetchRequest) -> bool:
    """Does ``item`` describe the kind of period the request asks for?"""
    if metric.instant:
        if item.kind != "instant":
            return False
        forms = {obs.form for obs in item.observations}
        if request.kind == "annual":
            return any(form.startswith(_ANNUAL_FORMS) for form in forms)
        return True
    return item.kind == request.kind


def _unit_ok(item: XbrlSeries, metric: MetricDef) -> bool:
    """Match the unit family to the metric: ISO currency, currency per share, or shares."""
    if metric.unit is Unit.SHARES:
        return item.unit == "shares"
    if metric.unit is Unit.PER_SHARE:
        return "/" in item.unit and _CURRENCY.match(item.unit.split("/")[0]) is not None
    return _CURRENCY.match(item.unit) is not None


def _currency(unit: str) -> str | None:
    """The ISO currency inside a unit (``USD``, ``USD/shares``), or None for ``shares``."""
    head = unit.split("/")[0]
    return head if _CURRENCY.match(head) else None
