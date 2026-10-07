"""Blocks and statements: the leaves of the report tree (PRD §44-45; Blueprint §5).

A section is a sequence of blocks (paragraph, table, chart, callout); a paragraph or callout is a
sequence of :class:`Statement` objects. The statement is the unit the tag, the citation and the
confidence attach to, so the renderer can print ``text [E12] (FACT)`` and the verifier can check
that exact sentence.

Grounding is deliberately **not** enforced when a statement is constructed: drafts and corrected
drafts legitimately pass through the verifier with gaps. It is enforced when the document is
rendered (``tools.report_render``), which is the last gate before anything reaches a reader.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from ara.models.base import AraModel
from ara.models.enums import ClaimKind

__all__ = [
    "Block",
    "CalloutBlock",
    "ChartBlock",
    "ChartSeries",
    "ChartSpec",
    "ParagraphBlock",
    "Statement",
    "TableBlock",
]

#: 1 is essential; the length control may drop a block of priority 4 or 5, never a lower number.
Priority = Annotated[int, Field(ge=1, le=5)]


class Statement(AraModel):
    """One tagged sentence (CLAUDE.md §0.8).

    Args:
        text: The sentence as it should read, without markers: the renderer adds them.
        kind: FACT, CALCULATION, INTERPRETATION or UNCERTAINTY.
        evidence_ids: Evidence the sentence rests on (``E12``).
        calc_ids: Calculation records it rests on (``C3``).
        confidence: Propagated confidence in 0-1.
        assumptions: Stated assumptions; required for an interpretation in the outlook section.
        claim_id: The :class:`~ara.models.report.Claim` this sentence renders, when there is one.
    """

    text: str = Field(min_length=1, max_length=2000)
    kind: ClaimKind
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    assumptions: tuple[str, ...] = ()
    claim_id: str | None = Field(default=None, max_length=40)


class ParagraphBlock(AraModel):
    """A run of statements rendered as one paragraph."""

    type: Literal["paragraph"] = "paragraph"
    statements: tuple[Statement, ...] = Field(min_length=1)
    priority: Priority = 3


class CalloutBlock(AraModel):
    """A highlighted statement group: a key finding, a caution or a note."""

    type: Literal["callout"] = "callout"
    level: Literal["key_finding", "warning", "note"] = "note"
    statements: tuple[Statement, ...] = Field(min_length=1)
    priority: Priority = 3


class TableBlock(AraModel):
    """A table of figures. The table as a whole is cited: every cell is a factual claim."""

    type: Literal["table"] = "table"
    title: str = Field(min_length=1, max_length=200)
    columns: tuple[str, ...] = Field(min_length=1)
    rows: tuple[tuple[str, ...], ...] = Field(min_length=1)
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()
    note: str | None = Field(default=None, max_length=500)
    priority: Priority = 3

    @model_validator(mode="after")
    def _rectangular(self) -> Self:
        """Every row must have a cell per column, or the markdown table is malformed."""
        for index, row in enumerate(self.rows):
            if len(row) != len(self.columns):
                raise ValueError(
                    f"table {self.title!r}: row {index} has {len(row)} cells for "
                    f"{len(self.columns)} columns"
                )
        return self


class ChartSeries(AraModel):
    """One plotted series."""

    name: str = Field(min_length=1, max_length=80)
    values: tuple[Decimal, ...] = Field(min_length=1)


class ChartSpec(AraModel):
    """What to plot. The renderer draws it; it does not choose the data."""

    kind: Literal["bar", "line"]
    title: str = Field(min_length=1, max_length=200)
    x_labels: tuple[str, ...] = Field(min_length=1)
    series: tuple[ChartSeries, ...] = Field(min_length=1, max_length=6)
    y_label: str = Field(default="", max_length=80)

    @model_validator(mode="after")
    def _aligned(self) -> Self:
        """Each series needs one value per x label."""
        for series in self.series:
            if len(series.values) != len(self.x_labels):
                raise ValueError(
                    f"chart {self.title!r}: series {series.name!r} has {len(series.values)} "
                    f"values for {len(self.x_labels)} labels"
                )
        return self


class ChartBlock(AraModel):
    """A chart. Cited like a table: the plotted numbers are factual claims."""

    type: Literal["chart"] = "chart"
    chart: ChartSpec
    evidence_ids: tuple[str, ...] = ()
    calc_ids: tuple[str, ...] = ()
    priority: Priority = 4


Block = Annotated[
    ParagraphBlock | TableBlock | ChartBlock | CalloutBlock, Field(discriminator="type")
]
