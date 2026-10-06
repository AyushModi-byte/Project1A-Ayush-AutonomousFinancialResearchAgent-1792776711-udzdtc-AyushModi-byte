"""Argument and result models for ``peer_comparison`` (T09).

The result is built so that nothing in it is a bare number or an unexplained absence:

* a **cell** is a value with the period it describes, the provider and source field it came from,
  its tier and retrieval time - or ``None`` *with a reason*;
* a **peer** is a candidate with every piece of evidence the selection used (sources that proposed
  it, SIC match level, market cap and its date, the score) and why it was kept or dropped;
* **fiscal alignment** is stated per company, in days from the subject, not assumed.

Values are :class:`~decimal.Decimal` in base units (a revenue of $331.8 billion is
``331839000000``), exactly as ``financial_data_api`` returns them.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from ara.models.enums import Unit
from tools.profile_models import Origin, SicInfo, Sourced

__all__ = [
    "Alignment",
    "CompanyPeriod",
    "Comparability",
    "LlmReport",
    "MatrixCell",
    "MatrixRow",
    "PeerCandidate",
    "PeerComparisonArgs",
    "PeerComparisonData",
    "PeerSelection",
    "RankEntry",
    "RowStats",
    "SegmentComparison",
    "SegmentMemberInfo",
    "SkippedMetric",
    "SubjectInfo",
]

SicLevel = Literal["exact", "industry_group", "major_group", "different", "unknown"]
Comparability = Literal["reported_segment", "proxy", "company"]


class PeerComparisonArgs(AraModel):
    """Arguments of ``peer_comparison``: ``ticker``, ``num_peers``, ``metrics``.

    The first three are the source's fields (Blueprint section 6, T09); the rest are optional
    extensions. ``peers`` overrides selection. ``mode="segment"`` compares a *segment group* from
    ``config/peer_segments.yaml`` and ignores ``ticker`` and ``peers``.
    """

    ticker: str = Field(
        default="",
        max_length=16,
        description="Subject company ticker. Required in 'company' mode.",
    )
    num_peers: int = Field(default=4, ge=1, le=10, description="How many peers to select.")
    metrics: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Canonical metric names (Revenue, NetIncome, GrossMargin, OperatingMargin, "
        "NetMargin, ...). Omit for the default set. Growth rates and other derived metrics need "
        "the calculation engine and come back as explicit 'not computed' entries until it exists.",
    )
    peers: list[str] | None = Field(
        default=None,
        max_length=10,
        description="Peer tickers chosen by the caller. They override automatic selection; each "
        "is still checked against SEC's registry and annotated with its SIC and market cap.",
    )
    period: Literal["annual", "quarterly"] = "annual"
    fiscal_year: int | None = Field(
        default=None,
        ge=1990,
        le=2100,
        description="Compare each company's fiscal year with this number (FY<year> label) "
        "instead of its latest. Companies with other year ends are still reported as misaligned.",
    )
    mode: Literal["company", "segment"] = "company"
    segment_group: str | None = Field(
        default=None,
        max_length=60,
        description="In 'segment' mode, a group name from config/peer_segments.yaml.",
    )

    @field_validator("ticker")
    @classmethod
    def _upper(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("peers")
    @classmethod
    def _clean_peers(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = list(dict.fromkeys(p.strip().upper() for p in value if p.strip()))
        if not cleaned:
            raise ValueError("peers is empty after removing blanks")
        return cleaned

    @model_validator(mode="after")
    def _mode_arguments(self) -> PeerComparisonArgs:
        if self.mode == "company" and not self.ticker:
            raise ValueError("ticker is required in company mode")
        if self.mode == "segment" and not self.segment_group:
            raise ValueError("segment_group is required in segment mode")
        if self.peers and self.ticker in self.peers:
            raise ValueError("peers must not include the subject ticker")
        return self


# ================================================================================== selection
class SubjectInfo(AraModel):
    """The company the peers are chosen for."""

    ticker: str
    name: str
    cik: str
    sic: SicInfo | None = None
    market_cap: Sourced[float] | None = None
    sector: str | None = None
    industry: str | None = None
    fiscal_year_end: str | None = Field(default=None, description="MMDD, as SEC records it.")


class PeerCandidate(AraModel):
    """A company considered as a peer, with the evidence and the verdict."""

    ticker: str
    name: str | None = None
    cik: str | None = None
    sources: tuple[Literal["fmp_peers", "llm", "user"], ...]
    sic: Sourced[SicInfo] | None = None
    sic_level: SicLevel
    market_cap: Sourced[float] | None = None
    market_cap_ratio: float | None = Field(
        default=None, description="Candidate market cap divided by the subject's."
    )
    sic_score: float = Field(ge=0.0, le=1.0)
    market_cap_score: float | None = Field(default=None, ge=0.0, le=1.0)
    score: float = Field(ge=0.0, le=1.0)
    status: Literal["selected", "rejected"]
    reason: str = Field(max_length=400)


class LlmReport(AraModel):
    """What the model proposed and what survived validation against SEC's registry."""

    asked: bool
    proposed: tuple[str, ...] = ()
    accepted: tuple[str, ...] = ()
    rejected: dict[str, str] = Field(default_factory=dict, description="ticker -> why dropped")


