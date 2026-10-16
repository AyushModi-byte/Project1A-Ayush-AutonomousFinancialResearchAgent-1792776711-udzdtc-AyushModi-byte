"""Sections written straight from evidence: overview, financials, developments, risks, peers (P37).

Every sentence quotes or restates one recorded evidence record and cites it; every table cell is
formatted from a recorded quantity and the table cites the records behind its cells. A section with
nothing to say returns no blocks, and the report then shows it as ``Not completed`` with the
degradation note (PRD §54) - the drafter never fills a gap.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal

from agent.draft_context import DraftContext
from agent.draft_format import cut_sentences, humanize, quantity_text, sentence_case
from ara.models.enums import (
    SCALE_FACTORS,
    CalcType,
    ClaimKind,
    DocType,
    EvidenceKind,
    ReportSection,
    Scale,
)
from ara.models.evidence import Evidence
from ara.models.report_blocks import (
    Block,
    ChartBlock,
    ChartSeries,
    ChartSpec,
    ParagraphBlock,
    Statement,
    TableBlock,
)
from ara.models.synthesis import CalcRecord

__all__ = [
    "annual_figures",
    "company_overview",
    "competitive_position",
    "financial_table",
    "key_developments",
    "risk_assessment",
]

_ANNUAL = re.compile(r"^FY\d{4}$")
_PROFILE_TOOL = "company_profile"
_PEER_TOOL = "peer_comparison"
_UNAVAILABLE = "n/a"


def _rank(ctx: DraftContext, item: Evidence) -> tuple[int, int, float, int]:
    """Order candidates for one figure: resolved choice, then tier, then extraction confidence."""
    digits = "".join(ch for ch in item.evidence_id if ch.isdigit())
    return (
        0 if item.evidence_id in ctx.chosen else 1,
        item.source.tier,
        -item.extraction_confidence,
        int(digits) if digits else 0,
    )


def annual_figures(ctx: DraftContext) -> dict[tuple[str, str], dict[str, Evidence]]:
    """Return the figure to show for each (entity, metric) and annual fiscal label.

    When several records report the same figure the resolution's choice wins, then the higher tier;
    nothing is averaged. Peer-comparison evidence is a different table and is left out.
    """
    held: dict[tuple[str, str, str], list[Evidence]] = defaultdict(list)
    for e in ctx.live:
        if (
            e.kind is EvidenceKind.NUMERIC
            and e.entity_id
            and e.metric
            and e.period is not None
            and _ANNUAL.match(e.period.fiscal_label)
            and e.source.tool != _PEER_TOOL
        ):
            held[(e.entity_id, e.metric, e.period.fiscal_label)].append(e)
    figures: dict[tuple[str, str], dict[str, Evidence]] = defaultdict(dict)
    for (entity, metric, label), items in held.items():
        figures[(entity, metric)][label] = min(items, key=lambda i: _rank(ctx, i))
    return figures


def growth_calcs(ctx: DraftContext) -> dict[tuple[str, str, str], CalcRecord]:
    """Return the year-over-year growth calculation for each (entity, metric, fiscal label)."""
    by_id = ctx.by_id
    found: dict[tuple[str, str, str], CalcRecord] = {}
    for calc in ctx.calcs.values():
        if calc.calc_type is not CalcType.GROWTH_YOY or calc.period is None or not calc.entity_id:
            continue
        current = by_id.get(calc.input_evidence.get("current", ""))
        if current is not None and current.metric:
            found.setdefault((calc.entity_id, current.metric, calc.period.fiscal_label), calc)
    return found


def _statement(ctx: DraftContext, section: ReportSection, item: Evidence, text: str) -> Statement:
    """Register a FACT that restates or quotes ``item``."""
    return ctx.book.state(
        section,
        ClaimKind.FACT,
        text,
        evidence_ids=(item.evidence_id,),
        entity_id=item.entity_id,
    )


def _as_of(item: Evidence) -> str:
    when = item.as_of.date() if item.as_of else item.source.as_of
    return str(when) if when else "an undated record"


# ---------------------------------------------------------------- company overview
def _profile_facts(ctx: DraftContext) -> list[Evidence]:
    return [e for e in ctx.live if e.source.tool == _PROFILE_TOOL]


def _is_executive(ctx: DraftContext, item: Evidence) -> bool:
    return item.scope == ctx.cfg.profile.executive_scope


def _executives(ctx: DraftContext, facts: list[Evidence]) -> TableBlock | None:
    rows: list[tuple[str, ...]] = []
    for item in sorted((f for f in facts if _is_executive(ctx, f)), key=lambda f: _rank(ctx, f)):
        name, _, title = (item.text or "").partition(",")
        if not name.strip() or not title.strip():
            continue
        origin = f"{item.source.doc_type.value} (tier {item.source.tier})"
        rows.append((name.strip(), title.strip(), origin, item.evidence_id))
    if not rows:
        return None
    entity = next((f.entity_id for f in facts if _is_executive(ctx, f)), None)
    kept = rows[: max(ctx.budget * 2, 4)]
    return TableBlock(
        title=f"Executive officers as reported by {ctx.name_of(entity)}'s sources",
        columns=("Name", "Title as reported", "Reported by", "Evidence"),
        rows=tuple(kept),
        evidence_ids=tuple(r[3] for r in kept),
        note=(
            "Each row is one source's record, quoted; names and titles are not reconciled "
            "between sources."
        ),
        priority=2,
    )


def company_overview(ctx: DraftContext) -> list[Block]:
    """Describe the company from the profile tool's sourced facts."""
    section = ReportSection.COMPANY_OVERVIEW
    facts = _profile_facts(ctx)
    cfg = ctx.cfg.profile
    plain = [f for f in facts if f.quantity is None and not _is_executive(ctx, f)]
    statements: list[Statement] = []
    descriptions = [
        f
        for f in plain
        if cfg.fiscal_year_phrase not in (f.text or "")
        and cfg.headquarters_phrase not in (f.text or "")
    ]
    if descriptions:
        best = min(descriptions, key=lambda f: (f.source.tier, -len(f.text or ""), f.evidence_id))
        quote = cut_sentences(best.text or "", cfg.description_max_chars)
        statements.append(
            _statement(
                ctx,
                section,
                best,
                f"Company description ({best.source.doc_type.value}, as of {_as_of(best)}): "
                f"{quote}",
            )
        )
    for phrase in (cfg.headquarters_phrase, cfg.fiscal_year_phrase):
        match = [f for f in plain if phrase in (f.text or "")]
        if match:
            top = min(match, key=lambda f: _rank(ctx, f))
            statements.append(_statement(ctx, section, top, (top.text or "").strip() + "."))
    for item in sorted((f for f in facts if f.quantity is not None), key=lambda f: f.evidence_id):
        assert item.quantity is not None  # noqa: S101 - narrowed by the filter above
        statements.append(
            ctx.book.state(
                section,
                ClaimKind.FACT,
                f"{sentence_case(humanize(item.metric or 'value', ctx.labels))} of "
                f"{item.entity_id}, as of {_as_of(item)}: "
                f"{quantity_text(item.quantity, percent_places=ctx.cfg.summary.percent_places)}.",
                evidence_ids=(item.evidence_id,),
                numeric=item.quantity,
                metric=item.metric,
                entity_id=item.entity_id,
            )
        )
    blocks: list[Block] = [ParagraphBlock(statements=(s,), priority=1) for s in statements[:1]]
    if len(statements) > 1:
        blocks.append(ParagraphBlock(statements=tuple(statements[1:]), priority=2))
    table = _executives(ctx, facts)
    if table is not None:
        blocks.append(table)
        sources = {f.source.tier for f in facts if _is_executive(ctx, f)}
        if len(sources) > 1 or len({f.source.doc_type for f in facts if _is_executive(ctx, f)}) > 1:
            blocks.append(
                ParagraphBlock(
                    statements=(
                        ctx.book.state(
                            section,
                            ClaimKind.UNCERTAINTY,
                            "Executive officers come from more than one source and are listed as "
                            "each source reported them; where the lists differ in naming or titles "
                            "the difference is shown, not resolved.",
                            confidence=1.0,
                        ),
                    ),
                    priority=3,
                )
            )
    return blocks


