"""Argument and result models for ``fact_checker`` (T11; docs/tools/fact_checker.md).

The result carries the six fields the source specifies - ``verdict``, ``evidence[]``,
``confidence``, ``discrepancy_pct``, ``independent_source_count``, ``notes`` - plus what a reader
needs to act on them: what the claim was understood to assert (``assertion``), whether a human
should look (``flag_for_review``) and which requested sources could not be used
(``unresolved_sources``). Every evidence item names its origin, because "how many independent
origins agree" is the whole point of the tool.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ara.models.base import AraModel

__all__ = [
    "Assertion",
    "EvidenceItem",
    "FactCheckArgs",
    "FactCheckData",
    "Relation",
    "VerdictName",
]

#: ``verified`` needs the configured number of independent origins in agreement and none against.
VerdictName = Literal[
    "verified",
    "contradicted",
    "sources_disagree",
    "unverifiable_single_source",
    "unverifiable_no_evidence",
    "unparseable_claim",
]
Relation = Literal[
    "supports",
    "contradicts",
    "scale_mismatch",
    "period_mismatch",
    "sign_mismatch",
    "not_comparable",
    "neutral",
]


class FactCheckArgs(BaseModel):
    """Arguments of ``fact_checker`` (source A2.2: ``claim``, optional ``sources``).

    Args:
        claim: One checkable statement, with its company, period and figure for a numeric claim.
        sources: Restrict the check to these sources: an origin id (``sec_edgar``), a T04 provider
            (``fmp``, ``yahoo``) or a host (``reuters.com``). Naming one source can only ever
            produce a single-source verdict.
        ticker: The company the claim is about, when the caller knows it. Overrides a ticker the
            model infers, so a claim cannot be checked against the wrong company.
    """

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    claim: str = Field(min_length=5, max_length=1000)
    sources: list[str] | None = Field(default=None, max_length=10)
    ticker: str | None = Field(
        default=None, max_length=16, pattern=r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,15}$"
    )


class Assertion(AraModel):
    """What the claim was understood to assert, after the deterministic validators."""

    kind: Literal["numeric", "qualitative"]
    ticker: str | None = None
    metric: str | None = None
    period_label: str | None = None
    claimed_value: Decimal | None = Field(
        default=None, description="In base units (dollars, shares) or as a ratio for percentages."
    )
    unit: str | None = None
    currency: str | None = None
    rounding_halfwidth_pct: Decimal | None = Field(
        default=None, description="Precision the claim states, as percent of its own value."
    )


class EvidenceItem(AraModel):
    """One origin's answer to the claim."""

    origin_id: str
    origin_label: str
    origin_kind: str
    tier: int = Field(ge=1, le=5)
    source: str = Field(description="The provider, tool or publisher that served it.")
    relation: Relation
    detail: str = Field(max_length=400)
    value: Decimal | None = Field(default=None, description="Evidence value, base units / ratio.")
    unit: str | None = None
    currency: str | None = None
    period_label: str | None = None
    period_end: date | None = None
    diff_pct: Decimal | None = Field(
        default=None, description="|claim - evidence| / |evidence| x 100, when comparable."
    )
    evidence_id: str | None = None
    url: str | None = None
    accession: str | None = None
    quote: str | None = Field(default=None, max_length=600)
    retrieved_at: datetime | None = None


class FactCheckData(AraModel):
    """Result payload of ``fact_checker``."""

    claim: str
    assertion: Assertion | None = None
    verdict: VerdictName
    evidence: tuple[EvidenceItem, ...] = ()
    confidence: float = Field(ge=0.0, le=1.0)
    discrepancy_pct: Decimal | None = Field(
        default=None,
        description="Claim against the highest-tier comparable origin (largest gap when sources "
        "disagree); None when nothing was comparable.",
    )
    independent_source_count: int = Field(
        ge=0, description="Distinct origins that SUPPORT the claim."
    )
    notes: tuple[str, ...] = ()
    flag_for_review: bool = Field(
        default=False, description="Origins disagree by more than the 5 % flag threshold."
    )
    unresolved_sources: tuple[str, ...] = ()
