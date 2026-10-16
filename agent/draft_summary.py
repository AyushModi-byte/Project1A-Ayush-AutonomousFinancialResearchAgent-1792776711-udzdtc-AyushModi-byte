"""The executive summary: the report's headline facts, each a registered claim (P37).

It selects, it does not summarise freely: the company's own description (first sentence, quoted),
then for each headline metric the latest annual figure and, where the calculation engine produced
one, its year-over-year growth. Each item is written by the same routines as the body, so it cites
the same evidence and calculations and is verified like any other claim. When the report is
incomplete the degradation caveat is placed above it by the renderer (``banners``).
"""

from __future__ import annotations

from agent.draft_context import DraftContext
from agent.draft_facts import annual_figures, growth_calcs
from agent.draft_format import cut_sentences, humanize, quantity_text
from ara.models.enums import ClaimKind, ReportSection
from ara.models.report_blocks import Block, ParagraphBlock, Statement

__all__ = ["executive_summary"]

_PROFILE_TOOL = "company_profile"


def _description(ctx: DraftContext) -> Statement | None:
    cfg = ctx.cfg.profile
    options = [
        e
        for e in ctx.live
        if e.source.tool == _PROFILE_TOOL
        and e.quantity is None
        and e.scope != cfg.executive_scope
        and cfg.fiscal_year_phrase not in (e.text or "")
        and cfg.headquarters_phrase not in (e.text or "")
        and e.text
    ]
    if not options:
        return None
    best = min(options, key=lambda e: (e.source.tier, -len(e.text or ""), e.evidence_id))
    first = cut_sentences(best.text or "", 220)
    return ctx.book.state(
        ReportSection.EXECUTIVE_SUMMARY,
        ClaimKind.FACT,
        f"{ctx.name_of(best.entity_id)} describes itself: {first}",
        evidence_ids=(best.evidence_id,),
        entity_id=best.entity_id,
    )


def executive_summary(ctx: DraftContext) -> list[Block]:
    """Return the summary's blocks, or none when the run holds nothing to summarise."""
    section = ReportSection.EXECUTIVE_SUMMARY
    limit = min(ctx.cfg.summary.max_items, max(2, ctx.budget))
    places = ctx.cfg.summary.percent_places
    statements: list[Statement] = []
    first = _description(ctx)
    if first is not None:
        statements.append(first)
    figures, growth = annual_figures(ctx), growth_calcs(ctx)
    for entity in sorted({e for e, _ in figures})[:2]:
        for metric in ctx.cfg.financial.headline_metrics:
            held = figures.get((entity, metric))
            if not held or len(statements) >= limit:
                continue
            label = max(held)
            item = held[label]
            if item.quantity is None:
                continue
            name = humanize(metric, ctx.labels)
            statements.append(
                ctx.book.state(
                    section,
                    ClaimKind.FACT,
                    f"{entity} {name} for {label} was "
                    f"{quantity_text(item.quantity, percent_places=places)}.",
                    evidence_ids=(item.evidence_id,),
                    numeric=item.quantity,
                    metric=metric,
                    entity_id=entity,
                    period=item.period,
                )
            )
            rate = growth.get((entity, metric, label))
            if rate is not None and len(statements) < limit:
                evidence = ctx.citable(rate.input_evidence_ids)
                if evidence:
                    sign = "+" if rate.result.value > 0 else ""
                    statements.append(
                        ctx.book.state(
                            section,
                            ClaimKind.CALCULATION,
                            f"{entity} {name} growth in {label} against the prior year was "
                            f"{sign}{quantity_text(rate.result, percent_places=places)}.",
                            evidence_ids=evidence,
                            calc_ids=(rate.calc_id,),
                            numeric=rate.result,
                            metric=metric,
                            entity_id=entity,
                            period=rate.period,
                        )
                    )
    if not statements:
        return []
    blocks: list[Block] = [ParagraphBlock(statements=tuple(statements[:2]), priority=1)]
    if len(statements) > 2:
        blocks.append(ParagraphBlock(statements=tuple(statements[2:]), priority=2))
    return blocks