class PeerSelection(AraModel):
    """How the peer set was chosen, so the choice can be argued with."""

    method: Literal["user_supplied", "sic_market_cap", "sic_market_cap_llm"]
    subject: SubjectInfo
    selected: tuple[str, ...]
    candidates: tuple[PeerCandidate, ...]
    rationale: tuple[str, ...]
    llm: LlmReport
    notes: tuple[str, ...] = ()


# ====================================================================================== matrix
class MatrixCell(AraModel):
    """One company's value for one metric, or the reason there is none."""

    ticker: str
    value: Decimal | None = None
    unit: Unit | None = None
    currency: str | None = None
    period_end: date | None = None
    fiscal_label: str | None = None
    provider: str | None = None
    source_field: str | None = None
    tier: int | None = Field(default=None, ge=1, le=5)
    derived: bool = False
    gaap: bool | None = None
    accession: str | None = None
    url: str | None = None
    retrieved_at: datetime | None = None
    reason: str | None = Field(
        default=None, max_length=400, description="Why value is None, or a caveat on it."
    )
    comparability: Comparability = "company"

    @model_validator(mode="after")
    def _none_needs_a_reason(self) -> MatrixCell:
        if self.value is None and not self.reason:
            raise ValueError(f"cell {self.ticker} has no value and no reason")
        if self.value is not None and not (self.provider and self.period_end):
            raise ValueError(f"cell {self.ticker} has a value but no provider and period")
        return self


class RankEntry(AraModel):
    """One company's place in a metric."""

    ticker: str
    rank: int | None = Field(default=None, ge=1)
    tied_with: tuple[str, ...] = ()
    reason: str | None = Field(default=None, description="Why the company is not ranked.")


class RowStats(AraModel):
    """Descriptive statistics over the ranked values (no derived ratios: those are P14's)."""

    n_ranked: int = Field(ge=0)
    minimum: Decimal | None = None
    median: Decimal | None = None
    maximum: Decimal | None = None


class MatrixRow(AraModel):
    """One metric across the companies, with ranks."""

    metric: str
    unit: Unit | None = None
    rank_basis: Literal["descending", "ascending"] = Field(
        description="descending: 1 = highest value. ascending: 1 = lowest."
    )
    cells: tuple[MatrixCell, ...]
    ranks: tuple[RankEntry, ...]
    stats: RowStats
    notes: tuple[str, ...] = ()


class SkippedMetric(AraModel):
    """A requested metric that was not computed, and why."""

    metric: str
    reason: str = Field(max_length=400)
    depends_on: str | None = None


class CompanyPeriod(AraModel):
    """The reporting period one company's column describes."""

    ticker: str
    period_end: date | None = None
    fiscal_label: str | None = None
    fiscal_year_end: str | None = None
    gap_days_vs_subject: int | None = Field(
        default=None, description="Absolute days between this period end and the subject's."
    )
    aligned: bool | None = Field(default=None, description="None when a period end is unknown.")


class Alignment(AraModel):
    """Whether the columns describe comparable periods (PRD section 36)."""

    status: Literal["aligned", "misaligned", "unknown"]
    tolerance_days: int
    companies: tuple[CompanyPeriod, ...]
    note: str = Field(max_length=800)


# ====================================================================================== segment
class SegmentMemberInfo(AraModel):
    """One company's stand-in segment and what a reader must know about it."""

    ticker: str
    company: str | None = None
    segment: str
    comparability: Comparability
    caveats: tuple[str, ...]
    accession: str | None = None
    url: str | None = None
    fiscal_year: int | None = None
    period_end: date | None = None
    scale_note: str | None = None
    status: Literal["ok", "unavailable"] = "ok"
    detail: str | None = Field(default=None, max_length=400)
    revenue_prior: Decimal | None = Field(
        default=None, description="Prior fiscal year, for the engine's growth rate (P14)."
    )
    operating_income_prior: Decimal | None = None
    origin: Origin | None = None


class SegmentComparison(AraModel):
    """Segment-mode detail: the mapping used and the caveats to render beside the numbers."""

    group: str
    title: str
    like_for_like: bool
    members: tuple[SegmentMemberInfo, ...]
    caveats: tuple[str, ...]
    market_share: str = Field(
        default="not computed: market share needs a cited third-party estimate, which SEC "
        "filings do not contain",
        description="Disclosed absence; never estimated.",
    )


class PeerComparisonData(AraModel):
    """Result of one ``peer_comparison`` call."""

    mode: Literal["company", "segment"]
    subject: str | None = None
    retrieved_at: datetime
    period: Literal["annual", "quarterly"]
    selection: PeerSelection | None = None
    rows: tuple[MatrixRow, ...]
    alignment: Alignment
    skipped_metrics: tuple[SkippedMetric, ...] = ()
    segment: SegmentComparison | None = None
    calculation_engine_available: bool
    disclosures: tuple[str, ...] = ()
