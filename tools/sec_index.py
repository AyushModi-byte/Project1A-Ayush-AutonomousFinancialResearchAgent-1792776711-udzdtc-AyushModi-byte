"""SEC's company registry and filing index, as typed models (T01).

Two JSON documents describe *what exists* on EDGAR before any filing is read: the company-tickers
file (ticker -> CIK) and each company's submissions file (every filing, as parallel arrays). They
are parsed here, away from the HTTP client, because the shapes are SEC's and the failure modes are
parsing failures rather than network ones - and because a parser with no I/O is testable with a
literal.

SEC publishes the filing index column-wise (``accessionNumber: [...]``, ``form: [...]`` ...), so
:func:`parse_filing_block` zips columns into rows, tolerating short or absent columns and skipping a
row too malformed to cite instead of discarding the whole index.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import Field

from ara.errors import SchemaValidationError
from ara.models.base import AraModel

__all__ = [
    "Address",
    "CompanyRef",
    "FilingRecord",
    "OlderFile",
    "Submissions",
    "first_filing_date",
    "older_files",
    "optional_text",
    "parse_address",
    "parse_filing_block",
    "parse_tickers",
    "tickers_from_cache",
    "tickers_to_cache",
]


class CompanyRef(AraModel):
    """A resolved SEC registrant."""

    ticker: str = Field(min_length=1, max_length=16)
    cik: str = Field(pattern=r"^\d{10}$")
    name: str = Field(min_length=1, max_length=300)


class FilingRecord(AraModel):
    """One row of a company's filing index."""

    accession: str = Field(pattern=r"^\d{10}-\d{2}-\d{6}$")
    form: str = Field(min_length=1, max_length=20)
    filing_date: date
    report_date: date | None = None
    primary_document: str | None = None
    items: str | None = None
    is_inline_xbrl: bool = False
    size: int | None = Field(default=None, ge=0)


class Address(AraModel):
    """A postal address as SEC's submissions file gives it."""

    street1: str | None = None
    street2: str | None = None
    city: str | None = None
    state_or_country: str | None = Field(default=None, description="Two-letter code as filed.")
    state_or_country_description: str | None = None
    postal_code: str | None = None
    is_foreign: bool = False


class Submissions(AraModel):
    """A company's identity facts plus the filings relevant to a lookup."""

    cik: str = Field(pattern=r"^\d{10}$")
    name: str
    sic: str | None = None
    sic_description: str | None = None
    fiscal_year_end: str | None = None
    exchanges: tuple[str, ...] = ()
    tickers: tuple[str, ...] = ()
    filings: tuple[FilingRecord, ...] = ()
    first_filing_date: date | None = Field(
        default=None,
        description="Earliest filing date SEC's index holds for the company, including archived "
        "index pages (their ``filingFrom``) that were not downloaded. May be a confidential draft "
        "registration (DRS), so it is not the listing date.",
    )
    business_address: Address | None = None
    state_of_incorporation: str | None = None
    entity_type: str | None = None
    former_names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class OlderFile:
    """A pointer to an archived page of the filing index."""

    name: str
    filing_from: date
    filing_to: date


def optional_text(value: Any) -> str | None:
    """Return ``value`` as a non-empty string, else None."""
    return str(value) if value not in (None, "") else None


