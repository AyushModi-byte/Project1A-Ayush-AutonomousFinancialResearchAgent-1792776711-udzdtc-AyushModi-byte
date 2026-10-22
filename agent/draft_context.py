"""What the section writers share: the run's records, the ledger and the section budget (P37)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from agent.draft_book import ClaimBook
from agent.draft_config import DrafterConfig
from ara.models.enums import DocType
from ara.models.evidence import Evidence
from ara.models.primitives import EntityRef
from ara.models.report import Citation
from ara.models.synthesis import CalcRecord
from synthesis.bundle import SynthesisBundle

__all__ = ["DraftContext", "is_profile"]


def is_profile(item: Evidence) -> bool:
    """Return True for a company-profile record, whether the tool or memory supplied it.

    A record answered from memory keeps its document type but names the memory tool as its source,
    so the tool name alone would hide a profile the run did hold.
    """
    return item.source.tool == "company_profile" or item.source.doc_type is DocType.COMPANY_PROFILE


@dataclass(frozen=True, slots=True)
class DraftContext:
    """The inputs of one drafting pass.

    ``live`` is the evidence a section may cite: citable (it has a URL or an accession number) and
    not set aside by a resolution (rejected, or superseded by a restatement). ``budget`` is how many
    items one section may hold at the report's depth (:meth:`DrafterConfig.budget`).
    """

    cfg: DrafterConfig
    book: ClaimBook
    evidence: tuple[Evidence, ...]
    live: tuple[Evidence, ...]
    citations: dict[str, Citation]
    calcs: dict[str, CalcRecord]
    entities: tuple[EntityRef, ...]
    bundle: SynthesisBundle | None
    chosen: frozenset[str]
    budget: int
    labels: dict[str, str] = field(default_factory=dict)
    now: datetime | None = None
    """When the report is drafted: the point ages are measured to."""

    @property
    def by_id(self) -> dict[str, Evidence]:
        """Every evidence record held, by id (not only the live ones)."""
        return {e.evidence_id: e for e in self.evidence}

    def citable(self, ids: tuple[str, ...]) -> tuple[str, ...]:
        """Return the ids among ``ids`` the report may cite, in order."""
        return tuple(i for i in ids if i in self.citations)

    def name_of(self, entity_id: str | None) -> str:
        """Return the company name for a ticker, or the ticker itself when unknown."""
        for entity in self.entities:
            if entity.ticker == entity_id:
                return entity.name.title() if entity.name.isupper() else entity.name
        return entity_id or "the company"
