"""Models of the edge-case policy handlers (P22; PRD §15, FR-009, FR-010).

A :class:`PolicyNote` is one edge case recognised, with what it changes for the plan
(:class:`PolicyEffects`) and the sentence the report must carry (``disclosure``). The effects are
instructions to the planner and evaluator; the disclosure is for the reader. Neither can contain a
fabricated filing: the handlers only ever *remove* tools and *lower* confidence.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Literal

from pydantic import Field

from ara.models.base import AraModel
from ara.models.planning import Assumption
from tools.profile_models import ListingStatus

__all__ = ["CompanyHistory", "DataGap", "PolicyEffects", "PolicyKind", "PolicyNote"]


class PolicyKind(StrEnum):
    """The edge cases PRD §15 names."""

    PRIVATE_COMPANY = "private_company"
    RECENT_IPO = "recent_ipo"
    INSUFFICIENT_HISTORY = "insufficient_history"
    RAPID_CHANGE = "rapid_change"
    INCOMPLETE_DATA = "incomplete_data"


class PolicyEffects(AraModel):
    """What an edge case changes for the plan and the evaluation."""

    exclude_tools: tuple[str, ...] = ()
    prefer_tools: tuple[str, ...] = ()
    prefer_forms: tuple[str, ...] = ()
    """SEC form types to look for first (a recent IPO files S-1 and 424B4, not a 10-K)."""
    exempt_metrics: tuple[str, ...] = ()
    """Evaluation metrics that do not apply, with the reason in the disclosure (e.g. CO-3)."""
    confidence_cap: float | None = Field(default=None, gt=0.0, le=1.0)
    require_as_of: bool = False
    as_of_date: date | None = None
    recheck_tools: tuple[str, ...] = ()
    """Tools to run again just before the report is finalised (FR-010)."""
    max_trend_years: float | None = Field(default=None, gt=0.0)
    """Longest trend the history supports, so no multi-year trend is claimed beyond it."""


class PolicyNote(AraModel):
    """One edge case recognised."""

    kind: PolicyKind
    subject: str = Field(min_length=1, max_length=200)
    disclosure: str = Field(min_length=1, max_length=900)
    effects: PolicyEffects
    forbidden: tuple[str, ...] = ()
    """Things the report must not do for this subject (stated so a reviewer can check)."""
    assumption: Assumption | None = None


class DataGap(AraModel):
    """Part of a tool's answer that is missing (an incomplete API result)."""

    tool: str = Field(min_length=1, max_length=64)
    subject: str = Field(min_length=1, max_length=200)
    missing: tuple[str, ...] = Field(min_length=1)
    reason: str = Field(min_length=1, max_length=300)


class CompanyHistory(AraModel):
    """How much filed history a company has, as the profile tool established it."""

    name: str = Field(min_length=1, max_length=200)
    status: Literal["established", "recent_ipo"]
    months_since_first_filing: float | None = Field(default=None, ge=0.0)
    first_filing_date: date | None = None
    has_annual_report: bool | None = None

    @classmethod
    def from_listing(cls, name: str, listing: ListingStatus) -> CompanyHistory:
        """Build from the ``company_profile`` tool's :class:`ListingStatus` (T08)."""
        return cls(
            name=name,
            status=listing.status,
            months_since_first_filing=listing.months_since_first_filing,
            first_filing_date=listing.first_sec_filing_date,
            has_annual_report=listing.has_annual_report,
        )

    @property
    def years_of_history(self) -> float | None:
        """Return the years since the first SEC filing, or None when unknown."""
        return (
            None if self.months_since_first_filing is None else self.months_since_first_filing / 12
        )