# ---------------------------------------------------------------- financial analysis
def _headline_rows(
    ctx: DraftContext, entity: str, labels: list[str]
) -> tuple[list[tuple[str, ...]], list[str], list[str]]:
    figures = annual_figures(ctx)
    growth = growth_calcs(ctx)
    rows: list[tuple[str, ...]] = []
    evidence: list[str] = []
    calcs: list[str] = []
    places = ctx.cfg.summary.percent_places
    for metric in ctx.cfg.financial.headline_metrics:
        held = figures.get((entity, metric))
        if not held:
            continue
        cells = [sentence_case(humanize(metric, ctx.labels))]
        for label in labels:
            item = held.get(label)
            if item is None or item.quantity is None:
                cells.append(_UNAVAILABLE)
                continue
            cells.append(quantity_text(item.quantity, percent_places=places))
            evidence.append(item.evidence_id)
        rows.append(tuple(cells))
        rates = [growth.get((entity, metric, label)) for label in labels]
        if any(rates):
            line = [f"{sentence_case(humanize(metric, ctx.labels))} growth, year over year"]
            for rate in rates:
                if rate is None:
                    line.append(_UNAVAILABLE)
                else:
                    ratio = rate.result.value
                    text = quantity_text(rate.result, percent_places=places)
                    line.append(f"+{text}" if ratio > 0 else text)
                    calcs.append(rate.calc_id)
            rows.append(tuple(line))
    return rows, evidence, calcs


