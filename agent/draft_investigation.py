"""Sections of a contradiction investigation: premise tests, conflict log, open questions (P46).

Challenge 5 hands the system a premise ("news says the company is struggling, the statements
show growth"). It must not assume the premise, so this module tests both halves:

* **premise 1** (strong growth): the latest year-over-year growth the calculation engine computed
  for each configured measure; the verdict is read from the signs of those records;
* **premise 2** (struggling): each retrieved news sentence that matches a configured dimension
  (stock price, valuation, customers, sentiment, legal) becomes a *claim*. A claim about operating
  results is tested against the growth records; a claim about price, valuation or sentiment is a
  market view the filings neither support nor refute, so it is logged with its cause class and
  resolution rule;
* the **conflict log** that results, and what the run could not settle, stated as UNCERTAINTY.

The log is built by :func:`build_log` from records alone so it can also be exported as JSON.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from agent.draft_context import DraftContext
from agent.draft_format import quantity_text
from agent.draft_inquiry_log import (
    LogEntry,
    build_log,
    growth_by_key,
    inputs_of,
    latest_growth,
    positive,
)
from ara.models.enums import ClaimKind, EvidenceKind, ReportSection
from ara.models.report_blocks import Block, ParagraphBlock, Statement, TableBlock
from ara.models.synthesis import CalcRecord
from tools.sentiment_scorers import label_for

__all__ = [
    "investigation_conflicts",
    "investigation_growth",
    "investigation_ledger",
    "investigation_summary",
]


def _para(*statements: Statement) -> ParagraphBlock:
    return ParagraphBlock(statements=statements, priority=2)


def _growth_rows(ctx: DraftContext) -> list[tuple[str, str, CalcRecord]]:
    rows = latest_growth(growth_by_key(ctx.calcs, ctx.by_id), ctx.cfg.investigation.growth_metrics)
    return [r for r in rows if ctx.citable(inputs_of(r[2]))]


def _pct(ctx: DraftContext, calc: CalcRecord) -> str:
    text = quantity_text(calc.result, percent_places=ctx.cfg.summary.percent_places)
    return f"+{text}" if positive(calc) else text


def _cite(
    ctx: DraftContext, calcs: Iterable[CalcRecord]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    held = list(calcs)
    evidence = ctx.citable(tuple(dict.fromkeys(i for c in held for i in inputs_of(c))))
    return evidence, tuple(c.calc_id for c in held)


@dataclass(frozen=True, slots=True)
class _Tone:
    """The scored coverage of the run: how many articles were positive, neutral and negative."""

    evidence: tuple[str, ...]
    mean: float
    positive: int
    neutral: int
    negative: int

    @property
    def n(self) -> int:
        return len(self.evidence)


def _tone(ctx: DraftContext) -> _Tone | None:
    """Return the tone of the run's scored news, or None when no article was scored."""
    rows = [
        (e.evidence_id, float(e.quantity.value))
        for e in ctx.live
        if e.kind is EvidenceKind.SENTIMENT and e.quantity is not None
    ]
    if not rows:
        return None
    labels = [label_for(v) for _, v in rows]
    return _Tone(
        evidence=tuple(i for i, _ in rows),
        mean=sum(v for _, v in rows) / len(rows),
        positive=labels.count("positive"),
        neutral=labels.count("neutral"),
        negative=labels.count("negative"),
    )


def _tone_verdict(ctx: DraftContext, tone: _Tone) -> str:
    """Say whether the coverage tone supports 'the news says the company is struggling'."""
    share = tone.negative / tone.n
    if share >= ctx.cfg.investigation.negative_share_supported:
        return "supported by the tone of the retrieved coverage"
    if tone.negative == 0:
        return "not supported by the tone of the retrieved coverage: no article scored negative"
    return "only partly supported by the tone of the retrieved coverage"


