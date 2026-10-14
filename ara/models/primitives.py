"""Value objects the rest of the domain is built from (PRD §31, §32, §36; Blueprint §5).

Four types, each existing to make a specific class of financial-research error impossible to
represent rather than merely discouraged:

* :class:`Period` — a reporting period always carries its fiscal convention, so "Q3 2024" cannot be
  compared across a January-December filer and an April-March one (FA-3).
* :class:`Quantity` — a number always carries unit, scale and currency, so millions cannot be added
  to billions and a percentage cannot be mistaken for a ratio (source A4.2 "unit confusion").
* :class:`EntityRef` — a company is identified by ticker *and* CIK where known, so cross-company
  contamination is detectable (FA-4).
* :class:`Provenance` — every retrieved fact records where it came from and when, so a citation can
  be verified rather than trusted (FA-2).
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import (
    CURRENCY_UNITS,
    SCALE_FACTORS,
    DocType,
    EntityKind,
    FiscalConvention,
    Scale,
    Unit,
)

__all__ = ["EntityRef", "Period", "Provenance", "Quantity"]

#: Canonical fiscal label: ``FY2024``, ``FY2024Q3`` or ``FY2024H1`` (PRD §31).
FISCAL_LABEL_RE = re.compile(r"^FY(?P<year>\d{4})(?:(?P<part>Q[1-4]|H[12]))?$")

#: ISO 4217 alphabetic currency code.
CURRENCY_RE = re.compile(r"^[A-Z]{3}$")

#: Ticker symbols as EDGAR publishes them: letters, digits, dot and dash.
TICKER_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,14}$")


#: Document types produced locally, which need no URL or accession to be citable.
_LOCAL_DOC_TYPES = frozenset({DocType.CALCULATION, DocType.MEMORY_RECORD, DocType.REPORT})


def _require_utc(value: datetime) -> datetime:
    """Return ``value`` as an aware UTC datetime.

    Raises:
        ValueError: If the datetime is naive. A naive timestamp in financial research is an
            ambiguity waiting to become a temporal error, so it is rejected rather than assumed.
    """
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware (ISO-8601 UTC)")
    return value.astimezone(UTC)


class Period(AraModel):
    """A reporting period, with the fiscal convention that gives its label meaning.

    Args:
        start: First day covered, inclusive.
        end: Last day covered, inclusive.
        fiscal_label: Canonical label, e.g. ``FY2024Q3`` (PRD §31).
        convention: Fiscal-year convention the label is expressed in.
        convention_note: Required when ``convention`` is ``OTHER``, so an unusual calendar is
            described rather than left to the reader to guess.
    """

    start: date
    end: date
    fiscal_label: str = Field(min_length=6, max_length=10)
    convention: FiscalConvention
    convention_note: str | None = None

    @field_validator("fiscal_label")
    @classmethod
    def _canonical_label(cls, value: str) -> str:
        """Reject anything that is not the canonical form."""
        if not FISCAL_LABEL_RE.match(value):
            raise ValueError(
                f"fiscal_label {value!r} is not canonical; expected FY<year>[Q1-4|H1-2], "
                "e.g. FY2024Q3"
            )
        return value

    @model_validator(mode="after")
    def _check_consistency(self) -> Self:
        """Check the dates order, and that the span matches what the label claims."""
        if self.end < self.start:
            raise ValueError(f"period end {self.end} precedes start {self.start}")
        if self.convention is FiscalConvention.OTHER and not self.convention_note:
            raise ValueError("convention_note is required when convention is OTHER")
        match = FISCAL_LABEL_RE.match(self.fiscal_label)
        if match is None:  # pragma: no cover - the field validator already rejected it
            raise ValueError(f"unparsable fiscal_label {self.fiscal_label!r}")
        span_days = (self.end - self.start).days + 1
        part = match.group("part")
        # Generous bounds: a 52/53-week retail quarter and a leap year both have to fit, so these
        # catch an order-of-magnitude mistake (a quarter labelled as a year) rather than an
        # off-by-a-few-days calendar nuance.
        if part is None:
            low, high = 300, 400
            shape = "annual"
        elif part.startswith("H"):
            low, high = 150, 200
            shape = "half-year"
        else:
            low, high = 75, 105
            shape = "quarter"
        if not low <= span_days <= high:
            raise ValueError(
                f"fiscal_label {self.fiscal_label!r} describes a {shape} but the dates span "
                f"{span_days} days"
            )
        return self

    @property
    def fiscal_year(self) -> int:
        """Return the fiscal year the label names."""
        match = FISCAL_LABEL_RE.match(self.fiscal_label)
        if match is None:  # pragma: no cover - guaranteed by validation
            raise ValueError(f"unparsable fiscal_label {self.fiscal_label!r}")
        return int(match.group("year"))

    @property
    def is_quarter(self) -> bool:
        """Return True when the label names a quarter."""
        return "Q" in self.fiscal_label

    def comparable_to(self, other: Period) -> bool:
        """Return True when two periods may be compared directly.

        Same label and same convention. Two periods carrying the same label under different
        conventions cover different months, which is exactly the trap this guards.
        """
        return self.fiscal_label == other.fiscal_label and self.convention is other.convention


class Quantity(AraModel):
    """A number with everything needed to interpret it (PRD §32).

    Args:
        value: The figure exactly as reported, unscaled.
        unit: What it measures.
        scale: Multiplier the report expressed it in.
        currency: ISO 4217 code. Required for currency-denominated units, forbidden otherwise.
        as_reported: The original string, when the source's formatting matters for citation.
    """

    value: Decimal
    unit: Unit
    scale: Scale = Scale.UNITS
    currency: str | None = None
    as_reported: str | None = None

    @field_validator("currency")
    @classmethod
    def _check_currency_code(cls, value: str | None) -> str | None:
        """Require a well-formed ISO 4217 code when one is given."""
        if value is None:
            return None
        upper = value.upper()
        if not CURRENCY_RE.match(upper):
            raise ValueError(f"currency {value!r} is not a 3-letter ISO 4217 code")
        return upper

    @model_validator(mode="after")
    def _check_unit_currency_agreement(self) -> Self:
        """Currency-denominated units need a currency; the rest must not have one."""
        needs_currency = self.unit in CURRENCY_UNITS
        if needs_currency and self.currency is None:
            raise ValueError(f"unit {self.unit.value!r} requires a currency code")
        if not needs_currency and self.currency is not None:
            raise ValueError(
                f"unit {self.unit.value!r} must not carry a currency (got {self.currency!r})"
            )
        if (
            self.unit in {Unit.PERCENT, Unit.RATIO, Unit.BASIS_POINTS}
            and self.scale is not Scale.UNITS
        ):
            raise ValueError(
                f"unit {self.unit.value!r} cannot be scaled (got {self.scale.value!r})"
            )
        return self

    @property
    def base_value(self) -> Decimal:
        """Return the value with its scale applied, for comparison across sources.

        Uses :class:`~decimal.Decimal` throughout: a figure in billions multiplied by a float
        factor is how rounding error enters a financial report.
        """
        return self.value * SCALE_FACTORS[self.scale]

    def same_dimension_as(self, other: Quantity) -> bool:
        """Return True when two quantities measure the same thing in the same currency."""
        return self.unit is other.unit and self.currency == other.currency

    def relative_difference(self, other: Quantity) -> Decimal:
        """Return ``|self - other| / |other|`` on base values, for tolerance checks.

        Raises:
            ValueError: If the units or currencies differ, or ``other`` is zero. Comparing across
                dimensions is the bug, so it is refused rather than coerced.
        """
        if not self.same_dimension_as(other):
            raise ValueError(
                f"cannot compare {self.unit.value}/{self.currency} with "
                f"{other.unit.value}/{other.currency}"
            )
        denominator = other.base_value
        if denominator == 0:
            raise ValueError("cannot take a relative difference against zero")
        return abs(self.base_value - denominator) / abs(denominator)


class EntityRef(AraModel):
    """A resolved entity (Blueprint §3).

    Tickers and CIKs are resolved from the SEC company-tickers file, never guessed by an LLM
    (PRD §14), so ``confidence`` below 1.0 means the *text* was ambiguous, not that the identifier
    was invented.
    """

    name: str = Field(min_length=1, max_length=200)
    kind: EntityKind
    ticker: str | None = None
    cik: str | None = None
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    aliases: tuple[str, ...] = ()

    @field_validator("ticker")
    @classmethod
    def _check_ticker(cls, value: str | None) -> str | None:
        """Normalise and sanity-check a ticker symbol."""
        if value is None:
            return None
        upper = value.upper()
        if not TICKER_RE.match(upper):
            raise ValueError(f"ticker {value!r} is not a plausible symbol")
        return upper

    @field_validator("cik")
    @classmethod
    def _check_cik(cls, value: str | None) -> str | None:
        """Zero-pad a CIK to the ten digits EDGAR uses."""
        if value is None:
            return None
        digits = value.strip().lstrip("0") or "0"
        if not digits.isdigit() or len(digits) > 10:
            raise ValueError(f"cik {value!r} is not a 1-10 digit identifier")
        return digits.zfill(10)

    @model_validator(mode="after")
    def _company_needs_an_identifier(self) -> Self:
        """A company with neither ticker nor CIK cannot be verified, so say so explicitly."""
        unidentified = self.ticker is None and self.cik is None
        if self.kind is EntityKind.COMPANY and unidentified and self.confidence >= 1.0:
            raise ValueError(
                "a company with no ticker and no CIK cannot be fully resolved; "
                "lower confidence or supply an identifier"
            )
        return self


class Provenance(AraModel):
    """Where a piece of data came from (Blueprint §5).

    Args:
        tool: Registry id of the tool that fetched it.
        doc_type: Kind of document.
        tier: Source reliability tier, 1 (best) to 5, from `config/source_tiers.yaml`. The ordering
            was corrected by the Error Audit (ERROR_LOG.md E2).
        url: Location, for web and filing sources.
        accession: SEC accession number, for EDGAR sources.
        retrieved_at: When ARA-1 fetched it.
        as_of: The date the data itself describes, which is not the retrieval date.
        raw_hash: Hash of the raw payload, so a citation can be checked against what was fetched.
        snippet: Short excerpt supporting the extraction.
        char_span: Offsets of ``snippet`` within the source document.
        confidence_penalty: Penalty the tool attached because a fallback source served the call
            (``ToolResult.confidence_penalty``); synthesis subtracts it from confidence (P29).
    """

    tool: str = Field(min_length=1, max_length=64)
    doc_type: DocType
    tier: int = Field(ge=1, le=5)
    url: str | None = None
    accession: str | None = None
    retrieved_at: datetime
    as_of: date | None = None
    raw_hash: str | None = Field(default=None, min_length=8, max_length=64)
    snippet: str | None = Field(default=None, max_length=2000)
    char_span: tuple[int, int] | None = None
    confidence_penalty: float = Field(default=0.0, ge=0.0, le=1.0)

    @field_validator("retrieved_at")
    @classmethod
    def _utc_retrieved_at(cls, value: datetime) -> datetime:
        """Require an aware UTC timestamp."""
        return _require_utc(value)

    @model_validator(mode="after")
    def _check_locatability(self) -> Self:
        """A retrieved source must be locatable, and a span must be well-formed."""
        locatable = self.url or self.accession
        if self.doc_type not in _LOCAL_DOC_TYPES and not locatable:
            raise ValueError(
                f"doc_type {self.doc_type.value!r} needs a url or an accession number so the "
                "citation can be verified"
            )
        if self.char_span is not None:
            start, end = self.char_span
            if start < 0 or end < start:
                raise ValueError(f"char_span {self.char_span} is not a valid [start, end] range")
        return self