def financial_table(ctx: DraftContext) -> list[Block]:
    """Return the multi-year headline table, its growth rows and a chart, per entity."""
    figures = annual_figures(ctx)
    entities = sorted({entity for entity, _ in figures})
    blocks: list[Block] = []
    for entity in entities[:3]:
        have = {
            label
            for (ent, metric), held in figures.items()
            if ent == entity and metric in ctx.cfg.financial.headline_metrics
            for label in held
        }
        labels = sorted(have, reverse=True)[: ctx.cfg.financial.years]
        if not labels:
            continue
        rows, evidence, calcs = _headline_rows(ctx, entity, labels)
        if not rows:
            continue
        currencies = {
            e.quantity.currency
            for (ent, _), held in figures.items()
            if ent == entity
            for e in held.values()
            if e.quantity is not None and e.quantity.currency
        }
        note = (
            f"Fiscal years as labelled by {ctx.name_of(entity)}'s filings; 'n/a' means the "
            "retrieved data holds no value for that year. Growth rows are calculation-engine "
            "records."
        )
        blocks.append(
            TableBlock(
                title=f"{ctx.name_of(entity)}: headline annual figures"
                + (f" ({', '.join(sorted(currencies))})" if currencies else ""),
                columns=("Metric", *labels),
                rows=tuple(rows),
                evidence_ids=tuple(dict.fromkeys(evidence)),
                calc_ids=tuple(dict.fromkeys(calcs)),
                note=note,
                priority=1,
            )
        )
        chart = _chart(ctx, entity, sorted(labels), figures)
        if chart is not None:
            blocks.append(chart)
    return blocks


