"""The risk section of a risk assessment: register, mapping, heat map, emerging risks (P44).

A risk assessment is organised around the company's own risk factors, so this module writes, only
from recorded evidence and calculation records:

* the **risk register**: each 10-K risk factor retrieved, in its own words (its heading sentence),
  mapped to the financial / operational / regulatory / competitive taxonomy by keyword, with its
  citation, the engine-computed indicators that bear on its category, the dated news about it, and a
  **qualitative** severity with the rule that gave it;
* the **mapping statement**: how many risk factors were retrieved and mapped, the method, its
  limits - the CO-4 method disclosure;
* the **heat map**: risk factors counted by category and severity (no probabilities are invented);
* the **emerging risks**: dated news that raises a risk no retrieved filing heading shares words
  with, each with its source and date;
* the **quantified indicators**: ratios and margins the calculation engine produced, with their ids.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta

from agent.draft_context import DraftContext, is_profile
from agent.draft_format import cut_sentences, humanize, quantity_text, sentence_case
from ara.figures import split_sentences
from ara.models.enums import CalcType, ClaimKind, DocType, EvidenceKind, ReportSection
from ara.models.evidence import Evidence
from ara.models.report_blocks import Block, ParagraphBlock, Statement, TableBlock
from ara.models.synthesis import CalcRecord

__all__ = ["risk_blocks"]

_FILING = frozenset({DocType.FILING_10K, DocType.FILING_10Q})
_SEVERITIES = ("Elevated", "Moderate", "Disclosed")
_UNCLASSIFIED = "unclassified"
_RISK_SCOPE = "risk_factors"  # the section key the filing extractor stamps on a risk-factor chunk
_WORD = re.compile(r"[a-z][a-z-]+")
_SCORE_TAIL = re.compile(r"\s+-\s+(?:positive|negative|neutral)\s+\(score[^)]*\)\s*$")


@dataclass(frozen=True, slots=True)
class _Indicator:
    label: str
    category: str
    period: str
    text: str
    calc: CalcRecord
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _Risk:
    number: int
    item: Evidence
    heading: str
    category: str
    news: tuple[Evidence, ...]
    indicators: tuple[_Indicator, ...]

    @property
    def severity(self) -> str:
        """Elevated: news and a quantified indicator, or two news items; Moderate: one signal."""
        signals = len(self.news) + len(self.indicators)
        if self.news and (self.indicators or len(self.news) > 1):
            return "Elevated"
        return "Moderate" if signals else "Disclosed"

    @property
    def rationale(self) -> str:
        news = len(self.news)
        parts = [
            f"{news} dated news item{'s' if news != 1 else ''}",
            f"{len(self.indicators)} quantified indicator"
            f"{'s' if len(self.indicators) != 1 else ''}",
        ]
        return f"{self.severity}: {' and '.join(parts)}"


def _headline(text: str) -> str:
    """Return news text without the sentiment scorer's suffix, which is not the source's words."""
    return _SCORE_TAIL.sub("", " ".join(text.split()))


def _date_of(item: Evidence) -> date | None:
    return item.as_of.date() if item.as_of else item.source.as_of


def _words(text: str, minimum: int) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if len(w) >= minimum}


def _heading(text: str, ctx: DraftContext) -> str | None:
    cfg = ctx.cfg.risk_register
    for sentence in split_sentences(text):
        low = sentence.lower()
        if any(c in low for c in cfg.heading_cues):
            return cut_sentences(
                " ".join(sentence.replace("|", "/").split()), cfg.heading_max_chars
            )
    return None


def _category(heading: str, ctx: DraftContext) -> str:
    low = heading.lower()
    best, best_hits = _UNCLASSIFIED, 0
    for name, cues in ctx.cfg.risk_register.taxonomy.items():
        hits = sum(1 for c in cues if c in low)
        if hits > best_hits:
            best, best_hits = name, hits
    return best


def _filing_risks(ctx: DraftContext) -> list[tuple[Evidence, str]]:
    """Return the risk-factor chunks held: (record, heading sentence), one per record."""
    found: list[tuple[Evidence, str]] = []
    seen: set[str] = set()
    for e in sorted(ctx.live, key=lambda i: i.evidence_id):
        if (
            e.kind not in {EvidenceKind.TEXTUAL, EvidenceKind.EVENT}
            or e.source.doc_type not in _FILING
            or not e.text
            or is_profile(e)
            or e.scope != _RISK_SCOPE
        ):
            continue
        heading = _heading(e.text, ctx)
        if heading is not None and heading not in seen:
            seen.add(heading)
            found.append((e, heading))
    return found


def _news(ctx: DraftContext, entity: str | None) -> list[Evidence]:
    cfg = ctx.cfg.risk_register
    allowed = {DocType(d) for d in cfg.news_doc_types}
    dated = [
        (e, _date_of(e))
        for e in ctx.live
        if e.source.doc_type in allowed
        and e.text
        and not is_profile(e)
        and (entity is None or e.entity_id in (None, entity))
    ]
    if not dated:
        return []
    newest = max((d for _, d in dated if d is not None), default=None)
    if newest is None:
        return []
    floor = newest - timedelta(days=cfg.news_days)
    return [
        e
        for e, d in sorted(dated, key=lambda p: (p[1] or date.min, p[0].evidence_id), reverse=True)
        if d is not None and d >= floor
    ]


def _indicators(ctx: DraftContext) -> list[_Indicator]:
    cfg = ctx.cfg.risk_register
    by_id = ctx.by_id
    places = ctx.cfg.summary.percent_places
    out: list[_Indicator] = []
    for calc in ctx.calcs.values():
        if calc.calc_type is CalcType.RATIO:
            num = by_id.get(calc.input_evidence.get("numerator", ""))
            den = by_id.get(calc.input_evidence.get("denominator", ""))
            if num is None or den is None or not num.metric or not den.metric:
                continue
            entry = cfg.indicators.get(f"{num.metric}/{den.metric}")
            if entry is None:
                continue
            label, category = entry
            source = num
        elif calc.calc_type is CalcType.MARGIN:
            first = by_id.get(next(iter(calc.input_evidence.values()), ""))
            if first is None or not first.metric:
                continue
            source = first
            label = f"{sentence_case(humanize(first.metric, ctx.labels))} margin"
            category = cfg.margin_category
        else:
            continue
        period = source.period.fiscal_label if source.period else "n/a"
        out.append(
            _Indicator(
                label,
                category,
                period,
                quantity_text(calc.result, percent_places=places),
                calc,
                tuple(calc.input_evidence_ids),
            )
        )
    return sorted(out, key=lambda i: (i.category, i.label, i.period), reverse=False)


def _build(ctx: DraftContext) -> tuple[list[_Risk], list[Evidence]]:
    cfg = ctx.cfg.risk_register
    filings = _filing_risks(ctx)
    entity = next((e.entity_id for e, _ in filings if e.entity_id), None)
    news = _news(ctx, entity)
    indicators = _indicators(ctx)
    risks: list[_Risk] = []
    used: set[str] = set()
    for number, (item, heading) in enumerate(filings, 1):
        category = _category(heading, ctx)
        mine = _words(heading, cfg.word_min_chars)
        about = tuple(
            n
            for n in news
            if len(mine & _words(n.text or "", cfg.word_min_chars)) >= cfg.shared_words
        )
        used.update(n.evidence_id for n in about)
        risks.append(
            _Risk(
                number,
                item,
                heading,
                category,
                about[:3],
                tuple(i for i in indicators if i.category == category)[:2],
            )
        )
    cues = tuple(c.lower() for c in ctx.cfg.risk.cues)
    emerging = [
        n
        for n in news
        if n.evidence_id not in used and any(c in (n.text or "").lower() for c in cues)
    ][: cfg.emerging_max]
    return risks, emerging


def _register(ctx: DraftContext, risks: list[_Risk]) -> TableBlock:
    rows: list[tuple[str, ...]] = []
    evidence: list[str] = []
    calcs: list[str] = []
    for r in risks:
        quant = "; ".join(
            f"{i.label} {i.period}: {i.text} [{i.calc.calc_id}]" for i in r.indicators
        )
        news = "; ".join(f"{_date_of(n)} [{n.evidence_id}]" for n in r.news)
        evidence += [r.item.evidence_id, *(n.evidence_id for n in r.news)]
        calcs += [i.calc.calc_id for i in r.indicators]
        rows.append(
            (
                f"R{r.number}",
                sentence_case(r.category),
                f"{r.heading} [{r.item.evidence_id}]",
                quant or "none retrieved for this category",
                news or "none",
                r.rationale,
            )
        )
    return TableBlock(
        title="Risk register (10-K risk factors retrieved)",
        columns=(
            "ID",
            "Category",
            "Risk factor (10-K)",
            "Quantification",
            "Dated news",
            "Severity",
        ),
        rows=tuple(rows),
        evidence_ids=tuple(dict.fromkeys(evidence)),
        calc_ids=tuple(dict.fromkeys(calcs)),
        note=(
            "Severity is qualitative (INTERPRETATION): Elevated = dated news and a quantified "
            "indicator, or two news items; Moderate = one signal; Disclosed = in the filing only. "
            "No probability is estimated."
        ),
        priority=1,
    )


def _heat_map(risks: list[_Risk]) -> TableBlock:
    categories = list(dict.fromkeys(r.category for r in risks))
    rows = tuple(
        (
            sentence_case(c),
            *(
                str(sum(1 for r in risks if r.category == c and r.severity == s))
                for s in _SEVERITIES
            ),
        )
        for c in categories
    )
    return TableBlock(
        title="Heat map: risk factors by category and qualitative severity",
        columns=("Category", *_SEVERITIES),
        rows=rows,
        evidence_ids=tuple(r.item.evidence_id for r in risks),
        note="Counts of the register's rows; severity is the rule stated under the register.",
        priority=2,
    )


def _indicator_table(ctx: DraftContext, indicators: list[_Indicator]) -> TableBlock | None:
    if not indicators:
        return None
    return TableBlock(
        title="Quantified risk indicators (calculation engine)",
        columns=("Indicator", "Category", "Period", "Value", "Calculation"),
        rows=tuple(
            (i.label, sentence_case(i.category), i.period, i.text, i.calc.calc_id)
            for i in indicators
        ),
        evidence_ids=tuple(dict.fromkeys(e for i in indicators for e in i.evidence_ids)),
        calc_ids=tuple(i.calc.calc_id for i in indicators),
        note="Ratios are a percentage of the denominator; each is reproducible from its record.",
        priority=2,
    )


def _statements(ctx: DraftContext, risks: list[_Risk], emerging: list[Evidence]) -> list[Statement]:
    section = ReportSection.RISK_ASSESSMENT
    out: list[Statement] = []
    unclassified = sum(1 for r in risks if r.category == _UNCLASSIFIED)
    mapped = len(risks) - unclassified
    taxonomy = ", ".join(ctx.cfg.risk_register.taxonomy)
    out.append(
        ctx.book.state(
            section,
            ClaimKind.UNCERTAINTY,
            f"{len(risks)} risk factors were retrieved from the filing excerpts the run holds and "
            f"{mapped} of them were mapped to the taxonomy ({taxonomy}) by keyword match on each "
            "factor's heading sentence. The method is lexical, covers only the retrieved excerpts, "
            "not the whole of Item 1A, and a factor can belong to more than "
            "one category; the first by cue count is shown.",
            confidence=1.0,
        )
    )
    out.append(
        ctx.book.state(
            section,
            ClaimKind.INTERPRETATION,
            "Severity ratings in the register are an interpretation: a count of independent "
            "signals "
            "(dated news about the same risk, engine-computed indicators for its category) that "
            "supports reading one disclosed risk as more pressing than another. They are not "
            "probabilities and not a forecast.",
            evidence_ids=tuple(r.item.evidence_id for r in risks[:1]),
            assumptions=(
                "news that shares words with a risk factor's heading concerns that risk",
                "an indicator for a category bears on every risk factor in that category",
            ),
            confidence=0.5,
        )
    )
    for item in emerging:
        out.append(
            ctx.book.state(
                section,
                ClaimKind.FACT,
                f"Emerging risk not matched to a retrieved filing heading ({_date_of(item)}, "
                f"{item.source.doc_type.value}, tier {item.source.tier}): "
                f"{cut_sentences(_headline(item.text or ''), ctx.cfg.risk.max_chars)}",
                evidence_ids=(item.evidence_id,),
                entity_id=item.entity_id,
            )
        )
    if not emerging:
        out.append(
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                "No dated news was found that raises a risk the retrieved filing headings do not "
                "already cover, so no emerging risk is stated.",
                confidence=1.0,
            )
        )
    return out


def risk_blocks(ctx: DraftContext) -> list[Block]:
    """Return the register, heat map, indicators and statements of a risk assessment."""
    risks, emerging = _build(ctx)
    section = ReportSection.RISK_ASSESSMENT
    if not risks:
        return [
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        section,
                        ClaimKind.UNCERTAINTY,
                        "No risk factor text from a filing was retrieved, so no risk register, "
                        "mapping or severity is stated; the items below are news and page text.",
                        confidence=1.0,
                    ),
                ),
                priority=1,
            )
        ]
    blocks: list[Block] = [_register(ctx, risks), _heat_map(risks)]
    table = _indicator_table(ctx, _indicators(ctx))
    if table is not None:
        blocks.append(table)
    else:
        blocks.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        section,
                        ClaimKind.UNCERTAINTY,
                        "No balance-sheet or cash-flow figures were retrieved, so no leverage, "
                        "liquidity or margin indicator is quantified for these risks.",
                        confidence=1.0,
                    ),
                ),
                priority=1,
            )
        )
    blocks.append(ParagraphBlock(statements=tuple(_statements(ctx, risks, emerging)), priority=1))
    if not any(e.source.doc_type is DocType.EARNINGS_TRANSCRIPT for e in ctx.live):
        blocks.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        section,
                        ClaimKind.UNCERTAINTY,
                        "No earnings-call transcript was retrieved, so management's commentary on "
                        "these risks is not cross-checked against the filing.",
                        confidence=1.0,
                    ),
                ),
                priority=2,
            )
        )
    return blocks
