"""Structure-aware chunkers, one per source type (PRD §28 [REQ]; Blueprint §7).

A chunk is what gets embedded, so *where* it starts and ends decides what a query can find.
Cutting a
10-K every N characters splits a risk factor from its own heading and a transcript answer from its
question; these chunkers cut where the source's own structure says to:

* **SEC filings** - one chunk per Item section, and one per risk factor inside Item 1A (T01 already
  delimits them; :func:`chunk_sec` keeps those boundaries and only splits a passage too long for the
  embedding window).
* **Earnings transcripts** - one chunk per prepared-remarks turn and one per *Q&A pair*, so a
  question is never separated from its answer (:func:`chunk_transcript`).
* **News** - paragraph chunks, each prefixed with the headline and the first paragraph, so a
  paragraph deep in an article still says which story it belongs to (:func:`chunk_news`).
* **Financial statements** - *not chunked for embedding at all*: one structured JSON record per
  statement period, retrieved by metadata (:func:`statement_records`).

Every chunk starts with a one-line **context header** (``MSFT 10-K FY2025 | Item 1A |
Cybersecurity``)
so the embedding carries the company, document and section, and a ``chunk_key`` that is stable
across filings so a restated passage can supersede its predecessor (:mod:`memory.write_policy`).

The inputs are structural :class:`~typing.Protocol` types, so ``tools``' real result models
(``TextChunk``, ``TranscriptChunk``, ``DataPoint``) satisfy them without ``memory`` importing
``tools`` (the layers are siblings, Blueprint §13).
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from memory.policy import ChunkingPolicy

__all__ = [
    "ChunkSpec",
    "DataPointLike",
    "SecChunkLike",
    "TranscriptChunkLike",
    "chunk_news",
    "chunk_sec",
    "chunk_transcript",
    "split_text",
    "statement_records",
]

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_SLUG = re.compile(r"[^a-z0-9]+")


@dataclass(frozen=True)
class ChunkSpec:
    """One piece of text ready to write to semantic memory.

    Args:
        text: The text to embed (header included).
        chunk_type: ``sec_section``, ``risk_factor``, ``prepared_remarks``, ``qa_pair``,
            ``news_paragraph`` or ``statement``.
        chunk_key: Stable identity across filings, or ``None`` when restatement does not apply
            (a news article is not restated).
        structured: True for a statement record: stored as JSON and not embedded.
    """

    text: str
    chunk_type: str
    chunk_key: str | None = None
    structured: bool = False


def _slug(text: str, limit: int = 60) -> str:
    return _SLUG.sub("-", text.lower()).strip("-")[:limit] or "untitled"


# --------------------------------------------------------------------------------- splitting
def _hard_split(text: str, max_chars: int, overlap: int) -> list[str]:
    """Split one unbroken passage at word boundaries, carrying ``overlap`` characters forward."""
    words, pieces, current = text.split(), [], ""
    for word in words:
        if current and len(current) + 1 + len(word) > max_chars:
            pieces.append(current)
            tail = current[-overlap:] if overlap else ""
            tail = tail[tail.find(" ") + 1 :] if " " in tail else ""
            current = f"{tail} {word}".strip()
        else:
            current = f"{current} {word}".strip()
    if current:
        pieces.append(current)
    return pieces


def split_text(text: str, policy: ChunkingPolicy) -> list[str]:
    """Split ``text`` into pieces no longer than ``policy.max_chars``.

    Paragraphs are kept whole and packed together while they fit. A paragraph longer than the
    limit is
    split at sentence boundaries, and a sentence longer than the limit at word boundaries; only
    those
    continuation splits carry an overlap, so a sentence cut in two is still findable from either
    half. Pieces shorter than ``min_chars`` are merged into the previous piece rather than kept as a
    fragment that embeds as noise.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    units: list[str] = []
    for paragraph in paragraphs:
        flat = " ".join(paragraph.split())
        if len(flat) <= policy.max_chars:
            units.append(flat)
            continue
        current = ""
        for sentence in _SENTENCE.split(flat):
            if len(sentence) > policy.max_chars:
                if current:
                    units.append(current)
                    current = ""
                units.extend(_hard_split(sentence, policy.max_chars, policy.overlap_chars))
            elif current and len(current) + 1 + len(sentence) > policy.max_chars:
                units.append(current)
                current = sentence
            else:
                current = f"{current} {sentence}".strip()
        if current:
            units.append(current)
    pieces: list[str] = []
    for unit in units:
        if pieces and len(pieces[-1]) + 2 + len(unit) <= policy.max_chars:
            pieces[-1] = f"{pieces[-1]}\n\n{unit}"
        else:
            pieces.append(unit)
    if (
        len(pieces) > 1
        and len(pieces[-1]) < policy.min_chars
        and len(pieces[-2]) + 1 + len(pieces[-1]) <= policy.max_chars
    ):
        tail = pieces.pop()
        pieces[-1] = f"{pieces[-1]} {tail}"
    return [p for p in pieces if p]


