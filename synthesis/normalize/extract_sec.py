"""Extractor for ``sec_filing_search`` (T01): XBRL facts and filing text become evidence (P27).

Two kinds of payload, two paths.

**XBRL series** are structured facts: a concept, a unit, a period and every filing's report of the
value. Each *distinct value* a period was reported with becomes one record carrying the accession
and date of the filing that first reported it, and each later value is marked ``restated`` and
``supersedes`` the one before (PRD §37, Blueprint §8 step 3): this is where the restatement chain
the conflict resolver needs is built, from the comparative columns EDGAR already exposes.
Repetition is not restatement - a comparative carried unchanged into three later filings is one
record.

A concept the registry does not know is kept under its own source name and says so on the record,
because the caller chose the concept and dropping it would lose data the planner asked for; it can
corroborate only itself, never a differently named metric (which is the safe direction to err).

**Section text** (a 10-K's risk factors, an 8-K's body) becomes one textual record per chunk, quoted
verbatim: ``snippet`` is the start of the chunk and ``char_span`` says where in the parsed filing
those characters are, so a citation can be checked by reading the same offsets.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from ara.errors import DataQualityError
from ara.models.enums import DocType, EvidenceKind, Unit
from ara.models.primitives import Period, Quantity
from synthesis.normalize.common import (
    ExtractContext,
    entity_for,
    fingerprint,
    midnight,
    numeric_draft,
    tiered_source,
)
from synthesis.normalize.metric import MetricDef
from synthesis.normalize.models import Draft, ExtractResult
from synthesis.temporal import (
    FiscalCalendar,
    PeriodShape,
    calendar_from_submissions,
    label_period,
    locate,
)

__all__ = ["extract_sec_filing"]

_FORM_DOC_TYPE: Final[dict[str, DocType]] = {
    "10-K": DocType.FILING_10K,
    "10-K/A": DocType.FILING_10KA,
    "10-Q": DocType.FILING_10Q,
    "8-K": DocType.FILING_8K,
    "DEF 14A": DocType.FILING_DEF14A,
    "S-1": DocType.FILING_S1,
}
_ANNUAL_FORMS: Final[frozenset[str]] = frozenset({"10-K", "10-K/A"})
_ISO_CURRENCY_LEN: Final[int] = 3


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Company(_View):
    ticker: str
    cik: str
    fiscal_year_end: str | None = None


class _Filing(_View):
    accession: str
    form: str
    filing_date: date
    period_of_report: date | None = None
    url: str | None = None
    raw_sha256: str | None = None


class _Chunk(_View):
    index: int
    text: str
    char_span: tuple[int, int]
    title: str | None = None


class _Section(_View):
    key: str
    title: str
    chunks: list[_Chunk] = []


class _Observation(_View):
    value: Decimal
    accession: str
    form: str
    filed: date


class _Series(_View):
    taxonomy: str
    concept: str
    unit: str
    period_start: date | None = None
    period_end: date
    observations: list[_Observation]


class _Data(_View):
    company: _Company
    filing: _Filing
    retrieved_at: datetime
    section: _Section | None = None
    xbrl: list[_Series] = []


def extract_sec_filing(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn a T01 result into XBRL evidence and filing-text evidence."""
    try:
        view = _Data.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"sec_filing_search payload unreadable: {exc.errors()[0]['msg']}")
        return
    entity = entity_for(ctx, view.company.ticker, out) or entity_for(ctx, view.company.cik, out)
    if entity is None:
        out.reject("no_entity", "the result names no company")
        return
    calendar = _calendar(view, out)
    for series in view.xbrl:
        _series(ctx, view, entity, calendar=calendar, series=series, out=out)
    if view.section is not None:
        _section(ctx, view, entity, out)


def _calendar(view: _Data, out: ExtractResult) -> FiscalCalendar | None:
    try:
        return calendar_from_submissions(view.company.ticker, view.company.fiscal_year_end)
    except DataQualityError:
        out.notes.append(
            f"{view.company.ticker}: fiscal year-end unknown, so periods are not labelled "
            "and XBRL figures are not emitted"
        )
        return None


# ======================================================================================= XBRL
def _quantity(series: _Series, value: Decimal, metric: MetricDef | None) -> Quantity | str:
    """The quantity for an XBRL value, or a rejection code."""
    raw = series.unit
    if raw == "pure":
        unit, currency = Unit.RATIO, None
    elif raw.lower() == "shares":
        unit, currency = Unit.SHARES, None
    elif "/" in raw and raw.split("/")[1].lower() == "shares":
        unit, currency = Unit.PER_SHARE, raw.split("/")[0]
    elif len(raw) == _ISO_CURRENCY_LEN and raw.isalpha():
        unit, currency = Unit.CURRENCY, raw
    else:
        return "unit_mismatch"
    if metric is not None and metric.unit_kind is not unit:
        return "unit_mismatch"
    return Quantity(value=value, unit=unit, currency=currency)


def _shape_for(series: _Series, calendar_quarter: int) -> PeriodShape | None:
    if series.period_start is None:  # an instant: a balance-sheet date
        return "annual" if calendar_quarter == 4 else "quarter"
    days = (series.period_end - series.period_start).days + 1
    if 350 <= days <= 380:
        return "annual"
    if 80 <= days <= 100:
        return "quarter"
    return None  # a year-to-date or other span, which is neither


