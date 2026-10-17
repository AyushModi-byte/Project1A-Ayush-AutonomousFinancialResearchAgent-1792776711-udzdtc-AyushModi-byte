"""The records of an attribution report (P41), kept apart so the run report can hold them."""

from __future__ import annotations

from ara.models.base import AraModel

__all__ = ["Attribution", "StrategyShare", "ToolShare"]


class ToolShare(AraModel):
    """What one tool contributed to the report."""

    tool: str
    evidence: int
    """Evidence records the tool produced."""
    cited: int
    """Of those, records the final report cites."""
    share_of_cited: float | None
    """Cited records of this tool / all cited records."""
    claims_supported: int
    """Verified claims with at least one evidence record from this tool."""
    share_of_claims: float | None


class StrategyShare(AraModel):
    """What one synthesis strategy produced."""

    strategy: str
    produced: int
    carried: int
    """Of those, items whose text is in the final report."""
    evidence_cited: int
    """Distinct evidence records the carried items cite."""


class Attribution(AraModel):
    """Where the report's accuracy and insight come from."""

    claims: int
    cited_evidence: int
    tools: tuple[ToolShare, ...]
    strategies: tuple[StrategyShare, ...]
    notes: tuple[str, ...] = ()
