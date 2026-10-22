"""The drafter: build the report document and its registered claims from the run's records (P37).

Blueprint §10 begins with "structured claims are emitted *by the drafter* with evidence IDs". This
drafter is deterministic: it writes no sentence that is not a quotation or a restatement of a
recorded evidence record, a calculation-engine record or a synthesis record, and each sentence is
registered as a :class:`~ara.models.report.Claim` with the ids it rests on
(:mod:`agent.draft_book`). A language model could paraphrase these; none is needed to be correct,
and a deterministic drafter cannot invent a figure (CLAUDE.md §0.2).

**What it will not write.** A section the degradation protocol disclosed as a gap gets no block -
the renderer shows it as ``Not completed`` with the note (``DegradationReport.drafter_rule``) -
and a section the run holds nothing for is likewise empty. Nothing is ever filled from general
knowledge.

**Depth.** How many items a section holds scales with the template's page maximum
(``config/drafter.yaml``); the renderer's length control then drops the lowest-priority blocks.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

from agent.degradation import DegradationReport
from agent.draft_book import ClaimBook
from agent.draft_config import DrafterConfig, load_drafter_config
from agent.draft_context import DraftContext
from agent.draft_earnings import call_and_guidance, quarter_blocks
from agent.draft_facts import (
    company_overview,
    competitive_position,
    financial_table,
    key_developments,
    risk_assessment,
)
from agent.draft_format import citation_for, display_name
from agent.draft_investigation import (
    investigation_conflicts,
    investigation_growth,
    investigation_ledger,
    investigation_summary,
)
from agent.draft_risk import risk_blocks
from agent.draft_segments import (
    segment_financials,
    segment_position,
    segment_quantitative,
)
from agent.draft_summary import executive_summary
from agent.draft_synth import (
    cross_source_findings,
    insight_blocks,
    outlook_scenarios,
    quantitative_analysis,
    thread_blocks,
)
from agent.draft_themes import (
    themes_cross_source,
    themes_financial_gap,
    themes_freshness,
    themes_opportunities,
    themes_risks,
    themes_summary,
)
from ara.models.enums import CoverageState, ReportSection
from ara.models.evidence import Evidence
from ara.models.primitives import EntityRef
from ara.models.report import Citation, Claim, ReportDoc, ReportSectionNode
from ara.models.report_blocks import Block, ChartBlock, ParagraphBlock, Statement, TableBlock
from ara.models.synthesis import CalcRecord
from synthesis.bundle import SynthesisBundle
from tools.report_config import (
    AUTO_SECTIONS,
    RUN_RECORD_SECTIONS,
    ReportPolicy,
    ReportTemplate,
)

__all__ = ["Draft", "DraftInputs", "Drafter"]

Builder = Callable[[DraftContext], list[Block]]


@dataclass(frozen=True, slots=True)
class DraftInputs:
    """Everything one drafting pass reads."""

    report_id: str
    now: datetime
    template: ReportTemplate
    policy: ReportPolicy
    entities: tuple[EntityRef, ...]
    evidence: tuple[Evidence, ...]
    calculations: tuple[CalcRecord, ...]
    bundle: SynthesisBundle | None
    confidence: Mapping[str, float]
    degradation: DegradationReport | None = None


@dataclass(frozen=True, slots=True)
class Draft:
    """The product of a pass: the document, its claims and what was left unwritten."""

    doc: ReportDoc | None
    claims: tuple[Claim, ...]
    sections_written: tuple[str, ...] = ()
    sections_left_to_the_gap_rule: tuple[str, ...] = ()
    sections_with_nothing_to_say: tuple[str, ...] = ()
    cited_evidence: tuple[str, ...] = ()
    notes: tuple[str, ...] = field(default=())


def _statements(blocks: Sequence[Block]) -> list[Statement]:
    return [s for b in blocks if isinstance(b, ParagraphBlock) for s in b.statements]


def _cited(blocks: Sequence[Block]) -> list[str]:
    ids: list[str] = []
    for block in blocks:
        if isinstance(block, TableBlock | ChartBlock):
            ids.extend(block.evidence_ids)
        ids.extend(i for s in _statements([block]) for i in s.evidence_ids)
    return ids


class Drafter:
    """Build a draft report from a run's records."""

    def __init__(self, config: DrafterConfig | None = None) -> None:
        self._config = config or load_drafter_config()

    @property
    def config(self) -> DrafterConfig:
        """Return the drafter's configuration."""
        return self._config

    # ------------------------------------------------------------------ context
    def _context(self, inputs: DraftInputs, sections: int) -> DraftContext:
        bundle = inputs.bundle
        resolutions = bundle.resolutions if bundle is not None else ()
        avoid = {i for r in resolutions for i in (*r.rejected_evidence, *r.superseded_evidence)}
        chosen = frozenset(i for r in resolutions for i in r.chosen_evidence)
        citations: dict[str, Citation] = {}
        for item in inputs.evidence:
            entry = citation_for(item)
            if entry is not None:
                citations[item.evidence_id] = entry
        evidence_ids = frozenset(e.evidence_id for e in inputs.evidence)
        calcs = {c.calc_id: c for c in inputs.calculations}
        book = ClaimBook(inputs.confidence, evidence_ids & frozenset(citations), frozenset(calcs))
        live = tuple(
            e for e in inputs.evidence if e.evidence_id in citations and e.evidence_id not in avoid
        )
        return DraftContext(
            cfg=self._config,
            book=book,
            evidence=inputs.evidence,
            live=live,
            citations=citations,
            calcs=calcs,
            entities=inputs.entities,
            bundle=bundle,
            chosen=chosen,
            budget=self._config.budget(inputs.template.max_pages, sections),
            labels=self._config.financial.labels,
            now=inputs.now,
        )

    # ------------------------------------------------------------------ sections
    @staticmethod
    def _builders(template: ReportTemplate) -> dict[ReportSection, Builder]:
        names = set(template.section_names)

        earnings = template.id == "earnings_analysis"
        assessment = template.id == "risk_assessment"
        comparing = template.id == "comparison"
        investigating = template.id == "investigation"
        thematic = template.id == "sector_thematic"

        def financial(ctx: DraftContext) -> list[Block]:
            return [
                *(quarter_blocks(ctx) if earnings else []),
                *(segment_financials(ctx) if comparing else []),
                *(investigation_growth(ctx) if investigating else []),
                *(themes_financial_gap(ctx) if thematic else []),
                *financial_table(ctx),
                *([] if thematic else thread_blocks(ctx, single_source=True)),
                *insight_blocks(ctx, ReportSection.FINANCIAL_ANALYSIS),
            ]

        def developments(ctx: DraftContext) -> list[Block]:
            return [
                *(call_and_guidance(ctx) if earnings else []),
                *(investigation_ledger(ctx) if investigating else []),
                *key_developments(ctx),
            ]

        def risk(ctx: DraftContext) -> list[Block]:
            shared = themes_risks(ctx) if thematic else []
            body = [] if shared else risk_blocks(ctx) if assessment else risk_assessment(ctx)
            return [*shared, *body, *insight_blocks(ctx, ReportSection.RISK_ASSESSMENT)]

        def competitive(ctx: DraftContext) -> list[Block]:
            return [
                *(segment_position(ctx) if comparing else []),
                *(themes_opportunities(ctx) if thematic else []),
                *competitive_position(ctx),
                *insight_blocks(ctx, ReportSection.COMPETITIVE_POSITION),
            ]

        def quantitative(ctx: DraftContext) -> list[Block]:
            figures = [] if ReportSection.FINANCIAL_ANALYSIS in names else financial_table(ctx)
            return [
                *(segment_quantitative(ctx) if comparing else []),
                *(themes_freshness(ctx) if thematic else []),
                *figures,
                *quantitative_analysis(ctx),
            ]

        def cross_source(ctx: DraftContext) -> list[Block]:
            return [
                *(investigation_conflicts(ctx) if investigating else []),
                *(themes_cross_source(ctx) if thematic else []),
                *cross_source_findings(ctx),
            ]

        return {
            ReportSection.COMPANY_OVERVIEW: company_overview,
            ReportSection.FINANCIAL_ANALYSIS: financial,
            ReportSection.KEY_DEVELOPMENTS: developments,
            ReportSection.RISK_ASSESSMENT: risk,
            ReportSection.COMPETITIVE_POSITION: competitive,
            ReportSection.CROSS_SOURCE_FINDINGS: cross_source,
            ReportSection.QUANTITATIVE_ANALYSIS: quantitative,
            ReportSection.OUTLOOK_SCENARIOS: outlook_scenarios,
        }

    def draft(self, inputs: DraftInputs) -> Draft:
        """Write the report's content sections.

        Returns a draft whose ``doc`` is ``None`` when no section has anything to say (every
        source failed, or nothing was gathered): the report is then the disclosed-gap report.
        """
        template = inputs.template
        content = [
            s
            for s in template.section_names
            if s not in AUTO_SECTIONS and s not in RUN_RECORD_SECTIONS
        ]
        ctx = self._context(inputs, len(content))
        gaps = frozenset(inputs.degradation.gap_sections) if inputs.degradation else frozenset()
        partial = (
            frozenset(inputs.degradation.partial_sections) if inputs.degradation else frozenset()
        )
        builders = self._builders(template)
        built: dict[ReportSection, list[Block]] = {}
        refused: list[str] = []
        empty: list[str] = []
        for section in content:
            if section.value in gaps:
                refused.append(section.value)
                continue
            if section is ReportSection.EXECUTIVE_SUMMARY:
                continue
            builder = builders.get(section)
            blocks = builder(ctx) if builder is not None else []
            if blocks:
                built[section] = blocks
            else:
                empty.append(section.value)
        if (
            ReportSection.EXECUTIVE_SUMMARY in content
            and ReportSection.EXECUTIVE_SUMMARY.value not in gaps
        ):
            themed = themes_summary(ctx) if inputs.template.id == "sector_thematic" else []
            summary = [
                *(investigation_summary(ctx) if inputs.template.id == "investigation" else []),
                *themed,
                *([] if themed else executive_summary(ctx)),
            ]
            if summary:
                built[ReportSection.EXECUTIVE_SUMMARY] = summary
            else:
                empty.append(ReportSection.EXECUTIVE_SUMMARY.value)
        nodes = tuple(
            self._node(inputs.policy, section, built[section], section.value in partial)
            for section in content
            if built.get(section)
        )
        claims = ctx.book.claims
        written = tuple(n.section.value for n in nodes)
        if not nodes:
            return Draft(None, (), (), tuple(refused), tuple(empty), (), tuple(ctx.book.notes))
        cited = tuple(dict.fromkeys(i for blocks in built.values() for i in _cited(blocks)))
        doc = ReportDoc(
            report_id=inputs.report_id,
            title=self._title(inputs),
            sections=nodes,
            citations=tuple(ctx.citations[i] for i in cited if i in ctx.citations),
            disclaimer=inputs.policy.disclaimer.strip(),
            generated_at=inputs.now,
        )
        return Draft(
            doc, claims, written, tuple(refused), tuple(empty), cited, tuple(ctx.book.notes)
        )

    @staticmethod
    def _node(
        policy: ReportPolicy, section: ReportSection, blocks: list[Block], partial: bool
    ) -> ReportSectionNode:
        claim_ids = tuple(dict.fromkeys(s.claim_id for s in _statements(blocks) if s.claim_id))
        return ReportSectionNode(
            section=section,
            heading=policy.headings[section],
            claim_ids=claim_ids,
            blocks=tuple(blocks),
            tables=tuple(b.title for b in blocks if isinstance(b, TableBlock)),
            coverage=CoverageState.PARTIAL if partial else CoverageState.COMPLETE,
        )

    @staticmethod
    def _title(inputs: DraftInputs) -> str:
        # A divisional name ("AWS") has no ticker; the report is titled for the companies.
        named = [e for e in inputs.entities if e.ticker] or list(inputs.entities)
        names = ", ".join(display_name(e) for e in named[:3])
        return f"{names}: {inputs.template.title}" if names else inputs.template.title