def _period(calendar: FiscalCalendar, series: _Series) -> Period | str:
    try:
        shape = _shape_for(series, locate(calendar, series.period_end).quarter)
        if shape is None:
            return "no_period"
        return label_period(calendar, series.period_end, shape=shape, start=series.period_start)
    except DataQualityError:
        return "no_period"


def _series(
    ctx: ExtractContext,
    view: _Data,
    entity: str,
    *,
    calendar: FiscalCalendar | None,
    series: _Series,
    out: ExtractResult,
) -> None:
    if calendar is None:
        out.reject("no_period", f"{series.concept}: fiscal year-end unknown")
        return
    lookup = ctx.metrics.resolve_field(series.concept)
    metric = lookup.metric
    name = metric.name if metric else series.concept
    note = None if metric else "metric not in the canonical registry; the source's name is kept"
    period = _period(calendar, series)
    if isinstance(period, str):
        out.reject(
            period,
            f"{series.concept} {series.period_start}..{series.period_end}: not a quarter or a year",
        )
        return
    previous: Draft | None = None
    runs = _distinct_runs(series.observations)
    for obs in runs:
        quantity = _quantity(series, obs.value, metric)
        if isinstance(quantity, str):
            out.reject(quantity, f"{series.concept}: unit {series.unit!r} does not fit {name}")
            return
        source = tiered_source(
            ctx,
            out,
            doc_type=DocType.XBRL_FACTS,
            declared_tier=1,
            retrieved_at=view.retrieved_at,
            accession=obs.accession,
            as_of=series.period_end,
            snippet=(
                f"{series.taxonomy}:{series.concept} {series.period_start or 'instant'}"
                f"..{series.period_end} = {obs.value} ({obs.form}, filed {obs.filed})"
            )[:2000],
        )
        gaap = metric.gaap if metric and series.taxonomy == "us-gaap" else None
        draft = numeric_draft(
            ctx,
            entity=entity,
            metric=name,
            quantity=quantity,
            period=period,
            source=source,
            confidence=ctx.config.confidence.structured,
            gaap_basis=gaap,
            origin="sec_xbrl",
            filing_date=obs.filed,
            note=_join(note, "restated in a later filing" if previous else None),
        )
        if previous is not None:
            draft = draft.model_copy(update={"restated": True, "supersedes_key": previous.key})
        out.drafts.append(draft)
        previous = draft


def _distinct_runs(observations: list[_Observation]) -> list[_Observation]:
    """The first filing to report each *consecutive* value, oldest first.

    ``A, A, B`` is two runs; ``A, B, A`` is three, because a figure that went to B and came back is
    a history worth keeping. A value merely repeated by later filings is not a new record.
    """
    runs: list[_Observation] = []
    for obs in sorted(observations, key=lambda o: o.filed):
        if not runs or runs[-1].value != obs.value:
            runs.append(obs)
    return runs


def _join(*notes: str | None) -> str | None:
    return "; ".join(n for n in notes if n) or None


# ======================================================================================== text
def _section(ctx: ExtractContext, view: _Data, entity: str, out: ExtractResult) -> None:
    assert view.section is not None  # noqa: S101 - the caller checked
    filing, section = view.filing, view.section
    doc_type = _FORM_DOC_TYPE.get(filing.form)
    if doc_type is None:
        out.reject("malformed", f"no document type for form {filing.form!r}", len(section.chunks))
        return
    period = _text_period(view, out)
    limit = ctx.config.text.max_text_evidence_per_call
    snippet_max = ctx.config.text.snippet_max_chars
    for chunk in section.chunks[:limit]:
        text = chunk.text.strip()
        if not text:
            out.reject("no_text", f"chunk {chunk.index} of {section.key} is empty")
            continue
        start = chunk.char_span[0] + (len(chunk.text) - len(chunk.text.lstrip()))
        snippet = text[:snippet_max].rstrip()
        source = tiered_source(
            ctx,
            out,
            doc_type=doc_type,
            declared_tier=1,
            retrieved_at=view.retrieved_at,
            url=filing.url,
            accession=filing.accession,
            as_of=filing.period_of_report,
            snippet=snippet,
            char_span=(start, start + len(snippet)),
            raw_hash=filing.raw_sha256,
        )
        out.drafts.append(
            Draft(
                key=fingerprint(
                    "sec-text", entity, filing.accession, section.key, start, text[:200]
                ),
                kind=EvidenceKind.TEXTUAL,
                entity_id=entity,
                text=text[:8000],
                period=period,
                as_of=None if period else midnight(filing.filing_date),
                filing_date=midnight(filing.filing_date),
                source=source,
                extraction_confidence=ctx.config.confidence.verbatim_text,
                scope=section.key,
            )
        )
    left = len(section.chunks) - limit
    if left > 0:
        out.reject("limit", f"{section.key}: {left} chunks beyond the per-call limit", left)


def _text_period(view: _Data, out: ExtractResult) -> Period | None:
    """The period a 10-K or 10-Q's text speaks about; None for forms with no such period."""
    filing = view.filing
    if filing.period_of_report is None or filing.form not in (*_ANNUAL_FORMS, "10-Q"):
        return None
    try:
        calendar = calendar_from_submissions(view.company.ticker, view.company.fiscal_year_end)
        shape: PeriodShape = "annual" if filing.form in _ANNUAL_FORMS else "quarter"
        return label_period(calendar, filing.period_of_report, shape=shape)
    except DataQualityError as exc:
        out.notes.append(
            f"{view.company.ticker}: filing text dated by filing date only ({exc.message})"
        )
        return None
