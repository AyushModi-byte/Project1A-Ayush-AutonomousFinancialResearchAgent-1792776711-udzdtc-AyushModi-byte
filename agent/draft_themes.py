"""Cross-company themes from what memory holds: the sector report's findings (P48; ADR-135).

Challenge 7 asks what themes emerge across companies researched earlier. The passages recalled
from memory keep their original source (the 10-K, the page, its date); this module reads them for
the themes configured in ``config/drafter.yaml`` (``themes:``) and reports a theme only when
passages of at least ``min_companies`` companies mention it, quoting one sentence per company, so a
reader can check the claim against the source rather than trust a summary.

* A theme is a **topic a passage mentions**: a sentence containing one of its cues. This is a
  keyword match, not a reading of meaning, and the report says so.
* A theme with **stance cues** has a direction per company (upside, downside, both). Companies whose
  passages lean opposite ways on a theme are reported as a divergence; where none do, the report
  says the configured cues found none, which does not show there is none.
* Every quoted finding is dated; a finding older than ``stale_days`` is flagged in the freshness
  table (age is computed here from the source date, never written inside a claim).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from agent.draft_config import ThemeDimension
from agent.draft_context import DraftContext, is_profile
from ara.models.enums import ClaimKind, EvidenceKind, ReportSection
from ara.models.evidence import Evidence
from ara.models.report_blocks import Block, ParagraphBlock, Statement, TableBlock
from memory.evidence_records import MEMORY_TOOL

__all__ = [
    "themes_cross_source",
    "themes_financial_gap",
    "themes_freshness",
    "themes_opportunities",
    "themes_risks",
    "themes_summary",
]

_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
_MIN_CHARS = 50
_MAX_CHARS = 700


@dataclass(frozen=True, slots=True)
class _Hit:
    evidence: Evidence
    sentence: str
    stance: str  # "upside", "downside", "mixed" or "none"


@dataclass(slots=True)
class _Theme:
    key: str
    cfg: ThemeDimension
    by_company: dict[str, list[_Hit]] = field(default_factory=dict)

    @property
    def companies(self) -> list[str]:
        return sorted(self.by_company)


def _scope(ctx: DraftContext) -> frozenset[str]:
    return frozenset(e.ticker for e in ctx.entities if e.ticker)


def _passages(ctx: DraftContext) -> list[Evidence]:
    """Passages recalled from memory about the companies in scope: citable, not a profile fact."""
    scope = _scope(ctx)
    return [
        e
        for e in ctx.live
        if e.source.tool == MEMORY_TOOL
        and e.kind is EvidenceKind.TEXTUAL
        and e.entity_id in scope
        and e.evidence_id in ctx.citations
        and e.text
        and not is_profile(e)
    ]


def _sentences(text: str) -> list[str]:
    cleaned = (" ".join(part.split()) for part in _SENTENCE.split(text))
    return [s for s in cleaned if _MIN_CHARS <= len(s) <= _MAX_CHARS]


def _has(sentence: str, cues: tuple[str, ...]) -> bool:
    low = sentence.lower()
    return any(c in low for c in cues)


def _stance(sentence: str, cfg: ThemeDimension) -> str:
    up, down = _has(sentence, cfg.upside), _has(sentence, cfg.downside)
    return "mixed" if up and down else "upside" if up else "downside" if down else "none"


def _themes(ctx: DraftContext) -> list[_Theme]:
    """Themes that passages of at least ``min_companies`` companies mention, widest first."""
    passages = _passages(ctx)
    cfg = ctx.cfg.themes
    found: list[_Theme] = []
    for key, dim in cfg.dimensions.items():
        theme = _Theme(key, dim)
        for item in passages:
            for sentence in _sentences(item.text or ""):
                if _has(sentence, dim.cues) and item.entity_id:
                    theme.by_company.setdefault(item.entity_id, []).append(
                        _Hit(item, sentence, _stance(sentence, dim))
                    )
        if len(theme.by_company) >= cfg.min_companies:
            found.append(theme)
    found.sort(key=lambda t: (-len(t.by_company), -sum(len(v) for v in t.by_company.values())))
    return found[: cfg.max_themes]


def _best(hits: list[_Hit], count: int) -> list[_Hit]:
    """The best-sourced, newest sentences: a filing before a web page, then the later date."""
    ranked = sorted(
        hits,
        key=lambda h: (
            h.evidence.source.tier,
            -(h.evidence.as_of.toordinal() if h.evidence.as_of else 0),
        ),
    )
    out: list[_Hit] = []
    seen: set[str] = set()
    for hit in ranked:
        if hit.evidence.evidence_id not in seen:
            seen.add(hit.evidence.evidence_id)
            out.append(hit)
        if len(out) == count:
            break
    return out


def _quote(ctx: DraftContext, section: ReportSection, ticker: str, hit: _Hit) -> Statement:
    limit = ctx.cfg.themes.quote_max_chars
    text = hit.sentence if len(hit.sentence) <= limit else hit.sentence[: limit - 1].rstrip() + "…"
    source = hit.evidence.source.doc_type.value
    when = hit.evidence.as_of.date().isoformat() if hit.evidence.as_of else "undated"
    return ctx.book.state(
        section,
        ClaimKind.FACT,
        f'{ctx.name_of(ticker)} ({source}, {when}): "{text}"',
        evidence_ids=(hit.evidence.evidence_id,),
        entity_id=ticker,
    )


def _names(ctx: DraftContext, tickers: list[str]) -> str:
    names = [ctx.name_of(t) for t in tickers]
    return ", ".join(names[:-1]) + f" and {names[-1]}" if len(names) > 1 else names[0]


def _theme_blocks(ctx: DraftContext, section: ReportSection, kind: str) -> list[Block]:
    out: list[Block] = []
    cfg = ctx.cfg.themes
    for theme in (t for t in _themes(ctx) if t.cfg.kind == kind):
        picked = {
            ticker: _best(hits, cfg.quotes_per_company) for ticker, hits in theme.by_company.items()
        }
        evidence = tuple(h.evidence.evidence_id for hs in picked.values() for h in hs)
        lead = ctx.book.state(
            section,
            ClaimKind.INTERPRETATION,
            f"Stored passages for {_names(ctx, theme.companies)} each raise {theme.cfg.label} "
            f"as a cross-cutting {kind}.",
            evidence_ids=evidence,
            assumptions=(
                "a passage raises a theme when one of its sentences contains a configured cue",
                "the cues are a keyword match, not a reading of meaning (config/drafter.yaml)",
            ),
        )
        quotes = tuple(_quote(ctx, section, t, h) for t, hs in picked.items() for h in hs)
        out.append(ParagraphBlock(statements=(lead, *quotes), priority=2))
    return out


def themes_risks(ctx: DraftContext) -> list[Block]:
    """Risks that passages of several companies share."""
    return _theme_blocks(ctx, ReportSection.RISK_ASSESSMENT, "risk")


def themes_opportunities(ctx: DraftContext) -> list[Block]:
    """Opportunities that passages of several companies share."""
    return _theme_blocks(ctx, ReportSection.COMPETITIVE_POSITION, "opportunity")


def _leaning(hits: list[_Hit]) -> str:
    stances = {h.stance for h in hits if h.stance != "none"}
    if stances == {"upside"}:
        return "upside"
    if stances == {"downside"}:
        return "downside"
    return "mixed" if stances else "none"


def _matrix(ctx: DraftContext, themes: list[_Theme]) -> Block:
    rows = tuple(
        (
            t.cfg.label,
            t.cfg.kind,
            ", ".join(ctx.name_of(c) for c in t.companies),
            str(sum(len(h) for h in t.by_company.values())),
            "; ".join(f"{ctx.name_of(c)}: {_leaning(h)}" for c, h in sorted(t.by_company.items())),
        )
        for t in themes
    )
    cited = tuple(
        dict.fromkeys(
            h.evidence.evidence_id for t in themes for hs in t.by_company.values() for h in hs
        )
    )
    return TableBlock(
        title="Themes shared by at least two companies",
        columns=("Theme", "Kind", "Companies", "Passages", "Lean by company"),
        rows=rows,
        evidence_ids=ctx.citable(cited),
        note=(
            "A theme is listed when sentences of stored passages for at least two companies "
            "contain one of its configured cues; 'none' means no stance cue matched."
        ),
        priority=1,
    )


def _profile_only(ctx: DraftContext) -> list[Block]:
    """Name the companies memory held nothing but profile facts for: they support no theme."""
    held = _supplied(ctx)
    text_for = {p.entity_id for p in _passages(ctx)}
    bare = sorted({e.entity_id for e in held if e.entity_id and e.entity_id not in text_for})
    if not bare:
        return []
    ids = tuple(e.evidence_id for e in held if e.entity_id in bare)[:6]
    note = ctx.book.state(
        ReportSection.CROSS_SOURCE_FINDINGS,
        ClaimKind.UNCERTAINTY,
        f"Memory held only profile facts (headcount, headquarters, officers) for "
        f"{_names(ctx, bare)}, so they support no theme here; re-researching their filings "
        "would add them.",
        evidence_ids=ids,
        confidence=1.0,
    )
    return [ParagraphBlock(statements=(note,), priority=2)]


def themes_cross_source(ctx: DraftContext) -> list[Block]:
    """Where companies lean opposite ways on a theme, or a statement that none was found."""
    section = ReportSection.CROSS_SOURCE_FINDINGS
    themes = _themes(ctx)
    anchor = ctx.citable(tuple(p.evidence_id for p in _passages(ctx)[:1]))
    if not themes:
        return []
    blocks: list[Block] = [_matrix(ctx, themes)]
    diverged = False
    for theme in themes:
        sides = {t: _leaning(h) for t, h in theme.by_company.items()}
        up = sorted(t for t, s in sides.items() if s == "upside")
        down = sorted(t for t, s in sides.items() if s == "downside")
        if not up or not down:
            continue
        diverged = True
        picks = [_best(theme.by_company[t], 1)[0] for t in (*up, *down)]
        lead = ctx.book.state(
            section,
            ClaimKind.INTERPRETATION,
            f"On {theme.cfg.label}, stored passages for {_names(ctx, up)} lean toward the upside "
            f"while those for {_names(ctx, down)} lean toward the downside: the companies do not "
            "agree.",
            evidence_ids=tuple(p.evidence.evidence_id for p in picks),
            assumptions=("a lean is read from configured upside and downside cues",),
        )
        quotes = tuple(_quote(ctx, section, p.evidence.entity_id or "", p) for p in picks)
        blocks.append(ParagraphBlock(statements=(lead, *quotes), priority=2))
    if not diverged and anchor:
        note = ctx.book.state(
            section,
            ClaimKind.UNCERTAINTY,
            "No two companies leaned opposite ways on a shared theme under the configured stance "
            "cues; that does not show that they agree, only that these cues found no divergence.",
            evidence_ids=anchor,
            confidence=1.0,
        )
        blocks.append(ParagraphBlock(statements=(note,), priority=2))
    return [*blocks, *_profile_only(ctx)]


def _supplied(ctx: DraftContext) -> list[Evidence]:
    """Everything memory supplied about the companies in scope, profile facts included."""
    scope = _scope(ctx)
    return [
        e
        for e in ctx.live
        if e.source.tool == MEMORY_TOOL and e.entity_id in scope and e.evidence_id in ctx.citations
    ]


def themes_freshness(ctx: DraftContext) -> list[Block]:
    """What memory supplied for each company, how old it is, and what may be out of date."""
    passages = _supplied(ctx)
    if not passages:
        return []
    stale_days = ctx.cfg.themes.stale_days
    today = (
        ctx.now.date()
        if ctx.now is not None
        else max(p.source.retrieved_at for p in passages).date()
    )
    rows: list[tuple[str, ...]] = []
    for ticker in sorted({p.entity_id for p in passages if p.entity_id}):
        mine = [p for p in passages if p.entity_id == ticker]
        dates = sorted(p.as_of.date() for p in mine if p.as_of)
        old = sum(1 for d in dates if (today - d).days > stale_days)
        text_only = sum(1 for p in mine if not is_profile(p))
        rows.append(
            (
                ctx.name_of(ticker),
                f"{len(mine)} ({text_only} text)",
                ", ".join(sorted({p.source.doc_type.value for p in mine})),
                dates[-1].isoformat() if dates else "undated",
                dates[0].isoformat() if dates else "undated",
                str(old),
            )
        )
    return [
        TableBlock(
            title="What memory supplied, and how old it is",
            columns=(
                "Company",
                "Passages held",
                "Source types",
                "Newest source date",
                "Oldest source date",
                f"Older than {stale_days} days",
            ),
            rows=tuple(rows),
            evidence_ids=ctx.citable(tuple(p.evidence_id for p in passages)),
            note=(
                "Each passage keeps the source it was first taken from; a finding older than the "
                f"limit may be out of date and is counted in the last column. Age is measured to "
                f"{today.isoformat()}."
            ),
            priority=2,
        )
    ]


def themes_summary(ctx: DraftContext) -> list[Block]:
    """The executive summary: the themes several companies share, and what they were drawn from."""
    themes = _themes(ctx)
    if not themes:
        return []
    out: list[Block] = []
    for theme in themes[: ctx.cfg.summary.max_items]:
        picks = [_best(hits, 1)[0] for hits in theme.by_company.values()]
        text = (
            f"{theme.cfg.label[0].upper()}{theme.cfg.label[1:]} is a shared {theme.cfg.kind}: "
            f"stored passages for {_names(ctx, theme.companies)} each raise it."
        )
        out.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        ReportSection.EXECUTIVE_SUMMARY,
                        ClaimKind.INTERPRETATION,
                        text,
                        evidence_ids=tuple(p.evidence.evidence_id for p in picks),
                        assumptions=("a theme is a configured keyword match in a stored passage",),
                    ),
                ),
                priority=1,
            )
        )
    return [*out, *_profile_only(ctx)]


def themes_financial_gap(ctx: DraftContext) -> list[Block]:
    """Say what memory holds for the financial section: statements as filed text, no figures."""
    held = [p for p in _passages(ctx) if p.source.doc_type.value in {"10-K", "10-Q"}]
    if not held:
        return []
    note = ctx.book.state(
        ReportSection.FINANCIAL_ANALYSIS,
        ClaimKind.UNCERTAINTY,
        "Memory holds the companies' filings as text, not as structured figures, so no financial "
        "measure is compared across companies here; the figures would come from the financial "
        "data tool.",
        evidence_ids=tuple(p.evidence_id for p in held[:3]),
        confidence=1.0,
    )
    return [ParagraphBlock(statements=(note,), priority=2)]
