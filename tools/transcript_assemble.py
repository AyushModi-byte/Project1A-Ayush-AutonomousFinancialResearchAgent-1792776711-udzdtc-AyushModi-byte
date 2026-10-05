"""Pure assembly steps for ``earnings_transcript``: disclosure, caps, chunks and provenance (P10).

Kept apart from the tool so the wording of the disclosure - the one thing a reader must not miss -
and the provenance rules are each testable without a network or a clock.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import datetime
from typing import Final

from ara.models.enums import DocType
from ara.models.primitives import Provenance
from tools.transcript_models import (
    RightsNotice,
    SourceAttempt,
    SourceName,
    TranscriptChunk,
)
from tools.transcript_parse import RawTranscript, words_in
from tools.transcript_sec import SecSubstitute

__all__ = [
    "MAX_GUIDANCE",
    "cap_chunks",
    "disclosure",
    "provenance_for_substitute",
    "provenance_for_transcript",
    "substitute_chunks",
]

TOOL_NAME: Final[str] = "earnings_transcript"
MAX_GUIDANCE: Final[int] = 60
#: Source tier of earnings-call text and releases: management commentary (config/source_tiers.yaml).
_MANAGEMENT_TIER: Final[int] = 3
_FILED_TIER: Final[int] = 1
_SNIPPET_CHARS: Final[int] = 300


def cap_chunks(
    chunks: Sequence[TranscriptChunk], max_chars: int
) -> tuple[tuple[TranscriptChunk, ...], int]:
    """Keep chunks, in order, while their text fits in ``max_chars``.

    Returns the kept chunks and how many were omitted.

    The first chunk is always kept so a tiny cap still returns something citable.
    """
    kept: list[TranscriptChunk] = []
    size = 0
    for chunk in chunks:
        if kept and size + len(chunk.text) > max_chars:
            break
        kept.append(chunk)
        size += len(chunk.text)
    return tuple(kept), len(chunks) - len(kept)


def substitute_chunks(substitute: SecSubstitute) -> list[TranscriptChunk]:
    """Turn the release and MD&A text chunks into result chunks (document-indexed)."""
    out: list[TranscriptChunk] = []
    counters = {"earnings_release": 0, "mdna": 0}
    for index, document in enumerate(substitute.documents):
        for piece in document.chunks:
            counters[document.kind] += 1
            prefix = "rel" if document.kind == "earnings_release" else "mda"
            out.append(
                TranscriptChunk(
                    chunk_id=f"{prefix}-{counters[document.kind]:03d}",
                    kind="release_section"
                    if document.kind == "earnings_release"
                    else "mdna_section",
                    speakers=(),
                    text=piece.text,
                    char_span=piece.char_span,
                    words=words_in(piece.text),
                    document=index,
                )
            )
    return out


def disclosure(
    source: SourceName,
    attempts: Sequence[SourceAttempt],
    rights: RightsNotice,
    *,
    substitute: SecSubstitute | None = None,
) -> str:
    """The plain statement of what this result is and is not; a report must repeat it."""
    quote = (
        f"Quotations are limited to {rights.max_quote_words} words and must be cited."
        if rights.max_quote_words
        else "Quotations must be cited."
    )
    if source == "sec_filings":
        tried = "; ".join(
            f"{a.source}: {a.status}" + (f" ({a.message})" if a.message else "")
            for a in attempts
            if a.source != "sec_filings"
        )
        parts = ", ".join(f"{d.label}" for d in (substitute.documents if substitute else ()))
        return (
            "NOT A TRANSCRIPT. No verbatim earnings-call transcript was available"
            + (f" ({tried})" if tried else "")
            + f". This result is SEC filing text instead: {parts}. It is edited management prose "
            "with no analyst questions, so it supports statements about reported results and "
            "stated outlook, not about what was said on the call or how management answered. "
            "A 10-K MD&A covers the whole fiscal year, not the fourth quarter alone. " + quote
        )
    if source == "memory":
        return (
            "Retrieved from ARA-1 memory, where it was stored earlier; it is as old as that "
            "record and carries the rights recorded when it was stored. " + quote
        )
    if source == "web":
        return (
            "Verbatim transcript from the company's own published investor-relations page, "
            "parsed into speaker turns. Copyright remains the company's. " + quote
        )
    return (
        "Verbatim transcript from Financial Modeling Prep, parsed into speaker turns. "
        "Licensed for personal use. " + quote
    )


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def provenance_for_transcript(
    raw: RawTranscript, source: SourceName, retrieved_at: datetime
) -> tuple[Provenance, ...]:
    """One entry for the transcript, with a hash of the text as retrieved."""
    return (
        Provenance(
            tool=TOOL_NAME,
            doc_type=DocType.EARNINGS_TRANSCRIPT,
            tier=_MANAGEMENT_TIER,
            url=raw.url,
            retrieved_at=retrieved_at,
            as_of=raw.call_date,
            raw_hash=_hash(raw.text),
            snippet=raw.text[:_SNIPPET_CHARS].strip() or None,
        ),
    )


def provenance_for_substitute(
    substitute: SecSubstitute, retrieved_at: datetime
) -> tuple[Provenance, ...]:
    """One entry per SEC document: the release (tier 3, furnished) and the MD&A (tier 1, filed)."""
    entries: list[Provenance] = []
    for document in substitute.documents:
        text = "\n".join(c.text for c in document.chunks)
        if document.kind == "earnings_release":
            doc_type, tier = DocType.EARNINGS_RELEASE, _MANAGEMENT_TIER
        else:
            doc_type = DocType.FILING_10K if document.form == "10-K" else DocType.FILING_10Q
            tier = _FILED_TIER
        entries.append(
            Provenance(
                tool=TOOL_NAME,
                doc_type=doc_type,
                tier=tier,
                url=document.url,
                accession=document.accession,
                retrieved_at=retrieved_at,
                as_of=document.report_date or document.filing_date,
                raw_hash=_hash(text),
                snippet=text[:_SNIPPET_CHARS].strip() or None,
            )
        )
    return tuple(entries)
