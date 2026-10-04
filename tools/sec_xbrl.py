"""XBRL numeric facts from SEC's ``companyfacts`` / ``companyconcept`` APIs (T01 helper).

These endpoints are the structured twin of a filing: every tagged number a company has reported,
standardised to a taxonomy concept (``us-gaap:Revenues``). They are exposed here for two consumers
that cannot wait for T04 — the T04 fallback chain (P08), where SEC XBRL stands in for FMP when its
free tier runs dry, and synthesis (P28), which needs to know *when a number changed*.

Two properties of the raw data shape everything below, and both were confirmed against the live API
(PLTR ``companyfacts``, 2026-10-04) rather than assumed:

**The same period is reported many times.** A fiscal year's revenue appears in the 10-K that covers
it, again as a comparative in the next two 10-Ks, and in any 10-Q that restates it. Each is a
separate observation with its own ``filed`` date. Collapsing them would discard the one thing that
distinguishes a figure that was merely repeated from one that was *revised* — so a series keeps
every observation, ordered by ``filed``, and :attr:`XbrlSeries.restated` is true exactly when two
observations disagree. (Of 356 us-gaap concepts in that file, 38 carried at least two different
values for one period.)

**``fy`` and ``fp`` describe the filing, not the period.** A comparative figure for FY2019 inside
the FY2021 10-K carries ``fy=2021``. Grouping by ``fy`` therefore mixes years; the only sound period
identity is ``(start, end)``, which is what a series is keyed on. The ``fiscal_year`` field is kept
because it says which filing an observation came from, and is named accordingly.

Values are :class:`~decimal.Decimal`, never ``float``: a figure in billions through a float is how
rounding error enters a financial report (:class:`~ara.models.primitives.Quantity` makes the same
choice).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Final, Literal

from pydantic import Field, computed_field, model_validator

from ara.errors import SchemaValidationError
from ara.models.base import AraModel

__all__ = [
    "ANNUAL_DAYS",
    "QUARTER_DAYS",
    "PeriodKind",
    "XbrlObservation",
    "XbrlSeries",
    "parse_company_concept",
    "parse_company_facts",
    "select_series",
]

#: Duration bounds, in days, that classify a duration fact. Wide enough for a 52/53-week year and a
#: 13/14-week quarter; a year-to-date figure (e.g. nine months) falls in neither and is left out of
#: both, which is correct — it must not be mistaken for a quarter.
ANNUAL_DAYS: Final[tuple[int, int]] = (350, 380)
QUARTER_DAYS: Final[tuple[int, int]] = (80, 100)

PeriodKind = Literal["annual", "quarterly", "instant", "other"]

#: Fields :class:`XbrlSeries` computes rather than stores.
_DERIVED_FIELDS: Final[frozenset[str]] = frozenset({"kind", "latest", "restated", "filing_count"})


class XbrlObservation(AraModel):
    """One reporting of a value, by one filing.

    Args:
        value: The number as filed.
        accession: Accession number of the filing that reported it.
        form: Form type of that filing (``10-K``, ``10-Q``, ``10-K/A``…).
        filed: Date that filing was accepted — the ordering key for restatement analysis.
        filing_fiscal_year: The *filing's* fiscal-year focus. Not the period's year (module
            docstring).
        filing_fiscal_period: The filing's fiscal-period focus (``FY``, ``Q1``…), same caveat.
        frame: SEC's calendar-aligned frame id (``CY2019``, ``CY2019Q3I``), present on one
            observation per period; useful for cross-company comparison.
    """

    value: Decimal
    accession: str = Field(min_length=10, max_length=25)
    form: str = Field(min_length=1, max_length=12)
    filed: date
    filing_fiscal_year: int | None = None
    filing_fiscal_period: str | None = None
    frame: str | None = None


class XbrlSeries(AraModel):
    """Every observation of one concept, in one unit, for one period.

    Args:
        taxonomy: ``us-gaap``, ``dei``, ``ifrs-full``…
        concept: The tag, e.g. ``RevenueFromContractWithCustomerExcludingAssessedTax``.
        label: SEC's human-readable label for the concept.
        unit: ``USD``, ``shares``, ``USD/shares``, ``pure``…
        period_start: First day of a duration period; ``None`` for an instant (a balance date).
        period_end: Last day of the period, or the instant itself.
        observations: Every filing's report of this period, oldest ``filed`` first.
    """

    taxonomy: str = Field(min_length=1, max_length=32)
    concept: str = Field(min_length=1, max_length=200)
    label: str | None = None
    unit: str = Field(min_length=1, max_length=40)
    period_start: date | None = None
    period_end: date
    observations: tuple[XbrlObservation, ...] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _ignore_derived_fields(cls, data: Any) -> Any:
        """Accept this model's own serialised form back.

        ``kind``, ``latest``, ``restated`` and ``filing_count`` are computed from the observations
        and appear in every dump, because a language model and the synthesis layer both want them
        stated rather than re-derived. The model forbids unknown inputs, so without this a dumped
        series would not validate again - and the tool pipeline validates every result it receives
        (and re-reads cached ones) against the output model.
        """
        if isinstance(data, dict):
            return {key: value for key, value in data.items() if key not in _DERIVED_FIELDS}
        return data

    @computed_field  # type: ignore[prop-decorator]
    @property
    def kind(self) -> PeriodKind:
        """Classify the period as annual, quarterly, an instant, or something else."""
        if self.period_start is None:
            return "instant"
        days = (self.period_end - self.period_start).days + 1
        if ANNUAL_DAYS[0] <= days <= ANNUAL_DAYS[1]:
            return "annual"
        if QUARTER_DAYS[0] <= days <= QUARTER_DAYS[1]:
            return "quarterly"
        return "other"

    @computed_field  # type: ignore[prop-decorator]
    @property
    def latest(self) -> Decimal:
        """Return the most recently filed value — the current best statement of the figure."""
        return self.observations[-1].value

    @computed_field  # type: ignore[prop-decorator]
    @property
    def restated(self) -> bool:
        """Return True when two filings disagree about this period's value.

        Repetition is not restatement: a comparative carried unchanged into three later 10-Ks is
        four observations and one distinct value. A change may be a genuine restatement or a
        reclassification — the data cannot say which — so the flag is a *signal to look*, and the
        synthesis layer treats it as one (PRD §38 restatement check).
        """
        return len({obs.value for obs in self.observations}) > 1

    @computed_field  # type: ignore[prop-decorator]
    @property
    def filing_count(self) -> int:
        """Return how many distinct filings reported this period."""
        return len({obs.accession for obs in self.observations})

    def reported_in(self, accession: str) -> bool:
        """Return True when the filing ``accession`` reported this period."""
        return any(obs.accession == accession for obs in self.observations)


def parse_company_facts(
    payload: Mapping[str, Any],
    *,
    concepts: Iterable[str] | None = None,
    taxonomy: str = "us-gaap",
) -> tuple[XbrlSeries, ...]:
    """Extract series from a ``companyfacts`` response.

    Args:
        payload: The parsed JSON from ``/api/xbrl/companyfacts/CIK##########.json``.
        concepts: Restrict to these tags. ``None`` returns every concept in the taxonomy, which for
            a large filer is thousands of series — callers almost always want a short list.
        taxonomy: Which namespace to read.

    Returns:
        Series ordered by concept, then unit, then period end. A requested concept the company never
        reported is simply absent; the caller can compare against its request to disclose that.

    Raises:
        ara.errors.SchemaValidationError: If the payload is not shaped like ``companyfacts``.
    """
    facts = payload.get("facts")
    if not isinstance(facts, Mapping):
        raise SchemaValidationError(
            "companyfacts payload has no 'facts' object; SEC may have changed the response shape",
            context={"keys": sorted(str(key) for key in payload)[:10]},
        )
    namespace = facts.get(taxonomy)
    if not isinstance(namespace, Mapping):
        return ()
    wanted = None if concepts is None else set(concepts)
    series: list[XbrlSeries] = []
    for tag in sorted(namespace):
        if wanted is not None and tag not in wanted:
            continue
        series.extend(_series_for_concept(taxonomy, tag, namespace[tag]))
    return tuple(series)


def parse_company_concept(payload: Mapping[str, Any]) -> tuple[XbrlSeries, ...]:
    """Extract series from a ``companyconcept`` response (one concept, every unit and period).

    Raises:
        ara.errors.SchemaValidationError: If the payload lacks ``taxonomy``, ``tag`` or ``units``.
    """
    taxonomy, tag = payload.get("taxonomy"), payload.get("tag")
    if not isinstance(taxonomy, str) or not isinstance(tag, str) or "units" not in payload:
        raise SchemaValidationError(
            "companyconcept payload lacks taxonomy/tag/units; SEC may have changed the shape",
            context={"keys": sorted(str(key) for key in payload)[:10]},
        )
    return tuple(_series_for_concept(taxonomy, tag, payload))


def select_series(
    series: Iterable[XbrlSeries],
    *,
    kind: PeriodKind | None = None,
    unit: str | None = None,
    since: date | None = None,
    accession: str | None = None,
) -> tuple[XbrlSeries, ...]:
    """Filter series by period kind, unit, earliest period end, or reporting filing.

    The ``accession`` filter keeps every series the named filing reported — current-period figures
    *and* the comparatives it printed — while each kept series still carries *all* filings'
    observations, so the restatement signal survives the filter.
    """
    return tuple(
        item
        for item in series
        if (kind is None or item.kind == kind)
        and (unit is None or item.unit == unit)
        and (since is None or item.period_end >= since)
        and (accession is None or item.reported_in(accession))
    )


def _series_for_concept(taxonomy: str, tag: str, node: Any) -> list[XbrlSeries]:
    """Build the series for one concept node, grouping observations by unit and period."""
    if not isinstance(node, Mapping):
        return []
    units = node.get("units")
    if not isinstance(units, Mapping):
        return []
    label = node.get("label") if isinstance(node.get("label"), str) else None
    built: list[XbrlSeries] = []
    for unit in sorted(units):
        grouped: dict[tuple[date | None, date], list[XbrlObservation]] = defaultdict(list)
        for row in units[unit]:
            parsed = _parse_row(row)
            if parsed is not None:
                grouped[parsed[0]].append(parsed[1])
        for (start, end), observations in sorted(grouped.items(), key=_period_sort_key):
            ordered = sorted(
                _dedupe(observations), key=lambda obs: (obs.filed, obs.accession, obs.value)
            )
            built.append(
                XbrlSeries(
                    taxonomy=taxonomy,
                    concept=tag,
                    label=label,
                    unit=str(unit),
                    period_start=start,
                    period_end=end,
                    observations=tuple(ordered),
                )
            )
    return built


def _period_sort_key(item: tuple[tuple[date | None, date], Any]) -> tuple[date, date]:
    """Order periods by end date, then start, with instants (no start) first."""
    (start, end), _ = item
    return (end, start or date.min)


def _parse_row(row: Any) -> tuple[tuple[date | None, date], XbrlObservation] | None:
    """Parse one fact row, or return None for a row too malformed to cite.

    Skipping rather than raising is deliberate: one unreadable row in a file of tens of thousands
    must not discard the rest, and a row without a value, period end, accession or filing date
    could not be cited anyway.
    """
    if not isinstance(row, Mapping):
        return None
    try:
        end = date.fromisoformat(str(row["end"]))
        start = date.fromisoformat(str(row["start"])) if row.get("start") else None
        observation = XbrlObservation(
            value=Decimal(str(row["val"])),
            accession=str(row["accn"]),
            form=str(row["form"]),
            filed=date.fromisoformat(str(row["filed"])),
            filing_fiscal_year=row.get("fy") if isinstance(row.get("fy"), int) else None,
            filing_fiscal_period=row.get("fp") if isinstance(row.get("fp"), str) else None,
            frame=row.get("frame") if isinstance(row.get("frame"), str) else None,
        )
    except (KeyError, ValueError, InvalidOperation):
        return None
    return (start, end), observation


def _dedupe(observations: list[XbrlObservation]) -> list[XbrlObservation]:
    """Drop exact repeats of (accession, value), which SEC emits for multiple contexts."""
    seen: set[tuple[str, Decimal]] = set()
    unique: list[XbrlObservation] = []
    for obs in observations:
        key = (obs.accession, obs.value)
        if key not in seen:
            seen.add(key)
            unique.append(obs)
    return unique
