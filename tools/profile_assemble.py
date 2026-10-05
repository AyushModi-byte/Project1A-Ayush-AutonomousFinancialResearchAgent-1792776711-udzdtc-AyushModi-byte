"""Assembling a ``company_profile`` from what the sources returned (T08).

Pure functions over already-fetched, typed inputs - no I/O - so every rule (which source wins a
field, what counts as a conflict, when a company is "recently listed") is testable with a literal.

**Precedence.** SEC is tier 1 and FMP tier 2 (``config/source_tiers.yaml``), so identity facts
(legal name, CIK, exchange, fiscal year end, address, SIC) come from SEC and market facts
(market cap,
sector, industry, employees) from FMP, which SEC does not carry. Where both state the same fact and
differ, the SEC value is the field, FMP's is in a :class:`~tools.profile_models.Conflict`.

**The entity guard.** FMP is keyed by ticker, SEC's registry by ticker too, and tickers are reused.
Before any FMP value is used, its CIK must equal the CIK SEC lists for the ticker; when FMP gives no
CIK (it did not, for a company listed days earlier) the legal names must agree after normalisation.
Otherwise **none** of FMP's data is used and an ``entity_mismatch`` conflict says why.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Final

from tools.profile_conflicts import (
    address_conflict,
    company_names_agree,
    same_exchange,
)
from tools.profile_fmp import FmpProfile
from tools.profile_models import (
    Address,
    Conflict,
    ConflictValue,
    FiscalYearEnd,
    ListingStatus,
    Origin,
    SicInfo,
    Sourced,
)
from tools.profile_sec import AnnualReport, CoverPageShares, ProxyStatement
from tools.sec_index import CompanyRef, Submissions

__all__ = [
    "RECENT_IPO_DAYS",
    "ProfileInputs",
    "address_from_sec",
    "entity_guard",
    "fiscal_year_end",
    "fmp_origin",
    "identity_conflicts",
    "listing_status",
    "scalar_conflict",
    "sec_origin",
    "sic_info",
]

RECENT_IPO_DAYS: Final[int] = 365
_MONTHS: Final[list[str]] = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
_REGISTRATION_FORMS: Final[frozenset[str]] = frozenset({"424B4", "8-A12B"})
_ANNUAL_FORMS: Final[frozenset[str]] = frozenset({"10-K", "10-K405", "20-F", "40-F"})
_SEC_URL = "https://data.sec.gov/submissions/CIK{cik}.json"


@dataclass(frozen=True, slots=True)
class ProfileInputs:
    """Everything the sources returned. ``None`` means the source gave nothing, never "zero"."""

    ticker: str
    now: datetime
    company: CompanyRef
    subs: Submissions
    fmp: FmpProfile | None
    annual: AnnualReport | None
    proxy: ProxyStatement | None
    shares: CoverPageShares | None


def sec_origin(inputs: ProfileInputs, note: str | None = None) -> Origin:
    """Origin of an identity fact: SEC's submissions file, current as of retrieval."""
    return Origin(
        source="sec_submissions",
        as_of=inputs.now.date(),
        url=_SEC_URL.format(cik=inputs.company.cik),
        retrieved_at=inputs.now,
        note=note or "SEC's submissions file is current as of retrieval",
    )


def fmp_origin(
    fmp: FmpProfile, as_of: date | None, url: str | None = None, note: str | None = None
) -> Origin:
    """Origin of an FMP value.

    FMP dates some values (market cap, share count) and not others (sector, description, the officer
    list). An undated value is dated by *retrieval* and says so in its note, so every origin has an
    ``as_of`` and none is passed off as describing an earlier day than ARA-1 can vouch for.
    """
    if as_of is None:
        as_of = fmp.retrieved_at.date()
        note = f"{note}; " if note else ""
        note += "FMP states no date for this; dated by retrieval"
    return Origin(
        source="fmp", as_of=as_of, url=url or fmp.url, retrieved_at=fmp.retrieved_at, note=note
    )


# ================================================================================ entity guard
def entity_guard(fmp: FmpProfile, company: CompanyRef, now: datetime) -> Conflict | None:
    """Return an ``entity_mismatch`` conflict when FMP's company is not SEC's, else None."""
    if fmp.cik is not None:
        if fmp.cik == company.cik:
            return None
        why = f"FMP's CIK {fmp.cik} is not SEC's CIK {company.cik} for this ticker"
    elif fmp.name and company_names_agree(fmp.name, company.name):
        return None
    else:
        why = "FMP gave no CIK and its company name does not match SEC's"
    origin_sec = Origin(
        source="sec_submissions",
        as_of=now.date(),
        retrieved_at=now,
        url=_SEC_URL.format(cik=company.cik),
    )
    return Conflict(
        field="entity",
        kind="entity_mismatch",
        severity="high",
        values=(
            ConflictValue(value=f"{company.name} (CIK {company.cik})", origin=origin_sec),
            ConflictValue(
                value=f"{fmp.name or '?'} (CIK {fmp.cik or 'not given'})",
                origin=fmp_origin(fmp, None),
            ),
        ),
        explanation=f"{why}. None of FMP's data was used: it may describe another company.",
    )