def _chart(
    ctx: DraftContext,
    entity: str,
    labels: list[str],
    figures: dict[tuple[str, str], dict[str, Evidence]],
) -> ChartBlock | None:
    series: list[ChartSeries] = []
    used: list[str] = []
    for metric in ctx.cfg.financial.chart_metrics:
        held = figures.get((entity, metric), {})
        picked = [held.get(label) for label in labels]
        if any(p is None or p.quantity is None or p.quantity.currency != "USD" for p in picked):
            continue
        values = tuple(
            (p.quantity.base_value / SCALE_FACTORS[Scale.BILLIONS]).quantize(Decimal("0.01"))
            for p in picked
            if p is not None and p.quantity is not None
        )
        series.append(ChartSeries(name=sentence_case(humanize(metric, ctx.labels)), values=values))
        used.extend(p.evidence_id for p in picked if p is not None)
    if not series or len(labels) < 2:
        return None
    return ChartBlock(
        chart=ChartSpec(
            kind="bar",
            title=f"{ctx.name_of(entity)}: annual figures, USD billions",
            x_labels=tuple(labels),
            series=tuple(series),
            y_label="USD billions",
        ),
        evidence_ids=tuple(dict.fromkeys(used)),
        priority=5,
    )


# ---------------------------------------------------------------- developments, risks, peers
def _texts(ctx: DraftContext, doc_types: tuple[str, ...]) -> list[Evidence]:
    allowed = {DocType(d) for d in doc_types}
    return [
        e
        for e in ctx.live
        if e.kind in {EvidenceKind.TEXTUAL, EvidenceKind.EVENT}
        and e.source.doc_type in allowed
        and e.source.tool != _PROFILE_TOOL
        and e.text
    ]


def _dated(item: Evidence) -> str:
    return item.as_of.date().isoformat() if item.as_of else "0000-00-00"


def _quotes(
    ctx: DraftContext, section: ReportSection, items: list[Evidence], limit: int, chars: int
) -> list[Block]:
    ordered = sorted(items, key=lambda e: (_dated(e), -e.source.tier), reverse=True)[:limit]
    blocks: list[Block] = []
    for item in ordered:
        text = f"{_as_of(item)} ({item.source.doc_type.value}, tier {item.source.tier}): " + (
            cut_sentences(item.text or "", chars)
        )
        blocks.append(
            ParagraphBlock(statements=(_statement(ctx, section, item, text),), priority=3)
        )
    return blocks


def key_developments(ctx: DraftContext) -> list[Block]:
    """Quote the most recent news, releases and current reports the run retrieved."""
    cfg = ctx.cfg.developments
    items = _texts(ctx, cfg.doc_types)
    return _quotes(ctx, ReportSection.KEY_DEVELOPMENTS, items, ctx.budget, cfg.max_chars)


def risk_assessment(ctx: DraftContext) -> list[Block]:
    """Quote filing or news text that raises a risk (the cues are in ``config/drafter.yaml``)."""
    cfg = ctx.cfg.risk
    cues = tuple(c.lower() for c in cfg.cues)
    items = [
        e for e in _texts(ctx, cfg.doc_types) if any(c in (e.text or "").lower() for c in cues)
    ]
    return _quotes(ctx, ReportSection.RISK_ASSESSMENT, items, ctx.budget, cfg.max_chars)


def competitive_position(ctx: DraftContext) -> list[Block]:
    """Tabulate the peer comparison's figures, as reported, with the comparability scope."""
    items = sorted(
        (e for e in ctx.live if e.source.tool == _PEER_TOOL and e.quantity is not None),
        key=lambda e: (
            e.metric or "",
            e.period.fiscal_label if e.period else "",
            e.entity_id or "",
        ),
    )[: ctx.budget * 4]
    if not items:
        return []
    rows = []
    for e in items:
        assert e.quantity is not None  # noqa: S101 - narrowed by the filter above
        rows.append(
            (
                ctx.name_of(e.entity_id),
                sentence_case(humanize(e.metric or "value", ctx.labels)),
                e.period.fiscal_label if e.period else _as_of(e),
                quantity_text(e.quantity, percent_places=ctx.cfg.summary.percent_places),
                e.scope or "company",
            )
        )
    return [
        TableBlock(
            title="Peer comparison, as reported",
            columns=("Company", "Metric", "Period", "Value", "Scope"),
            rows=tuple(rows),
            evidence_ids=tuple(e.evidence_id for e in items),
            note="Values are each company's reported figure; no peer value is averaged or imputed.",
            priority=2,
        )
    ]
