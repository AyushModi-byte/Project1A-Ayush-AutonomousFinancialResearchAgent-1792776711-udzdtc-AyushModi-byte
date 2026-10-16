"""Writing figures, periods and citations the way the verifier reads them back (P37).

Every figure the drafter writes is formatted from a recorded
:class:`~ara.models.primitives.Quantity` by :func:`quantity_text`, with the digits the verifier's
tolerance expects (a scaled currency amount keeps two decimals, a percentage one), so a sentence
and the record it cites agree to the last written digit. Nothing here computes a value: scaling a
stored number to billions is a change of unit, not arithmetic on the financial figures.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Final

from ara.models.enums import SCALE_FACTORS, DocType, Scale, Unit
from ara.models.evidence import Evidence
from ara.models.primitives import EntityRef, Quantity
from ara.models.report import Citation

__all__ = [
    "citation_for",
    "cut_sentences",
    "display_name",
    "humanize",
    "percent_text",
    "quantity_text",
    "sentence_case",
    "strip_markers",
]

_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_MARKER: Final = re.compile(r"\s*\[[A-Za-z][A-Za-z0-9_.:-]*\]")
_SENTENCE_END: Final = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“(])")
_FILINGS: Final[frozenset[DocType]] = frozenset(
    {
        DocType.FILING_10K,
        DocType.FILING_10Q,
        DocType.FILING_8K,
        DocType.FILING_DEF14A,
        DocType.FILING_10KA,
        DocType.FILING_S1,
    }
)
_TITLE_MAX: Final[int] = 200


def humanize(metric: str, labels: dict[str, str] | None = None) -> str:
    """Return a readable name for a metric (``OperatingIncome`` -> ``operating income``)."""
    if labels and metric in labels:
        return labels[metric]
    return _CAMEL.sub(" ", metric).lower()


def sentence_case(text: str) -> str:
    """Upper-case the first letter only, so an acronym (``Diluted EPS``) keeps its capitals."""
    return text[:1].upper() + text[1:]


def display_name(entity: EntityRef) -> str:
    """Return a company name for prose: the register's upper case is title-cased."""
    return entity.name.title() if entity.name.isupper() else entity.name


def _places(value: Decimal, minimum: int, maximum: int) -> int:
    exponent = value.normalize().as_tuple().exponent
    digits = -exponent if isinstance(exponent, int) else 0
    return max(minimum, min(maximum, digits))


def _fixed(value: Decimal, places: int, *, grouped: bool = True) -> str:
    quantum = Decimal(1).scaleb(-places)
    rounded = value.quantize(quantum, rounding=ROUND_HALF_UP)
    return f"{rounded:,.{places}f}" if grouped else f"{rounded:.{places}f}"


def percent_text(ratio: Decimal, places: int = 1, *, signed: bool = False) -> str:
    """Return ``ratio`` (0.178) as a percentage (``17.8%``); ``signed`` adds a leading ``+``."""
    text = _fixed(ratio * 100, places, grouped=False)
    return f"+{text}%" if signed and ratio > 0 else f"{text}%"


def _symbol(currency: str | None) -> str:
    return "$" if currency == "USD" else f"{currency} " if currency else ""


def quantity_text(q: Quantity, *, percent_places: int = 1) -> str:
    """Write ``q`` as the report would state it, in the unit the verifier compares it in."""
    if q.unit is Unit.RATIO:
        return percent_text(q.value, percent_places)
    if q.unit is Unit.PERCENT:
        return f"{_fixed(q.value, percent_places, grouped=False)}%"
    if q.unit is Unit.BASIS_POINTS:
        return f"{_fixed(q.value, 0)} basis points"
    base = q.base_value
    if q.unit is Unit.PER_SHARE:
        value = _fixed(base, _places(base, 2, 4))
        return f"{'-' if base < 0 else ''}{_symbol(q.currency)}{value.lstrip('-')} per share"
    if q.unit is Unit.CURRENCY:
        sign = "-" if base < 0 else ""
        for scale, word in ((Scale.BILLIONS, "billion"), (Scale.MILLIONS, "million")):
            if abs(base) >= SCALE_FACTORS[scale]:
                scaled = abs(base) / SCALE_FACTORS[scale]
                return f"{sign}{_symbol(q.currency)}{_fixed(scaled, 2)} {word}"
        return f"{sign}{_symbol(q.currency)}{_fixed(abs(base), _places(base, 0, 2))}"
    if q.unit is Unit.DAYS:
        return f"{_fixed(base, 0)} days"
    for scale, word in ((Scale.BILLIONS, "billion"), (Scale.MILLIONS, "million")):
        if abs(base) >= SCALE_FACTORS[scale]:
            return f"{_fixed(base / SCALE_FACTORS[scale], 2)} {word}"
    return _fixed(base, _places(base, 0, 2))


def strip_markers(text: str) -> str:
    """Remove ``[E12]`` / ``[C3]`` handles; the renderer adds its own from the statement's ids."""
    return _MARKER.sub("", text).strip()


def cut_sentences(text: str, limit: int) -> str:
    """Return ``text`` cut after the last sentence that fits ``limit`` characters.

    A first sentence longer than ``limit`` is cut at a word and marked with an ellipsis, so a
    quotation is never presented as complete when it is not.
    """
    clean = " ".join(text.split())
    if len(clean) <= limit:
        return clean
    kept = ""
    for sentence in _SENTENCE_END.split(clean):
        candidate = f"{kept} {sentence}".strip()
        if len(candidate) > limit:
            break
        kept = candidate
    if kept:
        return kept
    return clean[:limit].rsplit(" ", 1)[0].rstrip(",;:") + " …"


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def citation_for(item: Evidence) -> Citation | None:
    """Return the bibliography entry for ``item``, or ``None`` when it cannot be followed.

    A record with neither a URL nor an accession number (a memory record, a local calculation)
    cannot be a citation: the report refuses to cite what a reader could not look up.
    """
    source = item.source
    if not (source.url or source.accession):
        return None
    published = item.filing_date
    if published is None and source.doc_type in _FILINGS and source.as_of is not None:
        published = _midnight(source.as_of)
    subject = f"{item.entity_id} " if item.entity_id else ""
    dated = f", as of {source.as_of}" if source.as_of else ""
    title = f"{subject}{source.doc_type.value} via {source.tool}{dated}"[:_TITLE_MAX]
    return Citation(
        marker=f"[{item.evidence_id}]",
        evidence_id=item.evidence_id,
        source_type=source.doc_type.value,
        title=title,
        url=source.url,
        accession=source.accession,
        published_at=published,
        retrieved_at=source.retrieved_at,
        tier=source.tier,
    )