# ================================================================================ identity
def fiscal_year_end(raw: str | None) -> FiscalYearEnd | None:
    """Parse SEC's ``MMDD`` fiscal year end; None if absent or not a calendar date."""
    if raw is None or len(raw) != 4 or not raw.isdigit():
        return None
    month, day = int(raw[:2]), int(raw[2:])
    if not 1 <= month <= 12 or not 1 <= day <= 31:
        return None
    return FiscalYearEnd(mmdd=raw, month=month, day=day, label=f"{_MONTHS[month - 1]} {day}")


def _title(value: str | None) -> str | None:
    """SEC prints cities in capitals; show them as words, leave mixed case alone."""
    return value.title() if value and value.isupper() else value


def address_from_sec(subs: Submissions) -> Address | None:
    """SEC's business address as the profile's :class:`Address`."""
    raw = subs.business_address
    if raw is None:
        return None
    street = ", ".join(p for p in (raw.street1, raw.street2) if p) or None
    return Address(
        street=_title(street),
        city=_title(raw.city),
        state=raw.state_or_country,
        postal_code=raw.postal_code,
        country="foreign" if raw.is_foreign else "US",
    )


def sic_info(subs: Submissions) -> SicInfo | None:
    """SEC's SIC code and description, if the company has one."""
    if subs.sic and len(subs.sic) == 4 and subs.sic.isdigit():
        return SicInfo(code=subs.sic, description=subs.sic_description)
    return None


def identity_conflicts(inputs: ProfileInputs, fmp: FmpProfile | None) -> list[Conflict]:
    """Name, exchange and headquarters disagreements between SEC and FMP."""
    if fmp is None:
        return []
    sec = sec_origin(inputs)
    found: list[Conflict] = []
    if fmp.name and not company_names_agree(fmp.name, inputs.company.name):
        found.append(
            scalar_conflict(
                "name",
                "name",
                "low",
                inputs.company.name,
                sec,
                fmp.name,
                fmp_origin(fmp, None),
                "The legal name differs by more than case, punctuation or corporate suffix.",
            )
        )
    exchange = inputs.subs.exchanges[0] if inputs.subs.exchanges else None
    if exchange and fmp.exchange and not same_exchange(exchange, fmp.exchange):
        found.append(
            scalar_conflict(
                "exchange",
                "exchange",
                "medium",
                exchange,
                sec,
                fmp.exchange,
                fmp_origin(fmp, None),
                "The sources name different listing venues.",
            )
        )
    sec_address = address_from_sec(inputs.subs)
    fmp_address = Address(
        street=fmp.street,
        city=fmp.city,
        state=fmp.state,
        postal_code=fmp.postal_code,
        country=fmp.country,
    )
    if sec_address and address_conflict(sec_address, fmp_address):
        found.append(
            scalar_conflict(
                "headquarters",
                "headquarters",
                "low",
                f"{sec_address.city}, {sec_address.state}",
                sec,
                f"{fmp.city}, {fmp.state}",
                fmp_origin(fmp, None),
                "The sources place the headquarters in different cities or states (SEC gives "
                "the principal business address; FMP does not say what its address is).",
            )
        )
    return found


def scalar_conflict(
    field: str, kind: str, severity: str, a: str, oa: Origin, b: str, ob: Origin, why: str
) -> Conflict:
    """A two-sided conflict between two sources' values for one scalar field."""
    return Conflict(
        field=field,
        kind=kind,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        values=(ConflictValue(value=a, origin=oa), ConflictValue(value=b, origin=ob)),
        explanation=why,
    )


# ================================================================================ listing
def listing_status(inputs: ProfileInputs, fmp: FmpProfile | None) -> ListingStatus:
    """Judge from SEC's index whether the company has a history, and say why (FR-009)."""
    subs = inputs.subs
    first = subs.first_filing_date
    registrations = [f.filing_date for f in subs.filings if f.form in _REGISTRATION_FORMS]
    has_annual = any(f.form in _ANNUAL_FORMS for f in subs.filings)
    today = inputs.now.date()
    age_days = (today - first).days if first else None
    reasons: list[str] = []
    recent = False
    if age_days is not None and age_days < RECENT_IPO_DAYS:
        recent = True
        reasons.append(
            f"its first SEC filing ({first}) is {age_days} days old, under {RECENT_IPO_DAYS}"
        )
    if not has_annual:
        recent = recent or bool(registrations)
        reasons.append("no annual report (10-K, 20-F or 40-F) is on file")
    if recent:
        reasons.append(
            "first_sec_filing_date may be a confidential draft registration (DRS) made months "
            "before the listing; registration_filing_date is the first sign of the listing itself"
        )
    ipo = None
    if fmp is not None and fmp.ipo_date is not None:
        ipo = Sourced[date](
            value=fmp.ipo_date, origin=fmp_origin(fmp, today, None, "FMP's IPO date")
        )
    return ListingStatus(
        status="recent_ipo" if recent else "established",
        first_sec_filing_date=first,
        registration_filing_date=min(registrations) if registrations else None,
        ipo_date=ipo,
        has_annual_report=has_annual,
        months_since_first_filing=round(age_days / 30.44, 1) if age_days is not None else None,
        reasons=tuple(reasons),
    )
