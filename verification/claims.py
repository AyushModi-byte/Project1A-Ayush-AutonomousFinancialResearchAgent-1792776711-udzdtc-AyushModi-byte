"""Claim extraction: the structured claims plus a sweep of what the prose actually says (P31).

Blueprint §10 stage 1. Structured claims arrive from the drafter with their evidence ids. The sweep
adds what the structure does not show:

* every figure in a claim's text (:class:`~verification.figures.Figure`), so a number written in
  the sentence but absent from the claim's ``numeric`` field is still checked;
* every report statement that carries no claim at all (a sentence the drafter wrote without
  registering it), turned into a claim when it can be one and **rejected** when it cannot - a FACT
  with no evidence, a figure with no source - because an unregistered sentence is exactly where an
  invented number hides.

Which figure is the claim's *primary* assertion (compared with the evidence for correction) and
which are *extras* (each must appear in the evidence or calculations the claim cites) is decided
here, once.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from decimal import Decimal

from pydantic import ValidationError

from ara.models.enums import ClaimKind
from ara.models.report import Claim, ReportDoc, ReportSectionNode
from ara.models.report_blocks import CalloutBlock, ParagraphBlock, Statement
from verification.classify import ClaimClass, classify
from verification.figures import Figure, canonical_of_quantity, extract_figures, family_of

__all__ = ["Asserted", "Built", "Rejected", "Subject", "build_subjects"]

Location = tuple[int, int, int]
"""Section index, block index, statement index inside a report document."""


@dataclass(frozen=True, slots=True)
class Asserted:
    """The figure a claim stands on, in canonical units."""

    canonical: Decimal
    halfwidth: Decimal
    family: str | None
    figure: Figure | None
    """The token in the text, or ``None`` when only the structured field carries the number."""


@dataclass(frozen=True, slots=True)
class Subject:
    """One claim prepared for checking."""

    claim: Claim
    figures: tuple[Figure, ...]
    asserted: Asserted | None
    extras: tuple[Figure, ...]
    klass: ClaimClass
    location: Location | None = None
    """Where a statement without a registered claim sits in the document, if it is one."""


@dataclass(frozen=True, slots=True)
class Rejected:
    """A sentence that cannot be a claim, and why; it is removed, not repaired."""

    claim_id: str
    text: str
    reason: str
    location: Location
    kind: ClaimKind


@dataclass(frozen=True, slots=True)
class Built:
    """The claims to check and the sentences refused."""

    subjects: tuple[Subject, ...]
    rejected: tuple[Rejected, ...]


def _asserted(claim: Claim, figures: Sequence[Figure]) -> Asserted | None:
    if claim.numeric is not None:
        family = family_of(claim.numeric.unit)
        target = canonical_of_quantity(claim.numeric)
        pool = [f for f in figures if f.family in {family, None}]
        if pool:
            best = min(pool, key=lambda f: abs(f.canonical - target))
            return Asserted(best.canonical, best.halfwidth, best.family, best)
        return Asserted(target, Decimal(0), family, None)
    if len(figures) == 1:
        only = figures[0]
        return Asserted(only.canonical, only.halfwidth, only.family, only)
    return None


def prepare(claim: Claim, bare_floor: int, location: Location | None = None) -> Subject:
    """Extract the figures of ``claim`` and decide which one it stands on."""
    figures = tuple(extract_figures(claim.text, bare_floor=bare_floor))
    asserted = _asserted(claim, figures)
    primary = None if asserted is None else asserted.figure
    extras = tuple(f for f in figures if f is not primary)
    return Subject(
        claim=claim,
        figures=figures,
        asserted=asserted,
        extras=extras,
        klass=classify(claim, has_figures=bool(figures)),
        location=location,
    )


def _statements(doc: ReportDoc) -> Iterator[tuple[Location, ReportSectionNode, Statement]]:
    for si, node in enumerate(doc.sections):
        for bi, block in enumerate(node.blocks):
            if isinstance(block, ParagraphBlock | CalloutBlock):
                for ti, statement in enumerate(block.statements):
                    yield (si, bi, ti), node, statement


def build_subjects(claims: Sequence[Claim], doc: ReportDoc | None, bare_floor: int) -> Built:
    """Return every claim to check: the registered ones and the ones the sweep found.

    Args:
        claims: The drafter's registered claims.
        doc: The draft, when there is one; its statements are swept for unregistered sentences.
        bare_floor: A plain integer below this is not a figure.
    """
    registered = {c.claim_id for c in claims}
    subjects = [prepare(c, bare_floor) for c in claims]
    rejected: list[Rejected] = []
    if doc is None:
        return Built(tuple(subjects), ())
    for location, node, statement in _statements(doc):
        if statement.claim_id is not None and statement.claim_id in registered:
            continue
        claim_id = statement.claim_id or "S-{}-{}-{}".format(*location)
        try:
            claim = Claim(
                claim_id=claim_id,
                text=statement.text,
                kind=statement.kind,
                evidence_ids=statement.evidence_ids,
                calc_ids=statement.calc_ids,
                section=node.section,
                confidence=statement.confidence,
            )
        except ValidationError as exc:
            reason = str(exc.errors()[0]["msg"]).removeprefix("Value error, ")
            rejected.append(Rejected(claim_id, statement.text, reason, location, statement.kind))
            continue
        subjects.append(prepare(claim, bare_floor, location))
    return Built(tuple(subjects), tuple(rejected))
