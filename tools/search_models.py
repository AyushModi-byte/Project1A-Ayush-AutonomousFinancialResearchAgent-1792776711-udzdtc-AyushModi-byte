"""Argument, result and provider-report models for ``web_search`` (T02).

Every result carries what a citation needs and what a reader needs to *weigh* it: the canonical URL
(the de-duplication key), the publisher's source tier **and the basis for it** (a listed domain or
a conservative default), the publication date when the provider gave a usable one, and
``retrieved_at`` (PRD section 34: a result without it cannot be dated, so it cannot be cited).
Nothing the acceptance criteria call mandatory is optional here.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal, Self

from pydantic import Field, field_validator, model_validator

from ara.models.base import AraModel
from tools.search_tiers import TierBasis

__all__ = [
    "SEARCH_PROVIDERS",
    "DateRange",
    "ProviderAttempt",
    "SearchProvider",
    "SearchResult",
    "WebSearchArgs",
    "WebSearchData",
]

SearchProvider = Literal["tavily", "duckduckgo", "gdelt"]
#: The default chain, in order of preference: the keyed API first, then the two keyless fallbacks.
SEARCH_PROVIDERS: tuple[SearchProvider, ...] = ("tavily", "duckduckgo", "gdelt")


class DateRange(AraModel):
    """An inclusive publication-date window (UTC calendar dates)."""

    start: date | None = Field(default=None, description="Earliest publication date, inclusive.")
    end: date | None = Field(default=None, description="Latest publication date, inclusive.")

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if self.start is None and self.end is None:
            raise ValueError("date_range needs a start, an end, or both")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError(f"date_range start {self.start} is after its end {self.end}")
        return self


class WebSearchArgs(AraModel):
    """Arguments of ``web_search``: ``query``, ``num_results`` and an optional ``date_range``."""

    query: str = Field(min_length=2, max_length=400, description="What to search the web for.")
    num_results: int = Field(default=10, ge=1, le=20, description="Maximum results to return.")
    date_range: DateRange | None = Field(
        default=None,
        description="Keep only results published within these dates. Results with no usable "
        "publication date are dropped when this is set, and counted in the notes.",
    )
    topic: Literal["general", "news"] = Field(
        default="general", description="'news' prefers recent journalism over evergreen pages."
    )
    providers: tuple[SearchProvider, ...] = Field(
        default=SEARCH_PROVIDERS,
        min_length=1,
        description="Providers to try, in order. The next is used only when one fails or is empty.",
    )

    @field_validator("query")
    @classmethod
    def _clean_query(cls, value: str) -> str:
        collapsed = " ".join(value.split())
        if len(collapsed) < 2:
            raise ValueError("query is empty after whitespace is removed")
        return collapsed

    @field_validator("providers")
    @classmethod
    def _unique(cls, value: tuple[SearchProvider, ...]) -> tuple[SearchProvider, ...]:
        if len(set(value)) != len(value):
            raise ValueError("providers lists the same provider twice")
        return value


class SearchResult(AraModel):
    """One de-duplicated search hit."""

    rank: int = Field(ge=1, description="Position after de-duplication and ordering (1 = first).")
    title: str
    url: str = Field(description="The URL as the best-ranked provider returned it.")
    canonical_url: str = Field(description="Tracking-free URL; the de-duplication key.")
    publisher: str = Field(description="Canonical host, e.g. 'reuters.com'.")
    tier: int = Field(ge=1, le=5, description="Source tier of the publisher (PRD section 34).")
    tier_basis: TierBasis = Field(
        description="'mapped' = the domain is listed; 'heuristic' = an investor-relations host; "
        "'unclassified' = not listed, given the conservative default."
    )
    snippet: str = Field(description="Provider's excerpt, tag-stripped and trimmed.")
    published_at: datetime | None = Field(
        default=None, description="UTC publication time; None when the provider gave none."
    )
    retrieved_at: datetime = Field(description="When this result was fetched, UTC.")
    provider: SearchProvider = Field(description="The provider that ranked it best.")
    also_from: tuple[SearchProvider, ...] = Field(
        default=(), description="Other providers that returned the same canonical URL."
    )
    score: float | None = Field(
        default=None, description="Provider's own relevance score, not comparable across providers."
    )


class ProviderAttempt(AraModel):
    """What happened when one provider was tried."""

    provider: SearchProvider
    status: Literal["ok", "empty", "error", "skipped"]
    results_returned: int = Field(default=0, ge=0)
    credits_used: int = Field(default=0, ge=0)
    error_class: str | None = None
    error: str | None = Field(default=None, max_length=500)
    broadened: bool = Field(default=False, description="True for the synonym-expanded retry.")


class WebSearchData(AraModel):
    """Result of one ``web_search`` call."""

    query: str
    effective_query: str = Field(
        description="The query that produced the results; differs from ``query`` after broadening."
    )
    broadened: bool = Field(description="True when an empty first pass was retried, once.")
    retrieved_at: datetime
    results: tuple[SearchResult, ...]
    attempts: tuple[ProviderAttempt, ...]
    dropped: dict[str, int] = Field(
        default_factory=dict,
        description="Results removed and why: 'duplicate', 'no_usable_url', 'out_of_range', "
        "'undated'. Disclosed so a short list is explained, not mysterious.",
    )
    notes: tuple[str, ...] = ()