def parse_tickers(payload: Any) -> dict[str, CompanyRef]:
    """Index SEC's company-tickers file by ticker.

    Raises:
        ara.errors.SchemaValidationError: If the file is not the expected object of rows.
    """
    if not isinstance(payload, Mapping):
        raise SchemaValidationError("company_tickers.json is not an object")
    mapping: dict[str, CompanyRef] = {}
    for row in payload.values():
        try:
            ticker = str(row["ticker"]).upper()
            mapping.setdefault(
                ticker,
                CompanyRef(
                    ticker=ticker, cik=f"{int(row['cik_str']):010d}", name=str(row["title"])
                ),
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not mapping:
        raise SchemaValidationError("company_tickers.json held no usable rows")
    return mapping


def tickers_to_cache(mapping: Mapping[str, CompanyRef]) -> dict[str, Any]:
    """Compact the ticker map for the JSON cache.

    Stored as an ordered list: the cache writes object keys sorted, and the file's own order decides
    which ticker is a registrant's primary one (JPMorgan's ``JPM`` before its note ``AMJB``).
    """
    return {"ordered": [[key, ref.cik, ref.name] for key, ref in mapping.items()]}


def tickers_from_cache(payload: Mapping[str, Any]) -> dict[str, CompanyRef] | None:
    """Rebuild the ticker map from its cached form; None for an older, order-losing entry."""
    rows = payload.get("ordered")
    if not isinstance(rows, list):
        return None
    return {ticker: CompanyRef(ticker=ticker, cik=cik, name=name) for ticker, cik, name in rows}


def parse_address(block: Any) -> Address | None:
    """Read one address block of a submissions document; None when absent or empty."""
    if not isinstance(block, Mapping):
        return None
    address = Address(
        street1=optional_text(block.get("street1")),
        street2=optional_text(block.get("street2")),
        city=optional_text(block.get("city")),
        state_or_country=optional_text(block.get("stateOrCountry")),
        state_or_country_description=optional_text(block.get("stateOrCountryDescription")),
        postal_code=optional_text(block.get("zipCode")),
        is_foreign=bool(block.get("isForeignLocation")),
    )
    return address if address.model_dump(exclude={"is_foreign"}, exclude_none=True) else None


def first_filing_date(document: Mapping[str, Any]) -> date | None:
    """Earliest date in the index: the recent block's oldest row or any archive's ``filingFrom``."""
    candidates: list[date] = [
        row.filing_date for row in parse_filing_block(document.get("filings", {}).get("recent", {}))
    ]
    candidates.extend(older.filing_from for older in older_files(document))
    return min(candidates) if candidates else None


def older_files(document: Mapping[str, Any]) -> list[OlderFile]:
    """List the archived index pages a submissions document points at."""
    older: list[OlderFile] = []
    for entry in document.get("filings", {}).get("files", []):
        try:
            older.append(
                OlderFile(
                    name=str(entry["name"]),
                    filing_from=date.fromisoformat(entry["filingFrom"]),
                    filing_to=date.fromisoformat(entry["filingTo"]),
                )
            )
        except (KeyError, ValueError):
            continue
    return older


def parse_filing_block(block: Mapping[str, Any]) -> list[FilingRecord]:
    """Turn SEC's column-oriented filing block into rows, skipping rows too malformed to use."""
    accessions = block.get("accessionNumber", [])
    records: list[FilingRecord] = []
    for index, accession in enumerate(accessions):
        try:
            records.append(
                FilingRecord(
                    accession=accession,
                    form=_column(block, "form", index) or "",
                    filing_date=date.fromisoformat(_column(block, "filingDate", index) or ""),
                    report_date=_optional_date(_column(block, "reportDate", index)),
                    primary_document=_column(block, "primaryDocument", index),
                    items=_column(block, "items", index),
                    is_inline_xbrl=bool(_column(block, "isInlineXBRL", index)),
                    size=_optional_int(_column(block, "size", index)),
                )
            )
        except ValueError:
            continue
    return records


def _column(block: Mapping[str, Any], name: str, index: int) -> Any:
    """Return row ``index`` of column ``name``, or None when the column is short or absent."""
    values = block.get(name)
    if isinstance(values, list) and index < len(values):
        return values[index] or None
    return None


def _optional_date(value: Any) -> date | None:
    """Parse an ISO date, treating blank as absent."""
    return date.fromisoformat(value) if value else None


def _optional_int(value: Any) -> int | None:
    """Parse an integer, treating blank as absent."""
    return int(value) if value not in (None, "") else None
