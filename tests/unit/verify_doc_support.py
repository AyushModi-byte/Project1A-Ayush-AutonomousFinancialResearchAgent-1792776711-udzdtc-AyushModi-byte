"""Report-document builders for the verification tests (P31)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ara.models.enums import ClaimKind, ReportSection
from ara.models.report import Citation, ReportDoc, ReportSectionNode
from ara.models.report_blocks import Block, ParagraphBlock, Statement
from tests.unit.resolution_support import NOW

__all__ = ["bib", "document", "paragraph", "section", "statement"]


def statement(text: str, kind: ClaimKind = ClaimKind.FACT, **kw: Any) -> Statement:
    """A report statement (a sentence the renderer would print with its tag)."""
    return Statement(text=text, kind=kind, **kw)


def paragraph(*statements: Statement) -> ParagraphBlock:
    """A paragraph block of ``statements``."""
    return ParagraphBlock(statements=tuple(statements))


def section(
    kind: ReportSection, *blocks: Block, claim_ids: Sequence[str] = ()
) -> ReportSectionNode:
    """A report section holding ``blocks``."""
    return ReportSectionNode(
        section=kind, heading=kind.value, blocks=tuple(blocks), claim_ids=tuple(claim_ids)
    )


def document(*sections: ReportSectionNode, citations: Sequence[Citation] = ()) -> ReportDoc:
    """A report document over ``sections``."""
    return ReportDoc(
        report_id="R1",
        title="Test report",
        sections=tuple(sections),
        citations=tuple(citations),
        disclaimer="Research output, not investment advice.",
        generated_at=NOW,
    )


def bib(marker: str, evidence_id: str, url: str | None) -> Citation:
    """A bibliography entry."""
    return Citation(
        marker=marker,
        evidence_id=evidence_id,
        source_type="10-K",
        url=url,
        retrieved_at=NOW,
        tier=1,
    )
