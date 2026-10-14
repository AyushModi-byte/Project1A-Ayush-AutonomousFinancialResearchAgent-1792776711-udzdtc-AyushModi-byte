"""Extractor for ``financial_data_api`` (T04): provider datapoints become numeric evidence (P27).

T04 has already done the hard normalisation (base units, one canonical metric name per concept, one
period model with a fiscal convention), so this extractor is the *direct* path of PRD §32: a
structured statement becomes evidence without any reading of text. What it adds is what only the
synthesis layer can: the entity as a ticker, the metric re-resolved through the registry (so a
metric T04 names and the registry does not know is reported, not passed through), the tier decided
by ``config/source_tiers.yaml`` rather than trusted, and a content key so a repeat call is the same
evidence.

The payload is read through small, lenient views (``extra="ignore"``): ``synthesis`` is a sibling of
``tools`` in the import contract, so it reads the tool's JSON, not its classes. A payload that does
not have the shape is one rejection (``malformed``), never an exception into the run.

**Restatement.** XBRL datapoints carry ``restated`` when filings disagree about a period's value
but not the earlier value, so a ``supersedes`` link cannot be built from T04 alone; the flag is
kept as a sentence on the record. The full chain is built from T01's filing history
(:mod:`extract_sec`).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from ara.models.enums import DocType
from ara.models.primitives import Period, Quantity
from synthesis.normalize.common import ExtractContext, entity_for, numeric_draft, tiered_source
from synthesis.normalize.models import ExtractResult

__all__ = ["extract_financial_data"]

TOOL = "financial_data_api"


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Company(_View):
    ticker: str
    cik: str | None = None


class _PeriodRecord(_View):
    period: Period


class _Provider(_View):
    provider: str
    label: str = ""
    tier: int
    status: str
    url: str | None = None
    retrieved_at: datetime | None = None
    error: str | None = None


class _Point(_View):
    metric: str
    quantity: Quantity
    period_end: date
    fiscal_label: str
    provider: str
    source_field: str
    gaap: bool | None = None
    derived: bool = False
    filed: date | None = None
    accession: str | None = None
    restated: bool = False
    as_reported: str | None = None


class _Data(_View):
    company: _Company
    retrieved_at: datetime
    providers: list[_Provider]
    periods: list[_PeriodRecord] = []
    datapoints: list[_Point] = []


def extract_financial_data(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn a T04 result into numeric evidence, one record per provider datapoint."""
    try:
        view = _Data.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"financial_data_api payload unreadable: {exc.errors()[0]['msg']}")
        return
    entity = entity_for(ctx, view.company.ticker, out) or entity_for(ctx, view.company.cik, out)
    if entity is None:
        out.reject("no_entity", "the result names no company", len(view.datapoints))
        return
    periods = {(p.period.end, p.period.fiscal_label): p.period for p in view.periods}
    providers = {p.provider: p for p in view.providers}
    for report in view.providers:
        if report.status == "error":
            out.notes.append(
                f"provider {report.provider} returned no data: {report.error or 'error'}"
            )
    for point in view.datapoints:
        _one(ctx, view, entity, periods, providers, point, out)


def _one(
    ctx: ExtractContext,
    view: _Data,
    entity: str,
    periods: dict[tuple[date, str], Period],
    providers: dict[str, _Provider],
    point: _Point,
    out: ExtractResult,
) -> None:
    lookup = ctx.metrics.resolve(point.metric)
    if lookup.metric is None:
        code = "ambiguous_metric" if lookup.status == "ambiguous" else "unmapped_metric"
        out.reject(code, f"metric {point.metric!r} from {point.provider} has no canonical name")
        return
    period = periods.get((point.period_end, point.fiscal_label))
    if period is None:
        out.reject("no_period", f"{point.metric} {point.fiscal_label}: no period record")
        return
    report = providers.get(point.provider)
    url = report.url if report else None
    if url is None and point.accession is None:
        out.reject("malformed", f"{point.provider} {point.metric}: no url or accession to cite")
        return
    doc_type = DocType.XBRL_FACTS if point.provider == "sec_xbrl" else DocType.FINANCIAL_STATEMENT
    shown = point.as_reported or str(point.quantity.value)
    source = tiered_source(
        ctx,
        out,
        doc_type=doc_type,
        declared_tier=report.tier if report else None,
        retrieved_at=(report.retrieved_at if report else None) or view.retrieved_at,
        url=url,
        accession=point.accession,
        as_of=point.period_end,
        snippet=f"{point.provider}:{point.source_field} = {shown}"[:2000],
    )
    notes: list[str] = []
    if point.derived:
        notes.append(f"computed by the tool from reported lines ({point.source_field})")
    if point.restated:
        notes.append("filings disagree about this period's value (restated)")
    confidence = (
        ctx.config.confidence.structured_derived
        if point.derived
        else ctx.config.confidence.structured
    )
    basis = point.gaap if point.gaap is not None else lookup.metric.gaap
    out.drafts.append(
        numeric_draft(
            ctx,
            entity=entity,
            metric=lookup.metric.name,
            quantity=point.quantity,
            period=period,
            source=source,
            confidence=confidence,
            gaap_basis=basis,
            origin=point.provider,
            filing_date=point.filed,
            note="; ".join(notes) or None,
        )
    )
