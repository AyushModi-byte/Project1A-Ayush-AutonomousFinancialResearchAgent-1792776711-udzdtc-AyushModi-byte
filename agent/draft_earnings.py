"""Sections of an earnings analysis: quarter, consensus, guidance, management words (P43).

An earnings request is about the latest reported *quarter*, not the last three fiscal years. This
module writes four things, each only from recorded evidence:

* the **quarter table**: the latest quarter the evidence holds against the same quarter a year
  earlier, with the calculation engine's year-over-year growth;
* the **consensus** the press reported for that quarter, *quoted* - never parsed into a number,
  because a search snippet states no reporting period (``synthesis/normalize/extract_web.py``) and a
  beat or miss computed from it could not be tied to the quarter. With no such coverage the report
  says that no consensus was found and that no beat or miss is stated;
* **guidance**: sentences of the release, filing or call that give an outlook, else a stated gap;
* **management's words**: sentences attributed to a named officer, from the call transcript when it
  was retrieved and from the release when it stood in for the call (and the report says so).
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from agent.draft_context import DraftContext
from agent.draft_facts import growth_calcs
from agent.draft_format import cut_sentences, humanize, quantity_text, sentence_case
from ara.figures import split_sentences
from ara.models.enums import ClaimKind, DocType, EvidenceKind, ReportSection
from ara.models.evidence import Evidence
from ara.models.report_blocks import Block, ParagraphBlock, Statement, TableBlock

__all__ = ["call_and_guidance", "quarter_blocks"]

_QUARTER = re.compile(r"^FY(\d{4})Q([1-4])$")
_MONEY = re.compile(r"\$\s?\d")
_UNAVAILABLE = "n/a"
_QUOTES = str.maketrans("", "", '“”"')
_PRESS = frozenset({DocType.WEB_PAGE, DocType.NEWS_ARTICLE})
_COMPANY_VOICE = frozenset(
    {DocType.EARNINGS_RELEASE, DocType.EARNINGS_TRANSCRIPT, DocType.FILING_8K, DocType.FILING_10Q}
)


def _quarterly(ctx: DraftContext) -> dict[tuple[str, str], dict[str, Evidence]]:
    """Return the figure to show for each (entity, metric) and quarterly fiscal label."""
    held: dict[tuple[str, str, str], list[Evidence]] = {}
    for e in ctx.live:
        if (
            e.kind is EvidenceKind.NUMERIC
            and e.entity_id
            and e.metric
            and e.period is not None
            and _QUARTER.match(e.period.fiscal_label)
        ):
            held.setdefault((e.entity_id, e.metric, e.period.fiscal_label), []).append(e)
    out: dict[tuple[str, str], dict[str, Evidence]] = {}
    for (entity, metric, label), items in held.items():
        best = min(items, key=lambda i: (i.source.tier, -i.extraction_confidence, i.evidence_id))
        out.setdefault((entity, metric), {})[label] = best
    return out


def _latest(figures: dict[tuple[str, str], dict[str, Evidence]], entity: str) -> Evidence | None:
    """Return a record of the newest quarter held for ``entity`` (by period end)."""
    items = [
        e
        for (ent, _), held in figures.items()
        if ent == entity
        for e in held.values()
        if e.period is not None
    ]
    return max(items, key=lambda e: e.period.end if e.period else date.min, default=None)


def _prior_label(label: str) -> str:
    match = _QUARTER.match(label)
    assert match is not None  # noqa: S101 - callers pass a matched label
    return f"FY{int(match.group(1)) - 1}Q{match.group(2)}"


def _markers(label: str, end: date) -> tuple[str, ...]:
    """Ways press text names a quarter: "June 2026", "Q3 2026", "Q3 FY2026", "FY2026 Q3"."""
    match = _QUARTER.match(label)
    assert match is not None  # noqa: S101 - callers pass a matched label
    year, q = match.groups()
    return (f"{end:%B %Y}", f"Q{q} {year}", f"Q{q} FY{year}", f"FY{year} Q{q}")


def _plain(sentence: str) -> str:
    """Drop the quotation marks inside a sentence so the report adds exactly one pair."""
    return " ".join(sentence.translate(_QUOTES).split())


def _sentence_with(text: str, cues: tuple[str, ...], need_money: bool) -> str | None:
    for sentence in split_sentences(text):
        low = sentence.lower()
        if any(c.lower() in low for c in cues) and (not need_money or _MONEY.search(sentence)):
            return sentence
    return None


def _quarter_table(ctx: DraftContext, entity: str, label: str, end: date) -> TableBlock | None:
    figures = _quarterly(ctx)
    growth = growth_calcs(ctx)
    prior = _prior_label(label)
    places = ctx.cfg.summary.percent_places
    rows: list[tuple[str, ...]] = []
    evidence: list[str] = []
    calcs: list[str] = []
    for metric in ctx.cfg.financial.headline_metrics:
        held = figures.get((entity, metric), {})
        cur, old = held.get(label), held.get(prior)
        if cur is None or cur.quantity is None:
            continue
        evidence.append(cur.evidence_id)
        cells = [sentence_case(humanize(metric, ctx.labels)), quantity_text(cur.quantity)]
        if old is not None and old.quantity is not None:
            evidence.append(old.evidence_id)
            cells.append(quantity_text(old.quantity))
        else:
            cells.append(_UNAVAILABLE)
        rate = growth.get((entity, metric, label))
        if rate is None:
            cells.append(_UNAVAILABLE)
        else:
            text = quantity_text(rate.result, percent_places=places)
            cells.append(f"+{text}" if rate.result.value > 0 else text)
            calcs.append(rate.calc_id)
        rows.append(tuple(cells))
    if not rows:
        return None
    return TableBlock(
        title=f"{ctx.name_of(entity)}: latest quarter ({label}, ended {end}) against {prior}",
        columns=("Metric", label, prior, "Year over year"),
        rows=tuple(rows),
        evidence_ids=tuple(dict.fromkeys(evidence)),
        calc_ids=tuple(dict.fromkeys(calcs)),
        note=(
            "Quarters are labelled in the company's own fiscal calendar. Growth is the "
            "calculation engine's; 'n/a' means the retrieved data holds no value."
        ),
        priority=1,
    )


def _consensus(ctx: DraftContext, entity: str, label: str, ended: date) -> list[Statement]:
    cfg = ctx.cfg.earnings
    section = ReportSection.FINANCIAL_ANALYSIS
    found: list[tuple[Evidence, str]] = []
    for e in ctx.live:
        if e.entity_id != entity or e.source.doc_type not in _PRESS or not e.text:
            continue
        when = e.as_of.date() if e.as_of else e.source.as_of
        window = timedelta(days=cfg.consensus_window_days)
        dated = when is not None and ended <= when <= ended + window
        # A page with no publication date carries its retrieval date, so the date alone would
        # discard coverage that names the quarter itself.
        named = any(m in e.text for m in _markers(label, ended))
        if not (dated or named):
            continue
        sentence = _sentence_with(e.text, cfg.consensus_cues, need_money=True)
        if sentence is not None:
            found.append((e, sentence))
    found.sort(key=lambda p: (p[0].source.tier, p[0].evidence_id))
    out: list[Statement] = []
    for e, sentence in found[: cfg.max_quotes]:
        quote = cut_sentences(_plain(sentence), cfg.quote_max_chars)
        out.append(
            ctx.book.state(
                section,
                ClaimKind.FACT,
                f"Consensus as the press reported it for {label} ({e.source.doc_type.value}, "
                f"tier {e.source.tier}, {e.as_of.date() if e.as_of else e.source.as_of}): "
                f"“{quote}”",
                evidence_ids=(e.evidence_id,),
                entity_id=entity,
            )
        )
    if out:
        out.append(
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                "The consensus figures are quoted from press coverage, not from a licensed "
                "estimates feed, and are not parsed into numbers, so this report states no "
                "beat or miss percentage of its own.",
                confidence=1.0,
            )
        )
    else:
        out.append(
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                f"No consensus estimate for {label} was found in a free source (analyst "
                "estimate feeds are paid), so no beat or miss against consensus is stated.",
                confidence=1.0,
            )
        )
    return out


def quarter_blocks(ctx: DraftContext) -> list[Block]:
    """Return the latest-quarter table and the consensus statements, per entity."""
    figures = _quarterly(ctx)
    blocks: list[Block] = []
    for entity in sorted({ent for ent, _ in figures})[:2]:
        newest = _latest(figures, entity)
        if newest is None or newest.period is None:
            continue
        label = newest.period.fiscal_label
        table = _quarter_table(ctx, entity, label, newest.period.end)
        if table is None:
            continue
        blocks.append(table)
        blocks.append(
            ParagraphBlock(
                statements=tuple(_consensus(ctx, entity, label, newest.period.end)), priority=1
            )
        )
    if not blocks:
        blocks.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        ReportSection.FINANCIAL_ANALYSIS,
                        ClaimKind.UNCERTAINTY,
                        "No quarterly figures for the latest reported quarter were retrieved, so "
                        "this report cannot compare that quarter with consensus or with the "
                        "year before; the annual figures below are the most recent held.",
                        confidence=1.0,
                    ),
                ),
                priority=1,
            )
        )
    return blocks


def _company_quotes(ctx: DraftContext, cues: tuple[str, ...], need_cue: bool) -> list[Statement]:
    cfg = ctx.cfg.earnings
    found: list[tuple[Evidence, str]] = []
    for e in sorted(ctx.live, key=lambda i: (i.source.tier, i.evidence_id)):
        if e.source.doc_type not in _COMPANY_VOICE or not e.text:
            continue
        for sentence in split_sentences(e.text):
            low = sentence.lower()
            if any(b.lower() in low for b in cfg.boilerplate):
                continue
            if need_cue and not any(c.lower() in low for c in cues):
                continue
            if not need_cue and cfg.commentary_cue not in sentence:
                continue
            found.append((e, sentence))
    seen: set[str] = set()
    out: list[Statement] = []
    for e, sentence in found:
        if sentence in seen or len(out) >= cfg.max_quotes:
            continue
        seen.add(sentence)
        quote = cut_sentences(_plain(sentence), cfg.quote_max_chars)
        out.append(
            ctx.book.state(
                ReportSection.KEY_DEVELOPMENTS,
                ClaimKind.FACT,
                f"{e.source.doc_type.value.replace('_', ' ').capitalize()} "
                f"(as of {e.as_of.date() if e.as_of else e.source.as_of}): “{quote}”",
                evidence_ids=(e.evidence_id,),
                entity_id=e.entity_id,
            )
        )
    return out


def call_and_guidance(ctx: DraftContext) -> list[Block]:
    """Return guidance and management-commentary statements, with their gaps disclosed."""
    cfg = ctx.cfg.earnings
    section = ReportSection.KEY_DEVELOPMENTS
    blocks: list[Block] = []
    guidance = _company_quotes(ctx, cfg.guidance_cues, need_cue=True)
    if not guidance:
        guidance = [
            ctx.book.state(
                section,
                ClaimKind.UNCERTAINTY,
                "No forward guidance appears in the release, filing or call text retrieved; "
                "where a company gives guidance it is usually on the call, and none is stated "
                "here.",
                confidence=1.0,
            )
        ]
    blocks.append(ParagraphBlock(statements=tuple(guidance), priority=1))
    transcript = any(e.source.doc_type is DocType.EARNINGS_TRANSCRIPT for e in ctx.live)
    said = _company_quotes(ctx, (), need_cue=False)
    if said:
        blocks.append(ParagraphBlock(statements=tuple(said), priority=2))
    if not transcript:
        blocks.append(
            ParagraphBlock(
                statements=(
                    ctx.book.state(
                        section,
                        ClaimKind.UNCERTAINTY,
                        "The earnings-call transcript was not retrieved (transcripts are behind "
                        "a paid endpoint), so these takeaways come from the company's own "
                        "release and filing, not from the call or its question-and-answer "
                        "session.",
                        confidence=1.0,
                    ),
                ),
                priority=1,
            )
        )
    return blocks
