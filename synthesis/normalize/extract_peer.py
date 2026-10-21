"""Extractor for ``peer_comparison`` (T09): every cell with a value becomes numeric evidence (P27).

T09's matrix is built from T04's datapoints, so a cell already says which provider, which source
field, which period end and fiscal label, and what tier. The extractor restores what the matrix
flattened - the reporting :class:`~ara.models.primitives.Period` - from the company's fiscal
year-end (T09's alignment block carries each company's, as the SEC records it) and the period end,
and **checks the label it computes against the label the cell carries**: a disagreement is a
rejection (``no_period``), not a choice between two labels.

In segment mode the scope is the segment the figure belongs to ("Intelligent Cloud", "AWS"), so a
segment figure is never compared with a consolidated one (Blueprint §8 step 1).

A cell with no value says why (``reason``); that is a gap the tool already disclosed and produces no
evidence.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from ara.errors import DataQualityError
from ara.models.enums import CURRENCY_UNITS, DocType, Unit
from ara.models.primitives import Quantity
from synthesis.normalize.common import ExtractContext, entity_for, numeric_draft, tiered_source
from synthesis.normalize.models import ExtractResult
from synthesis.temporal import calendar_from_submissions, label_period

__all__ = ["extract_peer_comparison"]


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Cell(_View):
    ticker: str
    value: Decimal | None = None
    unit: Unit | None = None
    currency: str | None = None
    period_end: date | None = None
    fiscal_label: str | None = None
    provider: str | None = None
    source_field: str | None = None
    tier: int | None = None
    derived: bool = False
    gaap: bool | None = None
    accession: str | None = None
    url: str | None = None
    retrieved_at: datetime | None = None
    reason: str | None = None
    comparability: str = "company"


class _Row(_View):
    metric: str
    cells: list[_Cell]


class _Company(_View):
    ticker: str
    fiscal_year_end: str | None = None


class _Alignment(_View):
    companies: list[_Company] = []


class _Member(_View):
    ticker: str
    segment: str
    revenue_prior: Decimal | None = None
    operating_income_prior: Decimal | None = None


class _Segment(_View):
    members: list[_Member] = []


class _Data(_View):
    mode: str
    period: str
    retrieved_at: datetime
    rows: list[_Row] = []
    alignment: _Alignment = _Alignment()
    segment: _Segment | None = None


def extract_peer_comparison(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn the cells of a peer matrix into numeric evidence."""
    try:
        view = _Data.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"peer_comparison payload unreadable: {exc.errors()[0]['msg']}")
        return
    year_end = {c.ticker.upper(): c.fiscal_year_end for c in view.alignment.companies}
    segment_of = {
        m.ticker.upper(): m.segment for m in (view.segment.members if view.segment else [])
    }
    prior = _prior_values(view)
    for row in view.rows:
        for cell in row.cells:
            if cell.value is not None:
                _cell(ctx, view, row.metric, cell, year_end, segment_of, out)
                before = prior.get((cell.ticker.upper(), row.metric))
                if before is not None:
                    _cell(
                        ctx, view, row.metric, _prior_cell(cell, before), year_end, segment_of, out
                    )


def _prior_values(view: _Data) -> dict[tuple[str, str], Decimal]:
    """Return the prior fiscal year's figures the segment note printed, by (ticker, metric)."""
    out: dict[tuple[str, str], Decimal] = {}
    for m in view.segment.members if view.segment else []:
        if m.revenue_prior is not None:
            out[(m.ticker.upper(), "SegmentRevenue")] = m.revenue_prior
        if m.operating_income_prior is not None:
            out[(m.ticker.upper(), "SegmentOperatingIncome")] = m.operating_income_prior
    return out


def _prior_cell(cell: _Cell, value: Decimal) -> _Cell:
    """Return the same filing's figure for the fiscal year before ``cell``."""
    assert cell.period_end is not None  # noqa: S101 - the caller filtered
    try:
        ended = cell.period_end.replace(year=cell.period_end.year - 1)
    except ValueError:  # 29 February
        ended = cell.period_end.replace(year=cell.period_end.year - 1, day=28)
    return cell.model_copy(
        update={"value": value, "period_end": ended, "fiscal_label": None, "derived": False}
    )


def _cell(
    ctx: ExtractContext,
    view: _Data,
    metric_name: str,
    cell: _Cell,
    year_end: dict[str, str | None],
    segment_of: dict[str, str],
    out: ExtractResult,
) -> None:
    assert cell.value is not None  # noqa: S101 - the caller filtered
    entity = entity_for(ctx, cell.ticker, out)
    if entity is None:
        out.reject("no_entity", f"cell {cell.ticker} names no known company")
        return
    lookup = ctx.metrics.resolve(metric_name)
    if lookup.metric is None:
        out.reject("unmapped_metric", f"peer metric {metric_name!r} has no canonical name")
        return
    if (
        cell.unit is None
        or (cell.unit in CURRENCY_UNITS and not cell.currency)
        or cell.period_end is None
    ):
        out.reject(
            "unit_mismatch", f"{cell.ticker} {metric_name}: cell has no usable unit or period"
        )
        return
    try:
        calendar = calendar_from_submissions(cell.ticker, year_end.get(cell.ticker.upper()))
        period = label_period(
            calendar, cell.period_end, shape="annual" if view.period == "annual" else "quarter"
        )
    except DataQualityError as exc:
        out.reject("no_period", f"{cell.ticker} {metric_name}: {exc.message}")
        return
    if cell.fiscal_label and cell.fiscal_label != period.fiscal_label:
        out.reject(
            "no_period",
            f"{cell.ticker} {metric_name}: the cell says {cell.fiscal_label}, the fiscal calendar "
            f"says {period.fiscal_label}",
        )
        return
    if not (cell.url or cell.accession):
        out.reject("malformed", f"{cell.ticker} {metric_name}: no url or accession to cite")
        return
    provider = cell.provider or "unknown"
    source = tiered_source(
        ctx,
        out,
        doc_type=DocType.XBRL_FACTS if provider == "sec_xbrl" else DocType.FINANCIAL_STATEMENT,
        declared_tier=cell.tier,
        retrieved_at=cell.retrieved_at or view.retrieved_at,
        url=cell.url,
        accession=cell.accession,
        as_of=cell.period_end,
        snippet=f"{provider}:{cell.source_field} = {cell.value}"[:2000],
    )
    confidence = (
        ctx.config.confidence.structured_derived
        if cell.derived
        else ctx.config.confidence.structured
    )
    scope = segment_of.get(cell.ticker.upper()) if view.mode == "segment" else None
    basis = cell.gaap if cell.gaap is not None else lookup.metric.gaap
    out.drafts.append(
        numeric_draft(
            ctx,
            entity=entity,
            metric=lookup.metric.name,
            quantity=Quantity(
                value=cell.value,
                unit=cell.unit,
                currency=cell.currency if cell.unit in CURRENCY_UNITS else None,
            ),
            period=period,
            source=source,
            confidence=confidence,
            gaap_basis=basis,
            origin=provider,
            scope=scope or (cell.comparability if cell.comparability != "company" else None),
            note=cell.reason,
        )
    )
