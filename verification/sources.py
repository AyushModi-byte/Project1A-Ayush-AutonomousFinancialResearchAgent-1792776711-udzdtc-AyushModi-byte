"""Independent corroboration of a numeric claim (P31; ERROR_LOG R5, Blueprint §8).

A figure that rests on one origin is as good as that origin and no better. Two records from the same
origin are one vote - an aggregator mirroring SEC data does not corroborate SEC - so origins, not
records, are counted, using the independence groups in ``config/source_origins.yaml`` (the same
map ``fact_checker`` uses).

Corroboration is looked for in the whole run, not only among the records the claim cites: the claim
cites the figure the synthesis stage settled on, and the other providers that agreed with it are
still in the evidence store.
"""

from __future__ import annotations

from ara.models.enums import ClaimKind
from ara.models.evidence import Evidence
from verification.claims import Subject
from verification.compare import Relation, relate
from verification.context import VerificationContext
from verification.figures import canonical_of_quantity, family_of
from verification.models import Check, Issue, IssueCode

__all__ = ["check_single_source", "independent_origins"]


def independent_origins(
    records: tuple[Evidence, ...], ctx: VerificationContext
) -> tuple[frozenset[str], bool]:
    """Return the distinct origin ids of ``records`` and whether any is a primary source."""
    resolved = [ctx.origins.for_provenance(e.source) for e in records]
    return frozenset(o.id for o in resolved), any(o.is_primary for o in resolved)


def _corroborating(
    subject: Subject, supporting: tuple[Evidence, ...], ctx: VerificationContext
) -> tuple[Evidence, ...]:
    asserted = subject.asserted
    if asserted is None or not supporting:
        return supporting
    claim, anchor = subject.claim, supporting[0]
    entity = claim.entity_id or anchor.entity_id
    metric = claim.metric or anchor.metric
    period = claim.period or anchor.period
    agreeing = list(supporting)
    for other in ctx.numeric_evidence(entity, metric):
        if other in agreeing or other.quantity is None:
            continue
        if (
            period is not None
            and other.period is not None
            and not period.comparable_to(other.period)
        ):
            continue
        relation = relate(
            asserted.canonical,
            asserted.halfwidth,
            asserted.family,
            canonical_of_quantity(other.quantity),
            family_of(other.quantity.unit),
            ctx.config.numeric,
        )
        if relation is Relation.MATCH:
            agreeing.append(other)
    return tuple(agreeing)


def check_single_source(
    subject: Subject, supporting: tuple[Evidence, ...], ctx: VerificationContext
) -> list[Issue]:
    """Return a finding when a factual figure lacks the required independent origins."""
    claim = subject.claim
    if claim.kind is not ClaimKind.FACT or subject.asserted is None or not supporting:
        return []
    origins, _ = independent_origins(_corroborating(subject, supporting, ctx), ctx)
    needed = ctx.config.single_source.min_independent_origins
    if len(origins) >= needed:
        return []
    return [
        Issue(
            code=IssueCode.SINGLE_SOURCE,
            check=Check.CITATION,
            severity=ctx.config.severity[IssueCode.SINGLE_SOURCE],
            message=f"the figure rests on {len(origins)} independent origin "
            f"({', '.join(sorted(origins))}); {needed} are required to call it corroborated",
            evidence_ids=tuple(e.evidence_id for e in supporting),
        )
    ]
