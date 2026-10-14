"""Extractor for ``company_profile`` (T08): sourced facts about a company, one record each (P27).

T08 returns a profile whose every field carries its own origin (which source, as of when, which
filing). That is already the shape evidence wants, so each fact becomes one record with *its*
source, tier and date, never the profile's average. Two sources that disagree (the Apple CEO
example in ``docs/tools/company_profile.md``) therefore stay two records for the conflict stage,
instead of one being silently preferred here.

A profile fact is a **point in time** (a headcount at a date, a market capitalisation on a day), not
a figure for a reporting period, so these are textual records with an ``as_of`` date. Where the fact
is a number - employees, market capitalisation - the record also carries it as a ``quantity``, so
the synthesis stage compares numbers rather than parsing sentences. (A numeric record needs a
period; making these numeric would mean inventing one.)

Executives are also reported to the entity directory (``ExtractResult.executives``), which is how a
later text that mentions "Satya Nadella" is recognised as being about Microsoft this run - from the
filing, not from a list in the repository.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, ValidationError

from ara.models.enums import DocType, EvidenceKind, Unit
from ara.models.primitives import Quantity
from synthesis.normalize.common import (
    ExtractContext,
    entity_for,
    fingerprint,
    midnight,
    tiered_source,
)
from synthesis.normalize.models import Draft, ExtractResult

__all__ = ["extract_company_profile"]

_DOC_TYPE: Final[dict[str, DocType]] = {
    "sec_10k": DocType.FILING_10K,
    "sec_def14a": DocType.FILING_DEF14A,
    "sec_xbrl": DocType.XBRL_FACTS,
    "sec_submissions": DocType.COMPANY_PROFILE,
    "fmp": DocType.COMPANY_PROFILE,
}


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _Origin(_View):
    source: str
    as_of: date | None = None
    url: str | None = None
    accession: str | None = None
    retrieved_at: datetime


class _Sourced(_View):
    value: Any
    origin: _Origin


class _Market(_View):
    value: float
    currency: str
    origin: _Origin


class _Executive(_View):
    name: str
    title: str
    origin: _Origin


class _Listing(_View):
    status: str
    reasons: list[str] = []


class _Data(_View):
    ticker: str
    retrieved_at: datetime
    description: _Sourced | None = None
    market_cap: _Market | None = None
    fiscal_year_end: _Sourced | None = None
    headquarters: _Sourced | None = None
    employees: _Sourced | None = None
    executives: list[_Executive] = []
    listing: _Listing | None = None


def extract_company_profile(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn a T08 profile into one evidence record per sourced fact."""
    try:
        view = _Data.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"company_profile payload unreadable: {exc.errors()[0]['msg']}")
        return
    entity = entity_for(ctx, view.ticker, out)
    if entity is None:
        out.reject("no_entity", "the profile names no company")
        return

    def add(
        kind: str,
        origin: _Origin,
        text: str,
        *,
        metric: str | None = None,
        quantity: Quantity | None = None,
        scope: str | None = None,
    ) -> None:
        doc_type = _DOC_TYPE.get(origin.source)
        if doc_type is None or not (origin.url or origin.accession):
            out.reject("malformed", f"{kind}: source {origin.source!r} cannot be cited")
            return
        declared = 1 if origin.source.startswith("sec") else 2
        when = origin.as_of or origin.retrieved_at.date()
        source = tiered_source(
            ctx,
            out,
            doc_type=doc_type,
            declared_tier=declared,
            retrieved_at=origin.retrieved_at,
            url=origin.url,
            accession=origin.accession,
            as_of=when,
            snippet=text[: ctx.config.text.snippet_max_chars],
        )
        out.drafts.append(
            Draft(
                key=fingerprint("profile", entity, kind, origin.source, text[:160], when),
                kind=EvidenceKind.TEXTUAL,
                entity_id=entity,
                metric=metric,
                quantity=quantity,
                text=text[:8000],
                as_of=midnight(when),
                source=source,
                extraction_confidence=ctx.config.confidence.structured,
                scope=scope,
            )
        )

    if view.description is not None and isinstance(view.description.value, str):
        add("description", view.description.origin, view.description.value)
    if view.employees is not None and isinstance(view.employees.value, int):
        count = Quantity(value=Decimal(view.employees.value), unit=Unit.COUNT)
        add(
            "employees",
            view.employees.origin,
            f"{entity} had {view.employees.value:,} employees",
            metric="Employees",
            quantity=count,
        )
    if view.market_cap is not None:
        cap = Quantity(
            value=Decimal(str(view.market_cap.value)),
            unit=Unit.CURRENCY,
            currency=view.market_cap.currency,
        )
        add(
            "market_cap",
            view.market_cap.origin,
            f"{entity} market capitalisation {view.market_cap.value:,.0f} "
            f"{view.market_cap.currency}",
            metric="MarketCapitalization",
            quantity=cap,
        )
    if view.fiscal_year_end is not None and isinstance(view.fiscal_year_end.value, dict):
        label = view.fiscal_year_end.value.get("label")
        if label:
            add(
                "fiscal_year_end", view.fiscal_year_end.origin, f"{entity} fiscal year ends {label}"
            )
    if view.headquarters is not None and isinstance(view.headquarters.value, dict):
        parts = [
            view.headquarters.value.get(k)
            for k in ("street", "city", "state", "postal_code", "country")
        ]
        place = ", ".join(str(p) for p in parts if p)
        if place:
            add("headquarters", view.headquarters.origin, f"{entity} headquarters: {place}")
    for person in view.executives:
        add(
            "executive",
            person.origin,
            f"{person.name}, {person.title}",
            scope="executive_officer",
        )
        out.executives.append((entity, person.name))
    if view.listing is not None and view.listing.status == "recent_ipo" and view.listing.reasons:
        out.notes.append(f"{entity} is a recent listing: {'; '.join(view.listing.reasons)}")
