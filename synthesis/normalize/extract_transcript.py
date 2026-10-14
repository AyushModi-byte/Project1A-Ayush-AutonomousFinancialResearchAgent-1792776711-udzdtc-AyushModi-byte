"""Extractor for ``earnings_transcript`` (T03): call text, guidance and prose figures (P27).

An earnings call is the one tool output that is mostly *words*, so it exercises the text path of
PRD §32 in full:

* every transcript chunk becomes a textual record quoted verbatim, with its offsets in the document;
* every guidance sentence the tool found becomes a textual record tagged ``scope="guidance"``, dated
  the day of the call (a statement of intent is a point in time, not a result for a period);
* every **figure** found in the prose (by rules here, and by an optional language model in the
  normalizer) becomes numeric evidence - but only when its sentence ties it to the reporting
  period. "In the quarter, revenue was $94.9 billion" belongs to the call's quarter; "we expect
  revenue of $100 billion" is guidance, not a result, and stays text; a figure with no period cue
  stays in the chunk's text and is counted as ``no_period``, never attributed to a period by guess.

**Rights.** The tool says what may be kept (:class:`~tools.transcript_models.RightsNotice`). When it
forbids storing full text, chunk records carry only the permitted number of words from the start of
the chunk; the offsets still index the source.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError

from ara.models.enums import DocType, EvidenceKind, FiscalConvention
from ara.models.primitives import Period, Provenance
from synthesis.normalize.common import (
    ExtractContext,
    entity_for,
    fingerprint,
    midnight,
    numeric_draft,
    tiered_source,
)
from synthesis.normalize.models import Draft, ExtractResult, FigureJob
from synthesis.normalize.spans import FigureCandidate, FigureSkips, find_figures, passages
from synthesis.normalize.unit import find_amounts

__all__ = ["draft_from_candidate", "extract_transcript"]

_MIN_WORDS = 1


class _View(BaseModel):
    model_config = ConfigDict(extra="ignore")


class _FiscalPeriod(_View):
    label: str
    start: date
    end: date
    convention: str


class _Rights(_View):
    store_full_text: bool = True
    max_quote_words: int | None = None


class _Chunk(_View):
    chunk_id: str
    kind: str
    text: str
    char_span: tuple[int, int]
    document: int = 0


class _Guidance(_View):
    statement_id: str
    text: str
    char_span: tuple[int, int]
    metric_hint: str | None = None
    document: int = 0


class _Data(_View):
    ticker: str
    fiscal_period: _FiscalPeriod
    is_transcript: bool
    document_urls: list[str] = []
    call_date: date | None = None
    rights: _Rights = _Rights()
    chunks: list[_Chunk] = []
    guidance: list[_Guidance] = []
    retrieved_at: datetime


def _period(info: _FiscalPeriod) -> Period | None:
    try:
        convention = FiscalConvention(info.convention)
    except ValueError:
        convention = FiscalConvention.OTHER
    try:
        return Period(
            start=info.start,
            end=info.end,
            fiscal_label=info.label,
            convention=convention,
            convention_note=(
                f"convention {info.convention!r} reported by the transcript tool"
                if convention is FiscalConvention.OTHER
                else None
            ),
        )
    except ValueError:
        return None


def _annual_of(quarter: Period) -> Period | None:
    """The fiscal year a Q4 period closes, or None for any other quarter."""
    if not quarter.fiscal_label.endswith("Q4"):
        return None
    try:
        start = quarter.end.replace(year=quarter.end.year - 1) + timedelta(days=1)
        return Period(
            start=start,
            end=quarter.end,
            fiscal_label=quarter.fiscal_label[:-2],
            convention=quarter.convention,
            convention_note=quarter.convention_note,
        )
    except ValueError:
        return None


def _clip_words(text: str, limit: int | None) -> str:
    if limit is None:
        return text
    words = text.split()
    if len(words) <= limit:
        return text
    kept, count = 0, 0
    for part in text.split(" "):
        kept += len(part) + 1
        count += bool(part.strip())
        if count >= limit:
            break
    return text[: max(kept - 1, 0)]


def extract_transcript(ctx: ExtractContext, data: dict[str, Any], out: ExtractResult) -> None:
    """Turn a T03 result into chunk, guidance and figure evidence."""
    try:
        view = _Data.model_validate(data)
    except ValidationError as exc:
        out.reject("malformed", f"earnings_transcript payload unreadable: {exc.errors()[0]['msg']}")
        return
    entity = entity_for(ctx, view.ticker, out)
    if entity is None:
        out.reject("no_entity", "the result names no company")
        return
    if not view.document_urls:
        out.reject("malformed", "no document url to cite", len(view.chunks) + len(view.guidance))
        return
    doc_type = DocType.EARNINGS_TRANSCRIPT if view.is_transcript else DocType.EARNINGS_RELEASE
    period = _period(view.fiscal_period)
    call_day = view.call_date
    as_of = midnight(call_day) if call_day else None
    base = tiered_source(
        ctx,
        out,
        doc_type=doc_type,
        declared_tier=None,
        retrieved_at=view.retrieved_at,
        url=view.document_urls[0],
        as_of=call_day or view.fiscal_period.end,
    )
    limit = ctx.config.text.max_text_evidence_per_call
    cap = view.rights.max_quote_words if not view.rights.store_full_text else None
    skips = FigureSkips({})
    for chunk in view.chunks[:limit]:
        _chunk(ctx, entity, period, as_of, base, chunk, cap, out)
        _figures(ctx, entity, period, as_of, base, chunk, skips, out)
    if len(view.chunks) > limit:
        out.reject("limit", "chunks beyond the per-call limit", len(view.chunks) - limit)
    for statement in view.guidance[:limit]:
        _guidance(ctx, entity, as_of, view, base, statement, out)
    for code, count in sorted(skips.counts.items()):
        out.reject(code, f"{count} figure(s) in the call text were not emitted", count)


def _chunk(
    ctx: ExtractContext,
    entity: str,
    period: Period | None,
    as_of: datetime | None,
    base: Provenance,
    chunk: _Chunk,
    cap: int | None,
    out: ExtractResult,
) -> None:
    lead = len(chunk.text) - len(chunk.text.lstrip())
    text = _clip_words(chunk.text.strip(), cap)
    if len(text.split()) < _MIN_WORDS:
        out.reject("no_text", f"chunk {chunk.chunk_id} is empty")
        return
    start = chunk.char_span[0] + lead
    snippet = text[: ctx.config.text.snippet_max_chars].rstrip()
    out.drafts.append(
        Draft(
            key=fingerprint(
                "call-chunk", entity, base.url, chunk.document, chunk.chunk_id, start, snippet[:120]
            ),
            kind=EvidenceKind.TEXTUAL,
            entity_id=entity,
            text=text[:8000],
            period=period,
            as_of=as_of,
            source=base.model_copy(
                update={"snippet": snippet, "char_span": (start, start + len(snippet))}
            ),
            extraction_confidence=ctx.config.confidence.verbatim_text,
        )
    )


def _guidance(
    ctx: ExtractContext,
    entity: str,
    as_of: datetime | None,
    view: _Data,
    base: Provenance,
    statement: _Guidance,
    out: ExtractResult,
) -> None:
    metric = None
    if statement.metric_hint:
        lookup = ctx.metrics.resolve(statement.metric_hint)
        metric = lookup.metric.name if lookup.metric else None
    stripped = statement.text.lstrip()
    snippet = stripped[: ctx.config.text.snippet_max_chars].rstrip()
    start = statement.char_span[0] + (len(statement.text) - len(stripped))
    out.drafts.append(
        Draft(
            key=fingerprint(
                "guidance", entity, base.url, statement.document, statement.statement_id, start
            ),
            kind=EvidenceKind.TEXTUAL,
            entity_id=entity,
            metric=metric,
            text=statement.text[:8000],
            as_of=as_of or midnight(view.fiscal_period.end),
            source=base.model_copy(
                update={"snippet": snippet, "char_span": (start, start + len(snippet))}
            ),
            extraction_confidence=ctx.config.confidence.verbatim_text,
            scope="guidance",
        )
    )


def _figures(
    ctx: ExtractContext,
    entity: str,
    period: Period | None,
    as_of: datetime | None,
    base: Provenance,
    chunk: _Chunk,
    skips: FigureSkips,
    out: ExtractResult,
) -> None:
    """Rule-found figures in a chunk, and the chunk as a job for the optional model pass."""
    found = find_figures(
        chunk.text,
        offset=chunk.char_span[0],
        registry=ctx.metrics,
        config=ctx.config,
        own_names=ctx.entities.names_of(entity),
        skips=skips,
    )
    for candidate in found:
        draft = draft_from_candidate(
            ctx, candidate, entity=entity, call_period=period, base=base, skips=skips
        )
        if draft is not None:
            out.drafts.append(draft)
            out.rule_figures += 1
    for lo, hi in passages(chunk.text, ctx.config.text.llm_chunk_max_chars):
        passage = chunk.text[lo:hi]
        if find_amounts(passage):  # only text that states a figure is worth a model call
            out.jobs.append(
                FigureJob(passage, chunk.char_span[0] + lo, entity, period, as_of, base)
            )


def draft_from_candidate(
    ctx: ExtractContext,
    candidate: FigureCandidate,
    *,
    entity: str,
    call_period: Period | None,
    base: Provenance,
    skips: FigureSkips,
) -> Draft | None:
    """Make numeric evidence of a figure found in prose, or None when its period is not certain.

    A forward-looking figure is guidance, not a result. A figure whose sentence names the quarter
    belongs to the call's quarter; one that names the year belongs to the fiscal year only when the
    call is for its fourth quarter (otherwise "for the year" may be a forecast or a year-to-date
    total). Everything else is counted as ``no_period`` and stays in the chunk's text.
    """
    if candidate.forward_looking:
        skips.add("no_period")
        return None
    period = None
    if call_period is not None:
        if candidate.period_cue == "quarter" and call_period.is_quarter:
            period = call_period
        elif candidate.period_cue == "annual":
            period = _annual_of(call_period)
    if period is None:
        skips.add("no_period")
        return None
    llm = candidate.method == "llm"
    confidence = (
        ctx.config.confidence.llm_figure
        if candidate.method == "llm"
        else ctx.config.confidence.rule_figure
    )
    source = base.model_copy(
        update={"snippet": candidate.snippet, "char_span": (candidate.start, candidate.end)}
    )
    return numeric_draft(
        ctx,
        entity=entity,
        metric=candidate.metric,
        quantity=candidate.quantity,
        period=period,
        source=source,
        confidence=confidence,
        gaap_basis=candidate.gaap_basis,
        origin=f"call:{base.url}",
        note=f"read from the call text by {'a language model' if llm else 'rules'}",
        text_derived=True,
    )
