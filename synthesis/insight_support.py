"""Shared helpers for building insights and threads (P30)."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from hashlib import sha256

from ara.models.enums import ClaimKind, InsightKind
from ara.models.synthesis import Insight, InsightPremise

__all__ = [
    "CITE",
    "cite",
    "cited_ids",
    "insight_confidence",
    "make_insight",
    "uncited_units",
    "units",
]

#: A citation handle as rendered in text: ``[E12]`` for evidence, ``[C3]`` for a calculation.
CITE = re.compile(r"\[([A-Za-z][A-Za-z0-9_.:-]*)\]")
_UNIT = re.compile(r"((?:\[[A-Za-z][A-Za-z0-9_.:-]*\])+\.?)")


def cite(*ids: str) -> str:
    """Render ids as citation handles, e.g. ``[E1][C2]``."""
    return "".join(f"[{i}]" for i in ids)


def cited_ids(text: str) -> tuple[str, ...]:
    """Return the ids cited in ``text``, in order and without repeats."""
    seen: dict[str, None] = {}
    for match in CITE.finditer(text):
        seen.setdefault(match.group(1), None)
    return tuple(seen)


def units(text: str) -> list[str]:
    """Split ``text`` into cited units: each ends with its citation handles (and an optional dot).

    This is the traceability unit of a thesis or an insight statement: a run of words and the
    handles it rests on. Whatever follows the last handle is returned as a final unit with no
    handle, which :func:`uncited_units` reports. Splitting at the handles, not at full stops, keeps
    a quotation with an abbreviation inside it in one piece.
    """
    parts = _UNIT.split(text)
    out: list[str] = []
    for i in range(0, len(parts) - 1, 2):
        out.append((parts[i] + parts[i + 1]).strip())
    if parts[-1].strip():
        out.append(parts[-1].strip())
    return [u for u in out if u]


def uncited_units(text: str) -> list[str]:
    """Return the units of ``text`` that carry no citation handle (normally none)."""
    return [u for u in units(text) if not cited_ids(u)]


def insight_confidence(ids: Sequence[str], confidence: Mapping[str, float]) -> float:
    """Return the confidence of an inference: its weakest premise (a missing score counts as 0.5).

    An inference is no more certain than the least certain thing it rests on, so this is the
    minimum, as for calculations (P29). A record with no score yet takes the neutral 0.5 rather than
    0.0 so a missing score does not silently erase an insight; the audit trail says it was unscored
    only through the confidence map the caller supplies.
    """
    scores = [confidence.get(i, 0.5) for i in ids]
    return min(scores) if scores else 0.5


def make_insight(
    *,
    rule: str,
    kind: InsightKind,
    statement: str,
    premises: Sequence[InsightPremise],
    entity_ids: Sequence[str],
    confidence: Mapping[str, float],
    counter_evidence_ids: Sequence[str] = (),
) -> Insight:
    """Build an INTERPRETATION insight whose evidence and calculations are its premises' union."""
    evidence = tuple(dict.fromkeys(i for p in premises for i in p.evidence_ids))
    calcs = tuple(dict.fromkeys(i for p in premises for i in p.calc_ids))
    digest = sha256("|".join((rule, *entity_ids, *evidence, *calcs)).encode()).hexdigest()[:10]
    return Insight(
        insight_id=f"ins_{digest}",
        kind=kind,
        statement=statement,
        evidence_ids=evidence,
        calc_ids=calcs,
        entity_ids=tuple(entity_ids),
        confidence=insight_confidence([*evidence, *calcs], confidence),
        counter_evidence_ids=tuple(counter_evidence_ids),
        label=ClaimKind.INTERPRETATION,
        premises=tuple(premises),
        rule=rule,
    )
