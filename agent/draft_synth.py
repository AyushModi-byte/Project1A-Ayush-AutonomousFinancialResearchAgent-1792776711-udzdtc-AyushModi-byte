"""Sections written from the synthesis stage: threads, insights, cross-source findings (P37).

The synthesizer (P28-P30) already wrote each thread and insight with the ids it rests on; the
drafter does not rephrase them. It splits a thread into its cited units (one registered claim each),
carries an insight over as an INTERPRETATION with its premises' ids, and turns each resolution's
own disclosure sentence into a FACT about the disagreement. Calculations and conflicts that the
synthesizer recorded are quoted, never recomputed here.
"""

from __future__ import annotations

from agent.draft_context import DraftContext
from agent.draft_facts import annual_figures, growth_calcs
from agent.draft_format import humanize, quantity_text, sentence_case, strip_markers
from ara.models.enums import ClaimKind, InsightKind, ReportSection, TriangulationOutcome
from ara.models.report_blocks import Block, ParagraphBlock, Statement, TableBlock
from ara.models.synthesis import Insight, Thread
from synthesis.insight_support import cited_ids, units
from synthesis.sentiment_fact import Alignment

__all__ = [
    "cross_source_findings",
    "insight_blocks",
    "outlook_scenarios",
    "quantitative_analysis",
    "thread_blocks",
]

_INSIGHT_HOME = {
    InsightKind.TREND_INFLECTION: ReportSection.FINANCIAL_ANALYSIS,
    InsightKind.PEER_OUTLIER: ReportSection.COMPETITIVE_POSITION,
    InsightKind.RISK_EMERGENCE: ReportSection.RISK_ASSESSMENT,
}
_OUTCOME_TEXT = {
    TriangulationOutcome.HIGH: "agreed within tolerance",
    TriangulationOutcome.RANGE: "reported as a range",
    TriangulationOutcome.SINGLE_SOURCE: "single source",
}


def _entity_of(ctx: DraftContext, ids: tuple[str, ...]) -> str | None:
    by_id = ctx.by_id
    return next((by_id[i].entity_id for i in ids if i in by_id and by_id[i].entity_id), None)


