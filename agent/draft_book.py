"""The drafter's ledger: every sentence it writes is a registered, grounded claim (P37).

Blueprint §10 says structured claims are emitted *by the drafter* with evidence ids, and the
verifier then checks each one. :class:`ClaimBook` is where that happens: :meth:`ClaimBook.state`
creates the :class:`~ara.models.report_blocks.Statement` that goes into the document and the
:class:`~ara.models.report.Claim` the verifier registers, from the same arguments, so the sentence
and its claim cannot drift apart. Confidence is read from the synthesis stage's map (the weakest
cited id), never invented: a sentence none of whose ids has a recorded confidence takes the lowest
confidence the run recorded and says so in the book's notes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ara.models.enums import ClaimKind, ReportSection
from ara.models.primitives import Period, Quantity
from ara.models.report import Claim
from ara.models.report_blocks import Statement

__all__ = ["ClaimBook"]


class ClaimBook:
    """Create statements and their claims; hand both to the drafter in order.

    Args:
        confidence: Confidence by evidence id and calculation id (P29/P30).
        evidence_ids: The evidence the run holds; a cited id outside it is refused.
        calc_ids: The calculations the run holds.
    """

    def __init__(
        self,
        confidence: Mapping[str, float],
        evidence_ids: frozenset[str],
        calc_ids: frozenset[str],
    ) -> None:
        self._confidence = dict(confidence)
        self._evidence = evidence_ids
        self._calcs = calc_ids
        self._claims: list[Claim] = []
        self.notes: list[str] = []

    @property
    def claims(self) -> tuple[Claim, ...]:
        """The claims registered so far, in the order written."""
        return tuple(self._claims)

    def confidence_of(self, ids: Sequence[str]) -> float:
        """Return the weakest recorded confidence among ``ids`` (the floor of the run if none)."""
        known = [self._confidence[i] for i in ids if i in self._confidence]
        if known:
            return min(known)
        floor = min(self._confidence.values(), default=0.0)
        self.notes.append(f"no confidence was recorded for {', '.join(ids) or 'a statement'}")
        return floor

    def state(
        self,
        section: ReportSection,
        kind: ClaimKind,
        text: str,
        *,
        evidence_ids: Sequence[str] = (),
        calc_ids: Sequence[str] = (),
        numeric: Quantity | None = None,
        metric: str | None = None,
        entity_id: str | None = None,
        period: Period | None = None,
        assumptions: Sequence[str] = (),
        confidence: float | None = None,
    ) -> Statement:
        """Register one claim and return the statement that renders it.

        Raises:
            ValueError: A cited id is not part of the run (the drafter never cites what it does not
                hold), or the claim breaks the grounding rules of :class:`~ara.models.report.Claim`.
        """
        evidence = tuple(dict.fromkeys(evidence_ids))
        calcs = tuple(dict.fromkeys(calc_ids))
        unknown = [i for i in evidence if i not in self._evidence] + [
            i for i in calcs if i not in self._calcs
        ]
        if unknown:
            raise ValueError(f"cites {', '.join(unknown)}, which this run does not hold")
        claim_id = f"CL{len(self._claims) + 1}"
        weight = self.confidence_of((*evidence, *calcs)) if confidence is None else confidence
        claim = Claim(
            claim_id=claim_id,
            text=text,
            kind=kind,
            numeric=numeric,
            metric=metric,
            entity_id=entity_id,
            period=period,
            evidence_ids=evidence,
            calc_ids=calcs,
            section=section,
            confidence=weight,
        )
        self._claims.append(claim)
        return Statement(
            text=text,
            kind=kind,
            evidence_ids=evidence,
            calc_ids=calcs,
            confidence=weight,
            assumptions=tuple(assumptions),
            claim_id=claim_id,
        )
