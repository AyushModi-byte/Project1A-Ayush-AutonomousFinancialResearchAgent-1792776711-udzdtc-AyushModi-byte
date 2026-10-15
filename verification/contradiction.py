"""Contradiction verification (P31; Blueprint §10 stage 8).

Three kinds of contradiction, none needing a model:

* **numeric, inside the report**: two claims give different figures for the same entity, metric and
  period (on the same basis) and cannot both be right;
* **directional, inside the report**: one claim says a metric rose and another says it fell;
* **directional, against the evidence**: a claim says a metric rose in a period, and the evidence
  for that period and the one a year before it shows it fell.

When two report claims contradict each other the one resting on the weaker source loses; if the
sources rank equally both lose, because nothing in the evidence says which to believe.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from ara.models.evidence import Evidence
from ara.models.primitives import Period
from verification.claims import Subject
from verification.compare import agrees
from verification.context import VerificationContext
from verification.figures import canonical_of_quantity, family_of
from verification.models import Check, Issue, IssueCode

__all__ = ["Standing", "check_contradictions", "check_direction", "direction_of"]


@dataclass(frozen=True, slots=True)
class Standing:
    """A claim that survived the per-claim checks, with what a contradiction check needs."""

    subject: Subject
    supporting: tuple[Evidence, ...]

    @property
    def rank(self) -> tuple[int, float]:
        """Return a sortable strength: best source tier (lower is better), then confidence."""
        tier = min((e.source.tier for e in self.supporting), default=6)
        return (tier, -self.subject.claim.confidence)

    @property
    def basis(self) -> tuple[object, ...]:
        """Return the (GAAP basis, scope) of the supporting evidence."""
        return tuple(sorted({(e.gaap_basis, e.scope or "") for e in self.supporting}, key=str))


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]+", text.lower()))


def direction_of(text: str, up: Sequence[str], down: Sequence[str]) -> int:
    """Return +1 if ``text`` says a metric rose, -1 if it fell, 0 if neither or both."""
    words = _words(text)
    rose, fell = bool(words & set(up)), bool(words & set(down))
    return 1 if rose and not fell else -1 if fell and not rose else 0


def _previous(period: Period) -> str:
    label = period.fiscal_label
    return f"FY{period.fiscal_year - 1}{label[6:]}"


def _key(
    claim_entity: str | None, metric: str | None, period: Period | None
) -> tuple[str, ...] | None:
    if not (claim_entity and metric and period):
        return None
    return (claim_entity.upper(), metric.lower(), period.fiscal_label)


def _issue(ctx: VerificationContext, code: IssueCode, message: str) -> Issue:
    return Issue(
        code=code, check=Check.CONTRADICTION, severity=ctx.config.severity[code], message=message
    )


def check_direction(subject: Subject, ctx: VerificationContext) -> tuple[Issue | None, bool]:
    """Compare a statement of direction with the change the evidence shows.

    Returns the finding (a statement that a metric rose where the evidence shows it fell, or the
    reverse) and whether the evidence *confirms* the direction - a confirmed direction is a
    deterministic verification of the wording, so no model is needed to check it.
    """
    claim = subject.claim
    if not (claim.entity_id and claim.metric and claim.period):
        return None, False
    sign = direction_of(
        claim.text, ctx.config.contradiction.direction_up, ctx.config.contradiction.direction_down
    )
    if sign == 0:
        return None, False
    records = ctx.numeric_evidence(claim.entity_id, claim.metric)
    prior_label = _previous(claim.period)
    now = next((e for e in records if e.period and claim.period.comparable_to(e.period)), None)
    before = next((e for e in records if e.period and e.period.fiscal_label == prior_label), None)
    if now is None or before is None or now.quantity is None or before.quantity is None:
        return None, False
    if family_of(now.quantity.unit) != family_of(before.quantity.unit):
        return None, False
    change = canonical_of_quantity(now.quantity) - canonical_of_quantity(before.quantity)
    actual = 1 if change > 0 else -1 if change < 0 else 0
    if actual == 0:
        return None, False
    if actual == sign:
        return None, True
    said, was = ("rose", "fell") if sign > 0 else ("fell", "rose")
    return (
        _issue(
            ctx,
            IssueCode.CONTRADICTION_EVIDENCE,
            f"the claim says {claim.metric} {said} in {claim.period.fiscal_label}; the evidence "
            f"({now.evidence_id} against {before.evidence_id}) shows it {was}",
        ),
        False,
    )


def _same_figure(a: Standing, b: Standing, ctx: VerificationContext) -> bool | None:
    """Return True/False if both state the same figure, None when they are not comparable."""
    x, y = a.subject.asserted, b.subject.asserted
    if x is None or y is None or x.family != y.family or a.basis != b.basis:
        return None
    return agrees(x.canonical, y.canonical, max(x.halfwidth, y.halfwidth), ctx.config.numeric)


def check_contradictions(
    standings: Sequence[Standing], ctx: VerificationContext
) -> dict[str, list[Issue]]:
    """Return findings by claim id for contradictions among ``standings`` (inside the report)."""
    found: dict[str, list[Issue]] = {}
    up, down = ctx.config.contradiction.direction_up, ctx.config.contradiction.direction_down
    groups: dict[tuple[str, ...], list[Standing]] = {}
    for standing in standings:
        claim = standing.subject.claim
        key = _key(claim.entity_id, claim.metric, claim.period)
        if key is not None:
            groups.setdefault(key, []).append(standing)
    for members in groups.values():
        for i, first in enumerate(members):
            for second in members[i + 1 :]:
                same = _same_figure(first, second, ctx)
                d1 = direction_of(first.subject.claim.text, up, down)
                d2 = direction_of(second.subject.claim.text, up, down)
                opposite = d1 != 0 and d2 != 0 and d1 != d2
                if same is not False and not opposite:
                    continue
                what = "different figures" if same is False else "opposite directions"
                losers = (
                    [first, second]
                    if first.rank == second.rank
                    else [max((first, second), key=lambda s: s.rank)]
                )
                for loser in losers:
                    other = second if loser is first else first
                    claim = loser.subject.claim
                    ids = f"{claim.claim_id} and {other.subject.claim.claim_id}"
                    outcome = (
                        "the weaker-sourced one is removed"
                        if len(losers) == 1
                        else "the sources are of equal standing, so neither is kept"
                    )
                    found.setdefault(claim.claim_id, []).append(
                        _issue(
                            ctx,
                            IssueCode.CONTRADICTION_REPORT,
                            f"{ids} give {what} for {claim.metric}; {outcome}",
                        )
                    )
    return found
