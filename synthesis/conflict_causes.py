"""Cause candidates for a numeric conflict, from the evidence alone (P28; PRD §35, §37).

Detection names *candidates*, in the order of :class:`~ara.models.enums.ConflictCause`; choosing
among them (and applying the tier rule when none explains the difference) is resolution, P29. A
candidate is only listed when the evidence shows a signal for it, and each signal is written out in
words so the resolution and the report can say why, not just what.

* **restatement** - records of one period filed on different dates (or under different accession
  numbers) with a changed value, or a record that says it supersedes another. EDGAR XBRL facts
  carry one value per ``filed`` date, so a later filing quietly reporting a different number for an
  earlier period is exactly this (PRD §37).
* **unit_or_scale** - two values a power of ten apart (a margin of 69 beside 0.69).
* **definition** - a record whose scope or accounting basis was not stated beside ones that
  were: it may be measuring something else.
* **temporal** - records of one period whose data is dated differently (different ``as_of``).
* **true_disagreement** - listed last, and only when no signal above was decisive (a restatement
  with distinct filing dates, or a scale slip), because "the sources really disagree" is what is
  left after the explanations have been tried, not a first guess.
"""

from __future__ import annotations

from decimal import Decimal
from itertools import pairwise
from typing import NamedTuple

from ara.models.enums import ConflictCause
from ara.models.evidence import Evidence
from synthesis.conflict_config import QuantitativeConfig
from synthesis.conflict_values import canonical_value, is_scale_slip

__all__ = ["Diagnosis", "diagnose"]


class Diagnosis(NamedTuple):
    """Candidates in enum order and the signals behind them."""

    causes: tuple[ConflictCause, ...]
    notes: tuple[str, ...]


def _filed(item: Evidence) -> str | None:
    if item.filing_date is not None:
        return item.filing_date.date().isoformat()
    return None


def _restatement(
    members: list[Evidence], cfg: QuantitativeConfig, tolerance: Decimal
) -> tuple[bool, list[str]]:
    notes: list[str] = []
    decisive = False
    ids = {m.evidence_id for m in members}
    for item in sorted(members, key=lambda e: e.evidence_id):
        if item.supersedes in ids:
            notes.append(f"{item.evidence_id} is recorded as superseding {item.supersedes}")
            decisive = True
    dated = sorted(
        (m for m in members if m.filing_date is not None),
        key=lambda e: (e.filing_date, e.evidence_id),
    )
    for earlier, later in pairwise(dated):
        if _filed(earlier) == _filed(later):
            continue
        before, after = canonical_value(earlier), canonical_value(later)
        base = abs(before) or abs(after)
        if base == 0 or abs(after - before) / base > tolerance:
            notes.append(
                f"filed {_filed(earlier)} as {before}, then filed {_filed(later)} as {after} "
                f"({earlier.evidence_id} -> {later.evidence_id})"
            )
            decisive = True
    return decisive and cfg.restatement_signal, notes


def diagnose(
    members: list[Evidence],
    cfg: QuantitativeConfig,
    *,
    tolerance: Decimal,
    unstated: bool,
) -> Diagnosis:
    """Return the cause candidates for a conflict among ``members`` and the signals behind them."""
    causes: list[ConflictCause] = []
    notes: list[str] = []
    decisive = False

    values = sorted({canonical_value(m) for m in members})
    slips = [
        (a, b)
        for i, a in enumerate(values)
        for b in values[i + 1 :]
        if is_scale_slip(a, b, slack=cfg.scale_slip_slack)
    ]
    if slips:
        causes.append(ConflictCause.UNIT_OR_SCALE)
        notes.append(
            f"{slips[0][0]} and {slips[0][1]} differ by a power of ten: a probable scale slip"
        )
        decisive = True

    if unstated:
        causes.append(ConflictCause.DEFINITION)
        notes.append(
            "a record does not state its scope or accounting basis; it may measure something else"
        )

    as_of = {m.source.as_of for m in members if m.source.as_of is not None}
    if len(as_of) > 1:
        causes.append(ConflictCause.TEMPORAL)
        notes.append(
            "the records carry different as-of dates: " + ", ".join(sorted(map(str, as_of)))
        )

    restated, restate_notes = _restatement(members, cfg, tolerance)
    if restated:
        causes.append(ConflictCause.RESTATEMENT)
        notes.extend(restate_notes)
        decisive = True

    if not decisive:
        causes.append(ConflictCause.TRUE_DISAGREEMENT)
    return Diagnosis(tuple(causes), tuple(notes))