def _tone_blocks(ctx: DraftContext) -> list[Block]:
    """The coverage-tone test of premise 2: counts, mean and a verdict."""
    tone = _tone(ctx)
    if tone is None:
        return []
    cited = ctx.citable(tone.evidence)
    if not cited:
        return []
    table = TableBlock(
        title="Premise 2 - tone of the retrieved coverage (news sentiment scores)",
        columns=("Scored articles", "Mean score", "Positive", "Neutral", "Negative"),
        rows=(
            (
                str(tone.n),
                f"{tone.mean:+.2f}",
                str(tone.positive),
                str(tone.neutral),
                str(tone.negative),
            ),
        ),
        evidence_ids=cited,
        note="Scores run from -1 to +1; a score within 0.05 of zero is labelled neutral.",
        priority=2,
    )
    text = (
        f"Premise 2 is {_tone_verdict(ctx, tone)}: of {tone.n} scored articles, "
        f"{tone.positive} were "
        f"positive, {tone.neutral} neutral and {tone.negative} negative."
    )
    verdict = ctx.book.state(
        ReportSection.KEY_DEVELOPMENTS,
        ClaimKind.INTERPRETATION,
        text,
        evidence_ids=cited,
        assumptions=("a score is a model's reading of the article, not a measured fact",),
    )
    return [table, _para(verdict)]


def _log(ctx: DraftContext) -> list[LogEntry]:
    return build_log(ctx.live, ctx.calcs, ctx.by_id, ctx.cfg)


def investigation_growth(ctx: DraftContext) -> list[Block]:
    """Premise 1: the growth the filings show, from engine records, with a verdict."""
    rows = _growth_rows(ctx)
    if not rows:
        return []
    evidence, calc_ids = _cite(ctx, (r[2] for r in rows))
    table = TableBlock(
        title="Premise 1 - the financial statements show strong growth",
        columns=("Measure", "Fiscal year", "Year-over-year growth", "Calculation"),
        rows=tuple((m, label, _pct(ctx, c), c.calc_id) for m, label, c in rows),
        evidence_ids=evidence,
        calc_ids=calc_ids,
        note="Each rate was computed by the calculation engine from two filed annual figures.",
        priority=2,
    )
    grew = sum(1 for r in rows if positive(r[2]))
    if grew == len(rows):
        text = (
            f"Premise 1 holds on the filings: all {grew} tested measures grew in their latest year."
        )
    elif grew:
        text = f"Premise 1 holds in part: {grew} of {len(rows)} measures grew in the latest year."
    else:
        text = (
            "Premise 1 does not hold: none of the tested measures grew in its latest fiscal year."
        )
    verdict = ctx.book.state(
        ReportSection.FINANCIAL_ANALYSIS,
        ClaimKind.INTERPRETATION,
        text,
        evidence_ids=evidence,
        calc_ids=calc_ids,
        assumptions=(
            "growth is year over year on annual figures",
            "only the measures listed were tested",
        ),
    )
    return [table, _para(verdict)]


def investigation_ledger(ctx: DraftContext) -> list[Block]:
    """Premise 2: the claims ledger of what the news says, each claim tested or classified."""
    log = _log(ctx)
    section = ReportSection.KEY_DEVELOPMENTS
    cited = ctx.citable(tuple(dict.fromkeys(e.evidence_id for e in log)))
    if not log:
        anchor = ctx.citable(tuple(e.evidence_id for e in ctx.live[:1]))
        if not anchor:
            return []
        text = (
            "No retrieved news sentence stated a struggle (price, valuation, customers, sentiment, "
            "legal), so no claim could be tested; the claim is not treated as true."
        )
        return [
            *_tone_blocks(ctx),
            _para(
                ctx.book.state(
                    section, ClaimKind.UNCERTAINTY, text, evidence_ids=anchor, confidence=1.0
                )
            ),
        ]
    table = TableBlock(
        title="Premise 2 - news says the company is struggling: claims ledger",
        columns=(
            "Claim",
            "Dimension",
            "What the source says",
            "Source, date, tier",
            "Test",
            "Verdict",
        ),
        rows=tuple(
            (
                e.entry_id,
                e.dimension.replace("_", " "),
                e.claim,
                f"{e.source}, {e.date}, tier {e.tier}",
                "against the filings" if e.test == "operating" else "not testable from filings",
                e.verdict,
            )
            for e in log
        ),
        evidence_ids=cited,
        note="Press claims are quoted, never restated as fact. Tier 5 is an unvetted page.",
        priority=2,
    )
    market = sum(1 for e in log if e.test == "market")
    operating = [e for e in log if e.test == "operating"]
    supported = sum(1 for e in operating if e.verdict.startswith("supported"))
    text = (
        f"Of {len(log)} struggle claims found in the news, {market} concern price, valuation, "
        f"sentiment or legal matters (not testable from filings) and {len(operating)} concern "
        f"operating results ({supported} supported by the filings)."
    )
    verdict = ctx.book.state(
        section,
        ClaimKind.INTERPRETATION,
        text,
        evidence_ids=cited,
        assumptions=(
            "a claim is a sentence containing a configured cue",
            "the cues are listed in config/drafter.yaml",
        ),
    )
    return [table, _para(verdict), *_tone_blocks(ctx)]


