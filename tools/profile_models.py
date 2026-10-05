"""Argument and result models for ``company_profile`` (T08).

**Every field carries its origin.** A profile is a bundle of claims from different places and dates
- a legal name from SEC, a market cap from FMP, a description from a 10-K filed months ago -
so each value is a :class:`Sourced` pair: the value and an :class:`Origin` saying which source gave
it, *as of when*, where to find it (URL or accession) and when ARA-1 retrieved it. A field with no
origin is not representable, which is how "all fields carry provenance/as_of" is enforced rather
than hoped for.

**Disagreement is data, not a choice made silently.** Where two sources describe the same fact
differently - executives above all - the result carries a :class:`Conflict` holding *each* source's
value with its own origin; the chosen field is the better-tiered source's, and the conflict says
what was passed over.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Generic, Literal, TypeVar

from pydantic import Field, field_validator

from ara.models.base import AraModel

__all__ = [
    "Address",
    "CompanyProfileArgs",
    "CompanyProfileData",
    "Conflict",
    "ConflictValue",
    "Executive",
    "ExecutiveSourceReport",
    "FiscalYearEnd",
    "LeadershipFiling",
    "ListingStatus",
    "MarketCapInfo",
    "Origin",
    "ProfileSource",
    "ShareCount",
    "SicInfo",
    "Sourced",
]

ProfileSource = Literal["fmp", "sec_submissions", "sec_10k", "sec_def14a", "sec_xbrl"]
T = TypeVar("T")


class Origin(AraModel):
    """Where one value came from and how current it is."""

    source: ProfileSource
    as_of: date | None = Field(
        default=None,
        description="The date the value describes (a filing's date, a filing's stated 'as of', a "
        "market-data date). None only when the source gives no date at all, which the result "
        "then discloses.",
    )
    url: str | None = None
    accession: str | None = Field(default=None, description="SEC accession number, if a filing.")
    retrieved_at: datetime
    char_span: tuple[int, int] | None = Field(
        default=None, description="Offsets of an excerpt within the filing text read."
    )
    note: str | None = None


class Sourced(AraModel, Generic[T]):
    """A value and its origin."""

    value: T
    origin: Origin


class SicInfo(AraModel):
    """SEC's Standard Industrial Classification of the registrant."""

    code: str = Field(pattern=r"^\d{4}$")
    description: str | None = None


class FiscalYearEnd(AraModel):
    """The fiscal year end as SEC records it (``MMDD``)."""

    mmdd: str = Field(pattern=r"^\d{4}$")
    month: int = Field(ge=1, le=12)
    day: int = Field(ge=1, le=31)
    label: str = Field(description="Human form, e.g. 'June 30'.")


class Address(AraModel):
    """Headquarters / principal business address."""

    street: str | None = None
    city: str | None = None
    state: str | None = None
    postal_code: str | None = None
    country: str | None = None


class ShareCount(AraModel):
    """A share count, its meaning and its date."""

    value: int = Field(gt=0)
    basis: Literal["outstanding", "cover_page_outstanding"] = Field(
        description="'outstanding' = FMP's figure (it cites the filing it read); "
        "'cover_page_outstanding' = dei:EntityCommonStockSharesOutstanding from SEC XBRL."
    )
    origin: Origin


class MarketCapInfo(AraModel):
    """Market capitalisation, dated, with the share counts it can be checked against."""

    value: float = Field(gt=0)
    currency: str
    origin: Origin
    price: float | None = Field(
        default=None, description="The share price in the same FMP profile, undated by FMP."
    )
    share_count: ShareCount | None = Field(
        default=None, description="Share count with its source: FMP's, citing a filing."
    )
    share_count_sec: ShareCount | None = Field(
        default=None, description="The independent SEC cover-page count, when one is unambiguous."
    )
    notes: tuple[str, ...] = ()


