"""Sections of a segment comparison: aligned table, caveats, growth and margins, share (P45).

Challenge 4 compares one *business* of each company (AWS, Microsoft's Intelligent Cloud as the
nearest disclosed stand-in for Azure, Google Cloud). Companies draw segment boundaries and fiscal
years differently, so this module writes, only from recorded evidence and calculation records:

* the **segment table**: each segment's latest fiscal-year revenue and operating income as its
  10-K segment note prints them, the prior year, and the engine's growth and operating margin;
* the **comparability statements**: the caveats of every member (``config/peer_segments.yaml``) and
  the fiscal-period gap between members, stated rather than adjusted;
* the **ranking**: which segment grew fastest and which earned the highest margin, as INTERPRETATION
  with its assumptions;
* **market share**: quoted from third-party coverage with tier and date, else disclosed as absent.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from agent.draft_context import DraftContext
from agent.draft_facts import growth_calcs
from agent.draft_format import cut_sentences, quantity_text
from ara.figures import split_sentences
from ara.models.enums import CalcType, ClaimKind, DocType, EvidenceKind, ReportSection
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
from tools.peer_config import SegmentMember, load_segment_mapping

__all__ = ["segment_financials", "segment_position", "segment_quantitative"]

_REVENUE = "SegmentRevenue"
_INCOME = "SegmentOperatingIncome"
_UNAVAILABLE = "n/a"
_PRESS = frozenset({DocType.WEB_PAGE, DocType.NEWS_ARTICLE})


@dataclass(frozen=True, slots=True)
class _Segment:
    entity: str
    name: str
    revenue: Evidence
    prior_revenue: Evidence | None
    income: Evidence | None
    prior_income: Evidence | None
    growth: CalcRecord | None
    margin: CalcRecord | None


def _segment_evidence(ctx: DraftContext) -> dict[tuple[str, str, str], list[Evidence]]:
    held: dict[tuple[str, str, str], list[Evidence]] = {}
    for e in ctx.live:
        if (
            e.kind is EvidenceKind.NUMERIC
            and e.entity_id
            and e.scope
            and e.period is not None
            and e.metric in (_REVENUE, _INCOME)
        ):
            held.setdefault((e.entity_id, e.scope, e.metric), []).append(e)
    for items in held.values():
        items.sort(key=lambda i: i.period.end if i.period else date.min, reverse=True)
    return held


def _margin_of(ctx: DraftContext, income: Evidence | None) -> CalcRecord | None:
    if income is None:
        return None
    for calc in ctx.calcs.values():
        if (
            calc.calc_type is CalcType.RATIO
            and calc.input_evidence.get("numerator") == income.evidence_id
        ):
            return calc
    return None


def _segments(ctx: DraftContext) -> list[_Segment]:
    held = _segment_evidence(ctx)
    growth = growth_calcs(ctx)
    out: list[_Segment] = []
    for entity, scope in sorted({(ent, sc) for ent, sc, _ in held}):
        rev = held.get((entity, scope, _REVENUE), [])
        inc = held.get((entity, scope, _INCOME), [])
        if not rev or rev[0].period is None:
            continue
        label = rev[0].period.fiscal_label
        out.append(
            _Segment(
                entity=entity,
                name=scope,
                revenue=rev[0],
                prior_revenue=rev[1] if len(rev) > 1 else None,
                income=inc[0] if inc else None,
                prior_income=inc[1] if len(inc) > 1 else None,
                growth=growth.get((entity, _REVENUE, label)),
                margin=_margin_of(ctx, inc[0] if inc else None),
            )
        )
    return out


def _members(segments: list[_Segment]) -> dict[str, SegmentMember]:
    """Return the configured mapping entry for each segment shown, by segment name."""
    names = {s.name for s in segments}
    found: dict[str, SegmentMember] = {}
    for group in load_segment_mapping().groups.values():
        for member in group.members:
            if member.segment in names:
                found[member.segment] = member
    return found


def _places(ctx: DraftContext) -> int:
    return ctx.cfg.summary.percent_places


def _pct(ctx: DraftContext, calc: CalcRecord | None, *, signed: bool = False) -> str:
    if calc is None:
        return _UNAVAILABLE
    text = quantity_text(calc.result, percent_places=_places(ctx))
    return f"+{text}" if signed and calc.result.value > 0 else text


def _money(item: Evidence | None) -> str:
    return quantity_text(item.quantity) if item is not None and item.quantity else _UNAVAILABLE


def _period(item: Evidence) -> str:
    assert item.period is not None  # noqa: S101 - _segments requires a period
    return f"{item.period.fiscal_label} (to {item.period.end})"


def _table(ctx: DraftContext, segments: list[_Segment]) -> TableBlock:
    members = _members(segments)
    rows: list[tuple[str, ...]] = []
    evidence: list[str] = []
    calcs: list[str] = []
    for s in segments:
        member = members.get(s.name)
        basis = member.comparability.replace("_", " ") if member else "not mapped"
        rows.append(
            (
                f"{ctx.name_of(s.entity)}: {s.name}",
                basis,
                _period(s.revenue),
                _money(s.revenue),
                _money(s.prior_revenue),
                _pct(ctx, s.growth, signed=True),
                _money(s.income),
                _pct(ctx, s.margin),
            )
        )
        evidence += [
            i.evidence_id
            for i in (s.revenue, s.prior_revenue, s.income, s.prior_income)
            if i is not None
        ]
        calcs += [c.calc_id for c in (s.growth, s.margin) if c is not None]
    return TableBlock(
        title="Cloud segments as each company reports them (latest fiscal year)",
        columns=(
            "Segment",
            "Basis",
            "Fiscal year",
            "Revenue",
            "Prior year",
            "Growth",
            "Operating income",
            "Operating margin",
        ),
        rows=tuple(rows),
        evidence_ids=tuple(dict.fromkeys(evidence)),
        calc_ids=tuple(dict.fromkeys(calcs)),
        note=(
            "Figures are the segment notes of each company's 10-K. Growth and operating margin "
            "are the calculation engine's; 'n/a' means the filing note gave no value. Fiscal "
            "years differ and no calendarisation is applied."
        ),
        priority=1,
    )


def _caveats(ctx: DraftContext, segments: list[_Segment]) -> list[Statement]:
    section = ReportSection.FINANCIAL_ANALYSIS
    members = _members(segments)
    out: list[Statement] = []
    seen: set[str] = set()
    for s in segments:
        member = members.get(s.name)
        if member is None:
            continue
        for caveat in member.caveats:
            if caveat in seen:
                continue
            seen.add(caveat)
            out.append(
                ctx.book.state(
                    section,
                    ClaimKind.UNCERTAINTY,
                    f"{s.name} ({ctx.name_of(s.entity)}): {caveat}",
                    evidence_ids=(s.revenue.evidence_id,),
                    entity_id=s.entity,
                    confidence=1.0,
                )
            )
    for group in load_segment_mapping().groups.values():
        names = {m.segment for m in group.members}
        if names & {s.name for s in segments}:
            out.extend(
                ctx.book.state(section, ClaimKind.UNCERTAINTY, c, confidence=1.0)
                for c in group.common_caveats
                if "Market share" not in c
            )
            break
    return out


def _alignment(ctx: DraftContext, segments: list[_Segment]) -> Statement | None:
    ends = {s.name: s.revenue.period.end for s in segments if s.revenue.period}
    if len(set(ends.values())) < 2:
        return None
    latest = max(ends.values())
    detail = "; ".join(
        f"{name} ended {end} ({(latest - end).days} days before the latest)"
        if end != latest
        else f"{name} ended {end}"
        for name, end in sorted(ends.items(), key=lambda kv: kv[1])
    )
    return ctx.book.state(
        ReportSection.FINANCIAL_ANALYSIS,
        ClaimKind.UNCERTAINTY,
        "The fiscal years compared do not cover the same twelve months: "
        f"{detail}. Segment figures are annual in the filings, so they are shown in each "
        "company's own fiscal year and not adjusted; differences may reflect timing as well as "
        "performance.",
        evidence_ids=tuple(s.revenue.evidence_id for s in segments),
        confidence=1.0,
    )


def segment_financials(ctx: DraftContext) -> list[Block]:
    """Return the segment table and its comparability statements."""
    segments = _segments(ctx)
    if len(segments) < 2:
        return []
    blocks: list[Block] = [_table(ctx, segments)]
    statements = _caveats(ctx, segments)
    aligned = _alignment(ctx, segments)
    if aligned is not None:
        statements.insert(0, aligned)
    blocks.append(ParagraphBlock(statements=tuple(statements), priority=1))
    return blocks


def _percent_value(calc: CalcRecord) -> Decimal:
    return (calc.result.value * 100).quantize(Decimal("0.1"))


def _chart(ctx: DraftContext, segments: list[_Segment]) -> ChartBlock | None:
    shown = [s for s in segments if s.growth is not None and s.margin is not None]
    if len(shown) < 2:
        return None
    calcs = [c for s in shown for c in (s.growth, s.margin) if c is not None]
    return ChartBlock(
        chart=ChartSpec(
            kind="bar",
            title="Segment revenue growth and operating margin, latest fiscal year (%)",
            x_labels=tuple(
                f"{s.name} ({s.revenue.period.fiscal_label})" for s in shown if s.revenue.period
            ),
            series=(
                ChartSeries(
                    name="Revenue growth",
                    values=tuple(_percent_value(s.growth) for s in shown if s.growth),
                ),
                ChartSeries(
                    name="Operating margin",
                    values=tuple(_percent_value(s.margin) for s in shown if s.margin),
                ),
            ),
            y_label="percent",
        ),
        evidence_ids=tuple(dict.fromkeys(i for c in calcs for i in c.input_evidence_ids)),
        calc_ids=tuple(dict.fromkeys(c.calc_id for c in calcs)),
        priority=3,
    )


def segment_quantitative(ctx: DraftContext) -> list[Block]:
    """Return growth and margin statements, the chart and the ordering of the segments."""
    segments = _segments(ctx)
    if len(segments) < 2:
        return []
    section = ReportSection.QUANTITATIVE_ANALYSIS
    facts: list[Statement] = []
    for s in segments:
        for calc, what in ((s.growth, "revenue growth"), (s.margin, "operating margin")):
            if calc is None:
                continue
            facts.append(
                ctx.book.state(
                    section,
                    ClaimKind.CALCULATION,
                    f"{ctx.name_of(s.entity)}'s {s.name} segment {what} in "
                    f"{s.revenue.period.fiscal_label if s.revenue.period else 'the latest year'} "
                    f"was {_pct(ctx, calc, signed=what == 'revenue growth')}.",
                    evidence_ids=calc.input_evidence_ids,
                    calc_ids=(calc.calc_id,),
                    entity_id=s.entity,
                )
            )
    blocks: list[Block] = []
    if facts:
        blocks.append(ParagraphBlock(statements=tuple(facts), priority=1))
    chart = _chart(ctx, segments)
    if chart is not None:
        blocks.append(chart)
    return blocks


def _leader(segments: list[_Segment], pick: str) -> _Segment | None:
    scored = [(getattr(s, pick), s) for s in segments if getattr(s, pick) is not None]
    if len(scored) < 2:
        return None
    return max(scored, key=lambda p: p[0].result.value)[1]


def _ordering(ctx: DraftContext, segments: list[_Segment]) -> list[Statement]:
    section = ReportSection.COMPETITIVE_POSITION
    fastest, richest = _leader(segments, "growth"), _leader(segments, "margin")
    parts: list[str] = []
    calcs: list[str] = []
    if fastest is not None and fastest.growth is not None:
        parts.append(
            f"{fastest.name} grew revenue fastest ({_pct(ctx, fastest.growth, signed=True)})"
        )
        calcs.append(fastest.growth.calc_id)
    if richest is not None and richest.margin is not None:
        parts.append(
            f"{richest.name} earned the highest operating margin ({_pct(ctx, richest.margin)})"
        )
        calcs.append(richest.margin.calc_id)
    if not parts:
        return []
    return [
        ctx.book.state(
            section,
            ClaimKind.INTERPRETATION,
            "On the retrieved segment figures, " + " and ".join(parts) + ". This orders segments "
            "that are defined differently and cover different fiscal years; it shows relative "
            "reported performance, not which business is better positioned.",
            calc_ids=calcs,
            assumptions=(
                "each company's own segment definition and cost allocation is taken as reported",
                "Intelligent Cloud stands in for Azure, which is not separately disclosed",
                "fiscal years are compared as labelled, without calendarisation",
            ),
            confidence=0.5,
        )
    ]


def _market_share(ctx: DraftContext, segments: list[_Segment]) -> list[Statement]:
    cfg = ctx.cfg.segments
    section = ReportSection.COMPETITIVE_POSITION
    found: list[tuple[Evidence, str]] = []
    for e in ctx.live:
        if e.source.doc_type not in _PRESS or not e.text:
            continue
        for sentence in split_sentences(e.text):
            low = sentence.lower()
            if "%" in sentence and any(c in low for c in cfg.share_cues):
                found.append((e, sentence))
                break
    found.sort(key=lambda p: (p[0].source.tier, p[0].evidence_id))
    out: list[Statement] = []
    for e, sentence in found[: cfg.max_quotes]:
        when = e.as_of.date() if e.as_of else e.source.as_of
        quote = cut_sentences(" ".join(sentence.split()), cfg.quote_max_chars)
        out.append(
            ctx.book.state(
                section,
                ClaimKind.FACT,
                f"Market share as third-party coverage reported it ({e.source.doc_type.value}, "
                f"tier {e.source.tier}, {when}): “{quote}”",
                evidence_ids=(e.evidence_id,),
            )
        )
    if out:
        out.append(
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                "Market share is not in SEC filings; the figures above are quoted from web "
                "coverage of analyst estimates, are not independently verified, and their "
                "periods and definitions (infrastructure services versus all cloud) may differ "
                "from each other and from the segments compared here.",
                confidence=1.0,
            )
        )
    else:
        out.append(
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                "No third-party market-share estimate was found in a free source, so no market "
                "share is stated; it is not computed from the segment figures.",
                confidence=1.0,
            )
        )
    return out


def segment_position(ctx: DraftContext) -> list[Block]:
    """Return market share (sourced or disclosed absent) and the ordering of the segments."""
    segments = _segments(ctx)
    if len(segments) < 2:
        return []
    return [
        ParagraphBlock(statements=tuple(_market_share(ctx, segments)), priority=2),
        ParagraphBlock(statements=tuple(_ordering(ctx, segments)), priority=2),
    ]
