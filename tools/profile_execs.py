"""Executive records and leadership-change filings for ``company_profile`` (T08).

One record per person per source, each with its own date; conflicts come from
:mod:`tools.profile_conflicts` and are annotated with the 8-K Item 5.02 filings that may explain
them.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from tools.profile_assemble import RECENT_IPO_DAYS, ProfileInputs, fmp_origin
from tools.profile_conflicts import executive_conflicts
from tools.profile_fmp import FmpProfile
from tools.profile_models import Conflict, Executive, LeadershipFiling, Origin, ProfileSource
from tools.profile_officers import ParsedOfficers
from tools.sec_client import EdgarClient
from tools.sec_index import Submissions

__all__ = ["all_executive_conflicts", "executives_from_sources", "leadership_filings"]


def executives_from_sources(inputs: ProfileInputs, fmp: FmpProfile | None) -> tuple[Executive, ...]:
    """One record per person per source, each with its own origin and date."""
    people: list[Executive] = []
    if inputs.annual and inputs.annual.officers:
        people.extend(
            _sec_people(
                inputs.annual.officers,
                "sec_10k",
                inputs,
                inputs.annual.record.accession,
                inputs.annual.url,
                inputs.annual.record.filing_date,
                "the 10-K's own 'as of' date",
            )
        )
    if inputs.proxy and inputs.proxy.officers:
        people.extend(
            _sec_people(
                inputs.proxy.officers,
                "sec_def14a",
                inputs,
                inputs.proxy.record.accession,
                inputs.proxy.url,
                inputs.proxy.record.filing_date,
                "the proxy statement's filing date; it states no 'as of' date",
            )
        )
    if fmp is not None:
        origin = fmp_origin(
            fmp,
            fmp.retrieved_at.date(),
            f"{fmp.url.rsplit('/', 1)[0]}/key-executives?symbol={fmp.symbol}",
            "FMP does not date its officer list; dated by retrieval",
        )
        people.extend(
            Executive(name=e.name, title=e.title, origin=origin) for e in fmp.executives if e.active
        )
    return tuple(people)


def _sec_people(
    parsed: ParsedOfficers,
    source: ProfileSource,
    inputs: ProfileInputs,
    accession: str,
    url: str,
    filed: date,
    basis: str,
) -> list[Executive]:
    as_of = parsed.as_of or filed
    note = None if parsed.as_of else f"as_of is {basis}"
    return [
        Executive(
            name=row.name,
            title=row.title,
            age=row.age,
            origin=Origin(
                source=source,
                as_of=as_of,
                url=url,
                accession=accession,
                retrieved_at=inputs.now,
                char_span=row.char_span,
                note=note,
            ),
        )
        for row in parsed.officers
    ]


def all_executive_conflicts(
    executives: tuple[Executive, ...], leadership: tuple[LeadershipFiling, ...]
) -> list[Conflict]:
    """Executive conflicts, each pointing at 8-K Item 5.02 filings made after its earlier source."""
    found = executive_conflicts(executives)
    if not found or not leadership:
        return found
    out: list[Conflict] = []
    for conflict in found:
        if conflict.kind != "executive_role":
            out.append(conflict)
            continue
        earliest = min((v.origin.as_of for v in conflict.values if v.origin.as_of), default=None)
        later = [f for f in leadership if earliest and f.filing_date > earliest]
        extra = (
            f" {len(later)} 8-K filing(s) reporting an officer change (Item 5.02) were made after "
            f"{earliest}: see leadership_filings."
            if later
            else ""
        )
        out.append(
            conflict.model_copy(update={"explanation": (conflict.explanation + extra)[:800]})
        )
    return out


def leadership_filings(
    subs: Submissions, client: EdgarClient, now: datetime
) -> tuple[LeadershipFiling, ...]:
    """8-Ks of the last 12 months reporting an officer change (Item 5.02), newest first."""
    since = now.date() - timedelta(days=RECENT_IPO_DAYS)
    rows = [
        f
        for f in subs.filings
        if f.form == "8-K"
        and f.items
        and "5.02" in f.items.split(",")
        and f.filing_date >= since
        and f.primary_document
    ]
    rows.sort(key=lambda f: f.filing_date, reverse=True)
    return tuple(
        LeadershipFiling(
            accession=f.accession,
            filing_date=f.filing_date,
            items=f.items or "",
            url=client.document_url(subs.cik, f.accession, f.primary_document or ""),
        )
        for f in rows[:5]
    )