class Executive(AraModel):
    """One officer as one source lists them; the same person from two sources is two records."""

    name: str
    title: str
    age: int | None = Field(default=None, ge=18, le=120)
    origin: Origin


class ExecutiveSourceReport(AraModel):
    """What each executive source yielded, so a short list is explained, not mysterious."""

    source: ProfileSource
    status: Literal["ok", "unavailable", "none_listed", "unparsed"]
    count: int = Field(default=0, ge=0)
    as_of: date | None = None
    detail: str | None = Field(default=None, max_length=500)


class LeadershipFiling(AraModel):
    """An 8-K reporting an officer or director change (Item 5.02), for the reader to open."""

    accession: str
    filing_date: date
    url: str
    items: str


class ListingStatus(AraModel):
    """Whether the company has a history, judged from SEC's filing index (FR-009)."""

    status: Literal["established", "recent_ipo"]
    first_sec_filing_date: date | None = None
    registration_filing_date: date | None = Field(
        default=None,
        description="Earliest 424B4 or 8-A12B in the index: the first sign of an actual listing.",
    )
    ipo_date: Sourced[date] | None = Field(
        default=None, description="FMP's IPO date, when it gives one."
    )
    has_annual_report: bool
    months_since_first_filing: float | None = None
    reasons: tuple[str, ...] = ()


class ConflictValue(AraModel):
    """One source's side of a disagreement."""

    value: str
    origin: Origin


class Conflict(AraModel):
    """Two or more sources disagree. Nothing is averaged and nothing is dropped."""

    field: str = Field(description="e.g. 'name', 'headquarters', 'executive:CEO'.")
    kind: Literal[
        "entity_mismatch",
        "name",
        "exchange",
        "headquarters",
        "share_count",
        "market_cap_shares",
        "executive_role",
        "executive_membership",
    ]
    severity: Literal["high", "medium", "low"]
    values: tuple[ConflictValue, ...] = Field(min_length=2)
    explanation: str = Field(max_length=800)


class CompanyProfileArgs(AraModel):
    """Arguments of ``company_profile``: the ``ticker``."""

    ticker: str = Field(min_length=1, max_length=16, description="US-listed ticker, e.g. 'MSFT'.")

    @field_validator("ticker")
    @classmethod
    def _normalise(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned or not all(c.isalnum() or c in ".-" for c in cleaned):
            raise ValueError("ticker must be letters, digits, '.' or '-'")
        return cleaned


class CompanyProfileData(AraModel):
    """Result of one ``company_profile`` call."""

    ticker: str
    retrieved_at: datetime
    name: Sourced[str]
    cik: Sourced[str]
    exchange: Sourced[str] | None = None
    sector: Sourced[str] | None = Field(default=None, description="FMP's classification.")
    industry: Sourced[str] | None = Field(default=None, description="FMP's classification.")
    sic: Sourced[SicInfo] | None = Field(default=None, description="SEC's classification.")
    description: Sourced[str] | None = Field(
        default=None,
        description="Primary: the opening of the latest 10-K's Item 1, verbatim. Falls back to "
        "FMP's text, labelled in its origin note, when no 10-K is available.",
    )
    description_alt: Sourced[str] | None = Field(
        default=None, description="FMP's description - a provider-written summary, not the filing."
    )
    market_cap: MarketCapInfo | None = None
    fiscal_year_end: Sourced[FiscalYearEnd] | None = None
    headquarters: Sourced[Address] | None = None
    employees: Sourced[int] | None = None
    executives: tuple[Executive, ...] = Field(
        default=(), description="One record per person per source; compare via ``conflicts``."
    )
    executive_sources: tuple[ExecutiveSourceReport, ...] = ()
    leadership_filings: tuple[LeadershipFiling, ...] = ()
    listing: ListingStatus
    conflicts: tuple[Conflict, ...] = ()
    sources_used: tuple[ProfileSource, ...]
    disclosures: tuple[str, ...] = ()