def _pieces(
    header: str, body: str, chunk_type: str, key: str | None, policy: ChunkingPolicy
) -> list[ChunkSpec]:
    """Split ``body`` to fit the window *after* the header, and number the continuations.

    A header longer than a third of the window is truncated so it can never crowd the body out.
    """
    header = header[: max(20, policy.max_chars // 3)]
    budget = max(20, policy.max_chars - len(header) - 1)
    room = ChunkingPolicy.model_construct(  # sized below the validated floor on purpose
        max_chars=budget,
        overlap_chars=min(policy.overlap_chars, max(0, budget // 2 - 1)),
        min_chars=policy.min_chars,
        news_prefix_chars=policy.news_prefix_chars,
    )
    parts = split_text(body, room)
    return [
        ChunkSpec(
            text=f"{header}\n{part}",
            chunk_type=chunk_type,
            chunk_key=None if key is None else (key if len(parts) == 1 else f"{key}#{n}"),
        )
        for n, part in enumerate(parts, start=1)
    ]


# ------------------------------------------------------------------------------------ SEC
class SecChunkLike(Protocol):
    """The slice of ``tools.sec_models.TextChunk`` the SEC chunker reads."""

    @property
    def index(self) -> int:
        """Position within the section."""
        ...

    @property
    def kind(self) -> str:
        """``section`` or ``risk_factor``."""
        ...

    @property
    def title(self) -> str | None:
        """The risk factor's heading, when it has one."""
        ...

    @property
    def text(self) -> str:
        """The passage."""
        ...


def chunk_sec(
    chunks: Sequence[SecChunkLike],
    *,
    ticker: str,
    form: str,
    section_key: str,
    section_title: str,
    fiscal_label: str | None,
    policy: ChunkingPolicy,
) -> list[ChunkSpec]:
    """Chunk one parsed filing section, keeping T01's section and risk-factor boundaries.

    Args:
        chunks: The section's chunks (T01 ``SectionPayload.chunks``).
        ticker: Company.
        form: ``10-K``, ``10-Q`` ...
        section_key: Canonical section key (``item_1a``).
        section_title: Its human title.
        fiscal_label: Period label, for the header; ``None`` when unknown.
        policy: Size limits.
    """
    out: list[ChunkSpec] = []
    for chunk in chunks:
        is_risk = chunk.kind == "risk_factor"
        label = f" {fiscal_label}" if fiscal_label else ""
        header = f"{ticker} {form}{label} | {section_title}" + (
            f" | {chunk.title}" if chunk.title else ""
        )
        identity = _slug(chunk.title) if (is_risk and chunk.title) else f"part-{chunk.index}"
        key = f"{ticker}|{form}|{section_key}|{identity}"
        out.extend(
            _pieces(header, chunk.text, "risk_factor" if is_risk else "sec_section", key, policy)
        )
    return out


# ------------------------------------------------------------------------------ transcripts
class TranscriptChunkLike(Protocol):
    """The slice of ``tools.transcript_models.TranscriptChunk`` the transcript chunker reads."""

    @property
    def chunk_id(self) -> str:
        """Stable id within the transcript."""
        ...

    @property
    def kind(self) -> str:
        """``prepared_remarks``, ``qa_pair`` ..."""
        ...

    @property
    def speakers(self) -> tuple[str, ...]:
        """Speakers in the chunk."""
        ...

    @property
    def text(self) -> str:
        """The passage (a Q&A chunk already holds the question and its answer)."""
        ...


def chunk_transcript(
    chunks: Sequence[TranscriptChunkLike],
    *,
    ticker: str,
    fiscal_label: str,
    policy: ChunkingPolicy,
) -> list[ChunkSpec]:
    """Chunk a transcript one speaker turn / Q&A pair at a time.

    T03 already delimits turns and pairs (a question is never separated from its answer); this keeps
    each as one chunk and splits only a turn too long for the window. The speakers go in the header.
    """
    out: list[ChunkSpec] = []
    for chunk in chunks:
        who = ", ".join(chunk.speakers[:3]) if chunk.speakers else "unknown speaker"
        header = f"{ticker} earnings call {fiscal_label} | {chunk.kind.replace('_', ' ')} | {who}"
        key = f"{ticker}|transcript|{fiscal_label}|{chunk.chunk_id}"
        out.extend(_pieces(header, chunk.text, chunk.kind, key, policy))
    return out


# ------------------------------------------------------------------------------------ news
def chunk_news(
    headline: str, body: str, *, publisher: str | None, policy: ChunkingPolicy
) -> list[ChunkSpec]:
    """Chunk a news article by paragraph, prefixing each with the headline and the lead paragraph.

    The first chunk is the headline and the lead. Every later paragraph is prefixed with the
    headline
    and the (capped) lead so that "the company said it expected..." is attributable to a story. A
    news
    item has no ``chunk_key``: articles are not restated, they are superseded by newer articles that
    are simply other records.
    """
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", body) if p.strip()]
    if not paragraphs:
        return []
    source = f" ({publisher})" if publisher else ""
    lead = paragraphs[0]
    prefix = f"{headline}{source}\n{lead[: policy.news_prefix_chars]}"
    out = _pieces(f"{headline}{source}", lead, "news_paragraph", None, policy)
    for paragraph in paragraphs[1:]:
        if len(paragraph) < policy.min_chars:
            continue
        out.extend(_pieces(prefix, paragraph, "news_paragraph", None, policy))
    return out


# ------------------------------------------------------------------------------- statements
class _Quantity(Protocol):
    @property
    def value(self) -> Decimal:
        """The figure."""
        ...

    @property
    def unit(self) -> object:
        """What it measures."""
        ...

    @property
    def currency(self) -> str | None:
        """ISO currency."""
        ...


class DataPointLike(Protocol):
    """The slice of ``tools.fin_models.DataPoint`` the statement record builder reads."""

    @property
    def metric(self) -> str:
        """Canonical metric name."""
        ...

    @property
    def quantity(self) -> _Quantity:
        """The value in base units."""
        ...

    @property
    def period_end(self) -> date:
        """End of the period."""
        ...

    @property
    def fiscal_label(self) -> str:
        """Canonical fiscal label."""
        ...

    @property
    def provider(self) -> str:
        """Which adapter produced it."""
        ...

    @property
    def source_field(self) -> str:
        """The provider's own field."""
        ...


def statement_records(
    datapoints: Sequence[DataPointLike], *, ticker: str, statement_type: str
) -> list[ChunkSpec]:
    """Build one structured JSON record per (fiscal period, provider): never embedded.

    The record is the period's metrics as a JSON object - value (as a string, so no float rounding),
    unit, currency and the provider's field name - with the identifying facts repeated inside it so
    the record is self-describing when read on its own. Retrieval is by metadata (ticker, statement
    type, fiscal label), which is exact; similarity over a table of numbers is not.
    """
    grouped: dict[tuple[str, str, date], list[DataPointLike]] = defaultdict(list)
    for point in datapoints:
        grouped[(point.fiscal_label, point.provider, point.period_end)].append(point)
    out: list[ChunkSpec] = []
    for (label, provider, period_end), points in sorted(
        grouped.items(), key=lambda kv: (kv[0][2], kv[0][1])
    ):
        metrics = {
            p.metric: {
                "value": str(p.quantity.value),
                "unit": str(getattr(p.quantity.unit, "value", p.quantity.unit)),
                "currency": p.quantity.currency,
                "source_field": p.source_field,
            }
            for p in sorted(points, key=lambda p: p.metric)
        }
        payload = {
            "ticker": ticker,
            "statement_type": statement_type,
            "fiscal_label": label,
            "period_end": period_end.isoformat(),
            "provider": provider,
            "metrics": metrics,
        }
        out.append(
            ChunkSpec(
                text=json.dumps(payload, sort_keys=True, ensure_ascii=False),
                chunk_type="statement",
                chunk_key=f"{ticker}|{_slug(statement_type)}|{label}|{provider}",
                structured=True,
            )
        )
    return out
