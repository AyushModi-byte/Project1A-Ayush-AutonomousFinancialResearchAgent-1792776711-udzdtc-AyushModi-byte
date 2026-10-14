"""The shapes passed between normalisation stages (P27).

An extractor does not build :class:`~ara.models.evidence.Evidence` itself, because an evidence id is
a run-wide citation handle (``[E12]``) and the extractor does not own the run's counter. It builds a
:class:`Draft` - everything an ``Evidence`` has except its id, plus a ``key`` that says what the
record *is* - and the normalizer assigns ids, de-duplicates on the key and links restatements. The
key is also what makes normalisation idempotent: the same call normalised twice yields the same
drafts, which collapse into the same records.

What an extractor could not turn into evidence is not dropped silently: it is a :class:`Rejection`
with a code, counted per call and carried on the :class:`NormalizationReport` into the run summary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from pydantic import Field

from ara.models.base import AraModel
from ara.models.enums import EvidenceKind
from ara.models.primitives import Period, Provenance, Quantity

__all__ = [
    "REJECTION_CODES",
    "Draft",
    "ExtractResult",
    "FigureJob",
    "NormalizationReport",
    "Rejection",
]

#: Every reason an extractor may give for not emitting evidence, with what it means. A code outside
#: this table is a defect, which a test checks by running every extractor over real tool output.
REJECTION_CODES: Final[dict[str, str]] = {
    "malformed": "the payload did not have the shape the extractor reads",
    "unmapped_metric": "no canonical metric is registered for this name",
    "ambiguous_metric": "the name could mean two metrics, and neither was chosen",
    "scale_unresolved": "no scale was stated, implied by a header or settled by a reference",
    "unit_mismatch": "the figure's kind does not fit the metric's unit",
    "no_period": "a numeric figure could not be tied to a reporting period",
    "no_entity": "no company could be identified, so the record could answer for any",
    "limit": "left out because the per-call limit on text evidence was reached",
    "unverified_quote": "a proposed quotation was not found verbatim in the source",
    "unsupported_tool": "no extractor exists for this tool's output",
    "no_text": "the source carried no text to quote",
    "comparative": "a figure given as the prior or comparison value, not the current one",
    "scope_unclear": "the metric is qualified by a name that may be a part of the business",
    "unscoped_repeat": "a different value for the same metric and period appeared again in "
    "the same document, so the text does not say which is company-wide",
}


class Draft(AraModel):
    """An evidence record awaiting its id.

    ``supersedes_key`` names the :attr:`key` of the draft this one restates; the normalizer turns it
    into the earlier record's evidence id.
    """

    key: str = Field(min_length=8, max_length=200)
    kind: EvidenceKind
    entity_id: str | None = None
    metric: str | None = None
    quantity: Quantity | None = None
    text: str | None = None
    period: Period | None = None
    as_of: datetime | None = None
    filing_date: datetime | None = None
    source: Provenance
    extraction_confidence: float = Field(ge=0.0, le=1.0)
    gaap_basis: bool | None = None
    scope: str | None = None
    restated: bool = False
    supersedes_key: str | None = None
    text_derived: bool = False
    """True for a figure read out of prose, which is held to the call-level repeat check."""


class Rejection(AraModel):
    """Something that was not turned into evidence, and why."""

    code: str
    reason: str = Field(max_length=500)
    count: int = Field(default=1, ge=1)


@dataclass(frozen=True, slots=True)
class FigureJob:
    """A piece of text a language model may be asked to find figures in.

    ``base`` carries what the figures would inherit: the entity, the period the call reports on, the
    provenance of the document, and where in the document ``text`` begins (so spans stay absolute).
    """

    text: str
    offset: int
    entity_id: str | None
    period: Period | None
    as_of: datetime | None
    source: Provenance
    tier_note: str | None = None


@dataclass(slots=True)
class ExtractResult:
    """What one extractor produced from one tool call."""

    drafts: list[Draft] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    jobs: list[FigureJob] = field(default_factory=list)
    rule_figures: int = 0
    """Figures read from prose by the rules (the model pass counts its own)."""
    executives: list[tuple[str, str]] = field(default_factory=list)
    """``(ticker, name)`` pairs a profile named, for the entity directory to learn this run."""

    def reject(self, code: str, reason: str, count: int = 1) -> None:
        """Record that ``count`` items were not turned into evidence."""
        self.rejections.append(Rejection(code=code, reason=reason[:500], count=count))


class NormalizationReport(AraModel):
    """What normalising one tool call produced, for the trace and the run summary."""

    call_id: str
    tool: str
    evidence_ids: tuple[str, ...] = ()
    emitted: int = 0
    duplicates: int = 0
    """Drafts that matched a record already held (a repeat call, or a replayed one)."""
    rejections: tuple[Rejection, ...] = ()
    notes: tuple[str, ...] = ()
    handled: bool = True
    """False when no extractor exists for the tool; the call produced no evidence by design."""
    llm_figures: int = 0
    rule_figures: int = 0