def _split(ctx: DraftContext, ids: tuple[str, ...]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return (citable evidence ids, calculation ids) among ``ids``, in order."""
    evidence = ctx.citable(tuple(i for i in ids if i in ctx.by_id))
    calcs = tuple(i for i in ids if i in ctx.calcs)
    return evidence, calcs


# ---------------------------------------------------------------- threads
def _thread_statements(
    ctx: DraftContext, section: ReportSection, thread: Thread
) -> list[Statement]:
    phrases = ctx.cfg.threads.uncertainty_phrases
    out: list[Statement] = []
    flagged = False
    for unit in units(thread.thesis):
        evidence, calcs = _split(ctx, cited_ids(unit))
        text = strip_markers(unit)
        if not text or not (evidence or calcs):
            continue
        doubt = not calcs and any(p in text.lower() for p in phrases)
        flagged = flagged or doubt
        kind = (
            ClaimKind.CALCULATION if calcs else ClaimKind.UNCERTAINTY if doubt else ClaimKind.FACT
        )
        out.append(
            ctx.book.state(
                section,
                kind,
                text,
                evidence_ids=evidence,
                calc_ids=calcs,
                entity_id=_entity_of(ctx, evidence),
            )
        )
    if out and thread.single_source and not flagged:
        types = ", ".join(sorted(set(thread.source_types)))
        out.append(
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                f"This thread rests on a single type of source ({types}) and was not "
                "corroborated by an independent source type.",
                confidence=1.0,
            )
        )
    return out


def thread_blocks(ctx: DraftContext, *, single_source: bool) -> list[Block]:
    """Return the narrative threads that are (or are not) resting on one source type.

    A single-source thread goes to Financial Analysis, with the synthesizer's own statement that it
    was not corroborated across source types (Blueprint §8) tagged UNCERTAINTY; a multi-source
    thread goes to Cross-Source Findings.
    """
    if ctx.bundle is None:
        return []
    section = (
        ReportSection.FINANCIAL_ANALYSIS if single_source else ReportSection.CROSS_SOURCE_FINDINGS
    )
    threads = [t for t in ctx.bundle.threads if t.single_source is single_source][: ctx.budget]
    blocks: list[Block] = []
    for thread in threads:
        statements = _thread_statements(ctx, section, thread)
        if not statements:
            continue
        # Priority 4: a thread restates its table's growth rows in prose, so the length control
        # may drop it (and says so) before anything the table does not already show.
        blocks.append(ParagraphBlock(statements=tuple(statements), priority=4))
        for counter in ctx.citable(thread.counter_evidence_ids)[:3]:
            blocks.append(
                ParagraphBlock(
                    statements=(
                        ctx.book.state(
                            section,
                            ClaimKind.UNCERTAINTY,
                            f"Evidence recorded against the {thread.theme.lower()} reading is "
                            "cited here and was not set aside.",
                            evidence_ids=(counter,),
                            confidence=1.0,
                        ),
                    ),
                    priority=3,
                )
            )
    return blocks


# ---------------------------------------------------------------- insights
def _insight_statement(
    ctx: DraftContext, section: ReportSection, item: Insight
) -> Statement | None:
    premises = [i for p in item.premises for i in (*p.evidence_ids, *p.calc_ids)]
    evidence, calcs = _split(ctx, (*item.evidence_ids, *item.calc_ids, *premises))
    if not (evidence or calcs):
        return None
    return ctx.book.state(
        section,
        item.label,
        strip_markers(item.statement),
        evidence_ids=evidence,
        calc_ids=calcs,
        entity_id=item.entity_ids[0] if item.entity_ids else _entity_of(ctx, evidence),
    )


def insight_blocks(ctx: DraftContext, section: ReportSection) -> list[Block]:
    """Return the synthesis insights whose home is ``section`` (cross-source ones by default)."""
    if ctx.bundle is None:
        return []
    blocks: list[Block] = []
    for item in ctx.bundle.insights:
        if _INSIGHT_HOME.get(item.kind, ReportSection.CROSS_SOURCE_FINDINGS) is not section:
            continue
        statement = _insight_statement(ctx, section, item)
        if statement is None:
            continue
        blocks.append(ParagraphBlock(statements=(statement,), priority=3))
        against = ctx.citable(item.counter_evidence_ids)[:3]
        if against:
            blocks.append(
                ParagraphBlock(
                    statements=(
                        ctx.book.state(
                            section,
                            ClaimKind.UNCERTAINTY,
                            "Evidence recorded against the preceding interpretation is cited here "
                            "and was not set aside.",
                            evidence_ids=against,
                            confidence=1.0,
                        ),
                    ),
                    priority=3,
                )
            )
    return blocks[: ctx.budget * 2]


# ---------------------------------------------------------------- cross-source findings
def _triangulation_table(ctx: DraftContext) -> TableBlock | None:
    if ctx.bundle is None:
        return None
    wanted = set(ctx.cfg.financial.headline_metrics)
    rows: list[tuple[str, ...]] = []
    cited: list[str] = []
    for t in sorted(ctx.bundle.triangulations, key=lambda t: (t.entity_id, t.metric)):
        ids = ctx.citable(t.evidence_ids)
        if t.metric not in wanted or not ids:
            continue
        rows.append(
            (
                ctx.name_of(t.entity_id),
                sentence_case(humanize(t.metric, ctx.labels)),
                t.period.fiscal_label,
                str(t.independent_origins),
                _OUTCOME_TEXT[t.outcome],
            )
        )
        cited.extend(ids)
    if not rows:
        return None
    return TableBlock(
        title="Independent corroboration of headline figures",
        columns=("Company", "Metric", "Period", "Independent origins", "Outcome"),
        rows=tuple(rows[: ctx.budget * 3]),
        evidence_ids=tuple(dict.fromkeys(cited)),
        note="Two sources that copy one upstream dataset count as one origin.",
        priority=3,
    )


def _alignment_text(ctx: DraftContext, alignment: Alignment) -> str:
    """Say what an alignment compared and what it found, not only which periods it covered."""
    if alignment.growth is None:
        return strip_markers(alignment.note)
    source = "news sentiment" if alignment.group == "news_sentiment" else "management tone"
    items = f" (over {alignment.n_items} items)" if alignment.n_items else ""
    verb = "rose" if alignment.growth > 0 else "fell"
    pct = abs(float(alignment.growth)) * 100
    outcome = {
        "aligned": "the two point the same way; an interpretation of two signals, not a forecast",
        "divergent": "the two point in opposite directions; neither is shown to be right",
    }.get(
        alignment.verdict,
        "one side is neutral or has too few items, so the two cannot be compared in direction",
    )
    return (
        f"{ctx.name_of(alignment.entity_id)}: {source} is {alignment.sentiment_direction}{items}, "
        f"while {humanize(alignment.fact_metric or 'the trend metric', ctx.labels)} {verb} "
        f"{pct:.1f}% ({alignment.note}): {outcome}."
    )


def cross_source_findings(ctx: DraftContext) -> list[Block]:
    """Disclose conflicts and how they were settled, comparability limits and corroboration."""
    section = ReportSection.CROSS_SOURCE_FINDINGS
    blocks: list[Block] = []
    bundle = ctx.bundle
    if bundle is not None:
        for resolution in bundle.resolutions[: ctx.budget]:
            ids = (
                *resolution.chosen_evidence,
                *resolution.rejected_evidence,
                *resolution.superseded_evidence,
            )
            evidence, _ = _split(ctx, ids)
            if evidence:
                blocks.append(
                    ParagraphBlock(
                        statements=(
                            ctx.book.state(
                                section,
                                ClaimKind.FACT,
                                strip_markers(resolution.disclosure_text),
                                evidence_ids=evidence,
                                confidence=resolution.confidence,
                            ),
                        ),
                        priority=2,
                    )
                )
        for finding in bundle.comparability[: ctx.budget]:
            evidence, _ = _split(ctx, finding.members)
            if evidence:
                blocks.append(
                    ParagraphBlock(
                        statements=(
                            ctx.book.state(
                                section,
                                ClaimKind.UNCERTAINTY,
                                f"Not treated as a conflict ({finding.kind}): "
                                f"{strip_markers(finding.reason)}",
                                evidence_ids=evidence,
                                confidence=1.0,
                            ),
                        ),
                        priority=3,
                    )
                )
        for alignment in bundle.alignments[: ctx.budget]:
            evidence, calcs = _split(ctx, (*alignment.evidence_ids, *alignment.calc_ids))
            if evidence or calcs:
                kind = (
                    ClaimKind.UNCERTAINTY
                    if alignment.verdict == "inconclusive"
                    else ClaimKind.INTERPRETATION
                )
                blocks.append(
                    ParagraphBlock(
                        statements=(
                            ctx.book.state(
                                section,
                                kind,
                                _alignment_text(ctx, alignment),
                                evidence_ids=evidence,
                                calc_ids=calcs,
                                entity_id=alignment.entity_id,
                                confidence=1.0 if kind is ClaimKind.UNCERTAINTY else None,
                            ),
                        ),
                        priority=3,
                    )
                )
    blocks.extend(thread_blocks(ctx, single_source=False))
    blocks.extend(insight_blocks(ctx, section))
    table = _triangulation_table(ctx)
    if table is not None:
        blocks.append(table)
    return blocks


# ---------------------------------------------------------------- quantitative analysis
def quantitative_analysis(ctx: DraftContext) -> list[Block]:
    """List the calculation-engine records the report rests on, with their results."""
    calcs = sorted(ctx.calcs.values(), key=lambda c: (c.entity_id or "", c.calc_id))
    rows: list[tuple[str, ...]] = []
    used: list[str] = []
    for calc in calcs[: ctx.budget * 3]:
        evidence = ctx.citable(calc.input_evidence_ids)
        if not evidence:
            continue
        metrics = dict.fromkeys(
            item.metric
            for key in sorted(calc.input_evidence)
            if (item := ctx.by_id.get(calc.input_evidence[key])) is not None and item.metric
        )
        kind = calc.calc_type.value.replace("_", " ")
        rows.append(
            (
                calc.calc_id,
                f"{kind}: {' / '.join(metrics)}" if metrics else kind,
                ctx.name_of(calc.entity_id),
                calc.period.fiscal_label if calc.period else "n/a",
                quantity_text(calc.result, percent_places=ctx.cfg.summary.percent_places),
            )
        )
        used.append(calc.calc_id)
    if not rows:
        return []
    return [
        TableBlock(
            title="Calculation records",
            columns=("Record", "Calculation", "Company", "Period", "Result"),
            rows=tuple(rows),
            calc_ids=tuple(used),
            note="Every result was computed by the calculation engine from the cited inputs.",
            priority=4,
        )
    ]


# ---------------------------------------------------------------- outlook
def outlook_scenarios(ctx: DraftContext) -> list[Block]:
    """Offer scenario readings that compare growth rates already reported (CLAUDE.md §0.7).

    No forward value is estimated: each scenario sets the latest reported growth rate beside the
    earlier one, quoting the calculation-engine records, with the stated assumptions attached.
    """
    section = ReportSection.OUTLOOK_SCENARIOS
    growth = growth_calcs(ctx)
    figures = annual_figures(ctx)
    cfg = ctx.cfg
    blocks: list[Block] = []
    for (entity, metric), held in sorted(figures.items()):
        labels = sorted(held, reverse=True)
        if len(labels) < 2:
            continue
        latest = growth.get((entity, metric, labels[0]))
        earlier = growth.get((entity, metric, labels[1]))
        if latest is None or earlier is None:
            continue
        places = cfg.summary.percent_places
        text = (
            f"Scenario reading for {ctx.name_of(entity)} {humanize(metric, ctx.labels)} (not a "
            f"forecast): persistence of the {labels[0]} growth rate of "
            f"{quantity_text(latest.result, percent_places=places)} versus reversion to the "
            f"{labels[1]} rate of {quantity_text(earlier.result, percent_places=places)}."
        )
        evidence = ctx.citable((*latest.input_evidence_ids, *earlier.input_evidence_ids))
        if not evidence:
            continue
        blocks.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        section,
                        ClaimKind.INTERPRETATION,
                        text,
                        evidence_ids=evidence,
                        calc_ids=(latest.calc_id, earlier.calc_id),
                        entity_id=entity,
                        assumptions=cfg.outlook.assumptions,
                    ),
                ),
                priority=3,
            )
        )
        if len(blocks) >= cfg.outlook.max_scenarios:
            break
    if blocks:
        blocks.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        section,
                        ClaimKind.UNCERTAINTY,
                        "No forward estimate of any figure is made here: the scenarios compare "
                        "growth rates that were already reported, and ARA-1 does not predict "
                        "prices or results.",
                        confidence=1.0,
                    ),
                ),
                priority=2,
            )
        )
    return blocks
