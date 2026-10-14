"""What every extractor shares: context, entity lookup, tiered provenance, record keys (P27)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal

from ara.models.enums import DocType, EvidenceKind
from ara.models.primitives import TICKER_RE, Period, Provenance, Quantity
from synthesis.normalize.config import NormalizationConfig
from synthesis.normalize.entity import EntityDirectory
from synthesis.normalize.metric import MetricRegistry
from synthesis.normalize.models import Draft, ExtractResult
from synthesis.normalize.tiers import TierTable
from synthesis.normalize.unit import canonical_quantity, fx_note

__all__ = [
    "ExtractContext",
    "decimal_text",
    "entity_for",
    "fingerprint",
    "midnight",
    "numeric_draft",
    "tiered_source",
]


@dataclass(frozen=True, slots=True)
class ExtractContext:
    """The collaborators an extractor reads: tables and policy, never a network or a clock."""

    entities: EntityDirectory
    metrics: MetricRegistry
    tiers: TierTable
    config: NormalizationConfig
    tool: str
    retrieved_at: datetime
    """When the tool call ran: the fallback ``retrieved_at`` when a payload states none."""
    confidence_penalty: float = 0.0
    """What the tool attached when a fallback served the call; copied onto every record's source."""


def midnight(day: date) -> datetime:
    """Return ``day`` as an aware UTC datetime at 00:00."""
    return datetime.combine(day, time.min, tzinfo=UTC)


def decimal_text(value: Decimal) -> str:
    """Return ``value`` in one form for equal numbers (``94.9E+9`` and ``94900000000``)."""
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def fingerprint(*parts: object) -> str:
    """Return a short stable digest of ``parts``: the identity of a piece of evidence.

    Used as the draft key, so what goes in is what makes two records *the same record*: the figure
    and where it came from, never when it was fetched.
    """
    joined = "\x1f".join("" if p is None else str(p) for p in parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:32]


def entity_for(ctx: ExtractContext, raw: str | None, out: ExtractResult) -> str | None:
    """Return the canonical ticker for a ticker or CIK a tool supplied, or None.

    A ticker the SEC table does not list is still used when it is shaped like one, because a tool
    that was asked for it and returned data vouches for it more than a guess would; the note says
    the table could not confirm it. Anything else is None and the caller rejects with
    ``no_entity``.
    """
    if not raw or not raw.strip():
        return None
    found = ctx.entities.resolve_ticker(raw)
    if found is not None:
        return found.ticker
    upper = raw.strip().upper()
    if TICKER_RE.match(upper):
        note = f"{upper} is not in the SEC company table; used as given"
        if note not in out.notes:
            out.notes.append(note)
        return upper
    return None


def tiered_source(
    ctx: ExtractContext,
    out: ExtractResult,
    *,
    doc_type: DocType,
    declared_tier: int | None,
    retrieved_at: datetime,
    url: str | None = None,
    accession: str | None = None,
    as_of: date | None = None,
    snippet: str | None = None,
    char_span: tuple[int, int] | None = None,
    raw_hash: str | None = None,
) -> Provenance:
    """Build the :class:`~ara.models.primitives.Provenance` for a record, with its tier decided.

    The tier comes from ``config/source_tiers.yaml``; where it overruled the tool, the note is kept
    on the result so the overruling is disclosed.
    """
    decision = ctx.tiers.decide(doc_type, declared_tier)
    if decision.note is not None:
        note = f"{ctx.tool}: {decision.note}"
        if note not in out.notes:
            out.notes.append(note)
    return Provenance(
        tool=ctx.tool,
        doc_type=doc_type,
        tier=decision.tier,
        url=url,
        accession=accession,
        retrieved_at=retrieved_at,
        as_of=as_of,
        raw_hash=raw_hash,
        snippet=snippet,
        char_span=char_span,
        confidence_penalty=ctx.confidence_penalty,
    )


def numeric_draft(
    ctx: ExtractContext,
    *,
    entity: str,
    metric: str,
    quantity: Quantity,
    period: Period,
    source: Provenance,
    confidence: float,
    gaap_basis: bool | None,
    origin: str,
    scope: str | None = None,
    filing_date: date | None = None,
    note: str | None = None,
    text_derived: bool = False,
) -> Draft:
    """Build a numeric draft in canonical form, with the notes a reader needs on the record.

    ``origin`` names the pipeline that produced the figure (a provider id, ``sec_xbrl``, a peer
    cell's provider); it is part of the record's identity, because two providers' figures for one
    period are two pieces of evidence, not one, and the conflict detector needs both.
    """
    canonical = canonical_quantity(quantity)
    notes = [n for n in (note, fx_note(canonical)) if n]
    key = fingerprint(
        "num",
        entity,
        metric,
        period.fiscal_label,
        period.convention.value,
        scope or "",
        origin,
        decimal_text(canonical.value),
        canonical.unit.value,
        canonical.currency,
        filing_date,
        source.accession,
    )
    return Draft(
        key=key,
        kind=EvidenceKind.NUMERIC,
        entity_id=entity,
        metric=metric,
        quantity=canonical,
        text="; ".join(notes) or None,
        period=period,
        filing_date=midnight(filing_date) if filing_date else None,
        source=source,
        extraction_confidence=confidence,
        gaap_basis=gaap_basis,
        scope=scope,
        text_derived=text_derived,
    )