def investigation_conflicts(ctx: DraftContext) -> list[Block]:
    """The conflict log with cause and resolution, the detector's finding, and what stays open."""
    section = ReportSection.CROSS_SOURCE_FINDINGS
    log = _log(ctx)
    blocks: list[Block] = []
    if log:
        blocks.append(
            TableBlock(
                title="Conflict log: the news claim against the filings",
                columns=("Claim", "Cause class", "Resolution rule", "Disclosure"),
                rows=tuple((e.entry_id, e.cause.replace("_", " "), e.rule, e.verdict) for e in log),
                evidence_ids=ctx.citable(tuple(dict.fromkeys(e.evidence_id for e in log))),
                note="Nothing was averaged or discarded; each row says what each side describes.",
                priority=2,
            )
        )
    notes: list[str] = []
    if ctx.bundle is None or not ctx.bundle.conflicts:
        notes.append(
            "The conflict detector found no quantitative conflict between sources. The "
            "contradiction "
            "here is between a market view and reported results, so it is logged as claim-level "
            "divergence above, not as a data conflict."
        )
    if any(e.test == "market" for e in log):
        notes.append(
            "Open: whether the market view is right cannot be settled from filings. Price, "
            "valuation "
            "and sentiment claims stay unresolved and are not predictions."
        )
    if any(e.tier > 2 for e in log):
        notes.append(
            "Open: the press claims above rest on tier 5 pages, not corroborated by a primary "
            "source."
        )
    if not any(e.source.tool == "earnings_transcript" for e in ctx.evidence):
        notes.append(
            "Open: no earnings-call content was retrieved, so management's own explanation of the "
            "gap between the narrative and the results was not tested."
        )
    if not any(e.source.tool == "news_sentiment" for e in ctx.live):
        notes.append(
            "Open: no sentiment score was retrieved in this run, so the sentiment-versus-fact "
            "divergence could not be measured."
        )
    anchor = ctx.citable(tuple(e.evidence_id for e in ctx.live[:1]))
    if anchor:
        blocks.extend(
            _para(
                ctx.book.state(
                    section, ClaimKind.UNCERTAINTY, n, evidence_ids=anchor, confidence=1.0
                )
            )
            for n in notes
        )
    return blocks


def investigation_summary(ctx: DraftContext) -> list[Block]:
    """The headline verdict on each premise, for the executive summary."""
    section = ReportSection.EXECUTIVE_SUMMARY
    rows = _growth_rows(ctx)
    log = _log(ctx)
    statements: list[Statement] = []
    if rows:
        evidence, calc_ids = _cite(ctx, (r[2] for r in rows))
        grew = sum(1 for r in rows if positive(r[2]))
        statements.append(
            ctx.book.state(
                section,
                ClaimKind.INTERPRETATION,
                f"The filings show growth: {grew} of {len(rows)} measures grew in the latest "
                "fiscal year.",
                evidence_ids=evidence,
                calc_ids=calc_ids,
            )
        )
    tone = _tone(ctx)
    if tone is not None and ctx.citable(tone.evidence):
        statements.append(
            ctx.book.state(
                section,
                ClaimKind.INTERPRETATION,
                f"The claim that the news says the company is struggling is "
                f"{_tone_verdict(ctx, tone)} "
                f"({tone.negative} of {tone.n} scored articles negative).",
                evidence_ids=ctx.citable(tone.evidence),
            )
        )
    if log:
        market = sum(1 for e in log if e.test == "market")
        statements.append(
            ctx.book.state(
                section,
                ClaimKind.INTERPRETATION,
                "The news claims of struggle are mostly about price, valuation, sentiment or legal "
                f"matters ({market} of {len(log)}), which the filings neither support nor refute. "
                "The two views describe different things.",
                evidence_ids=ctx.citable(tuple(dict.fromkeys(e.evidence_id for e in log))),
            )
        )
    return [_para(s) for s in statements]
