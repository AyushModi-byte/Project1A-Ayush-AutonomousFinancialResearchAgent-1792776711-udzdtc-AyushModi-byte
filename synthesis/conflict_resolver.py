"""Conflict resolution: the six-step protocol, without averaging (P29; PRD §38; Blueprint §8).

``ConflictResolver.resolve`` turns one :class:`~ara.models.synthesis.Conflict` (P28) into one
:class:`~ara.models.synthesis.Resolution`. The rules in :mod:`synthesis.resolution_rules` decide;
this module assembles what the decision needs to be auditable: the evidence chosen, rejected and
superseded (every member is accounted for), the rationale (every step that ran, including those
that found nothing), the residual uncertainty, the confidence, and the templated disclosure.

The resolver never produces a number. Every figure in a resolution is the figure of an evidence
record named in it: the chosen value is a member's value, a range is the lowest and highest member
values, and nothing is averaged, interpolated or converted. A calculation, if one is wanted, is made
by the calculation engine and arrives as its own record.

A stance conflict (two sources taking opposite positions) has no value to choose. It is resolved as
``UNRESOLVED`` with both positions disclosed, because preferring one source's opinion by tier would
turn a disagreement into an outcome nobody established.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from ara.errors import SynthesisError
from ara.models.enums import ConflictCause, ConflictKind, ResolutionMethod
from ara.models.evidence import Evidence
from ara.models.synthesis import Conflict, Resolution
from ara.origins import OriginMap
from synthesis.confidence import ConfidenceModel
from synthesis.conflict_compare import Comparator
from synthesis.conflict_config import QuantitativeConfig
from synthesis.conflict_values import canonical_value, period_of, rank_key
from synthesis.independence import independent_support
from synthesis.resolution_config import ResolutionConfig
from synthesis.resolution_rules import Case, Decision, Rules
from synthesis.resolution_text import describe, format_value, listing, render

__all__ = ["ConflictResolver"]

_LIMIT = 1990


def _fit(text: str, limit: int = _LIMIT) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


class ConflictResolver:
    """Resolve conflicts by the ordered rules and document every decision.

    Args:
        quantitative: The ``quantitative`` section of ``config/conflict.yaml`` (tolerance, slack).
        config: ``config/resolution.yaml``.
        comparator: The agreement rule shared with detection.
        confidence: The confidence model.
        origins: Independence groups.
    """

    def __init__(
        self,
        *,
        quantitative: QuantitativeConfig,
        config: ResolutionConfig,
        comparator: Comparator,
        confidence: ConfidenceModel,
        origins: OriginMap,
    ) -> None:
        self._cfg = config
        self._cmp = comparator
        self._conf = confidence
        self._origins = origins
        self._rules = Rules(quantitative, comparator, origins)

    # ----------------------------------------------------------------------------- public
    def resolve_all(
        self, conflicts: Sequence[Conflict], evidence: Sequence[Evidence], *, now: datetime
    ) -> tuple[Resolution, ...]:
        """Resolve every conflict, in conflict-id order so the output does not depend on arrival."""
        by_id = {e.evidence_id: e for e in evidence}
        return tuple(
            self.resolve(c, by_id, now=now) for c in sorted(conflicts, key=lambda c: c.conflict_id)
        )

    def resolve(
        self, conflict: Conflict, evidence: Mapping[str, Evidence], *, now: datetime
    ) -> Resolution:
        """Resolve one conflict.

        Raises:
            SynthesisError: A member of the conflict is not among the evidence supplied.
        """
        missing = [m for m in conflict.members if m not in evidence]
        if missing:
            raise SynthesisError(
                f"conflict {conflict.conflict_id} names evidence that is not held: {missing}",
                context={"conflict_id": conflict.conflict_id},
            )
        members = [evidence[m] for m in conflict.members]
        if conflict.kind is ConflictKind.STANCE:
            return self._stance(conflict, members)
        return self._numeric(conflict, members, now=now)

    # ---------------------------------------------------------------------------- numeric
    def _numeric(self, conflict: Conflict, members: list[Evidence], *, now: datetime) -> Resolution:
        case = Case(members, frozenset(conflict.cause_candidates))
        decision = self._rules.decide(case)
        chosen = sorted(decision.chosen, key=rank_key)
        chosen_ids = {m.evidence_id for m in chosen}
        for m in members:
            if (
                m.evidence_id not in chosen_ids
                and m.evidence_id not in case.superseded
                and m.evidence_id not in case.rejected
            ):
                case.rejected[m.evidence_id] = "set aside by the rules"
        confidence, how = self._confidence(decision, chosen, members, now)
        residual = self._residual(conflict, decision, case, members)
        subject = f"{conflict.entity_id} {conflict.metric} for {period_of(members[0]).fiscal_label}"
        disclosure = self._disclose(conflict, decision, case, chosen, members, subject, residual)
        rationale = (
            f"Conflict {conflict.conflict_id}: {len(members)} records, largest difference "
            f"{self._percent(conflict)}; causes proposed by detection: "
            f"{', '.join(c.value for c in conflict.cause_candidates)}. "
            + " ".join(case.log)
            + f" Concluded by {decision.method.value} (cause {decision.cause.value}). "
            + self._accounted(case)
            + f"Confidence: {how}."
        )
        return Resolution(
            conflict_id=conflict.conflict_id,
            method=decision.method,
            cause=decision.cause,
            chosen_evidence=tuple(m.evidence_id for m in chosen),
            rejected_evidence=tuple(sorted(case.rejected)),
            superseded_evidence=tuple(sorted(case.superseded)),
            rationale=_fit(rationale),
            residual_uncertainty=residual,
            disclosure_text=_fit(disclosure),
            confidence=confidence,
        )

    @staticmethod
    def _accounted(case: Case) -> str:
        """Say why each record that was not chosen was set aside (the audit trail per record)."""
        parts = [f"{i} ({why})" for i, why in sorted(case.superseded.items())]
        text = f"Superseded: {'; '.join(parts)}. " if parts else ""
        parts = [f"{i} ({why})" for i, why in sorted(case.rejected.items())]
        return text + (f"Set aside: {'; '.join(parts)}. " if parts else "")

    @staticmethod
    def _percent(conflict: Conflict) -> str:
        diff = conflict.max_relative_difference
        return "of unknown size" if diff is None else f"{float(diff) * 100:.1f}%"

    def _confidence(
        self, decision: Decision, chosen: list[Evidence], members: list[Evidence], now: datetime
    ) -> tuple[float, str]:
        scored = [
            (
                m,
                self._conf.score(
                    m,
                    independent_origins=independent_support(m, members, self._origins, self._cmp),
                    now=now,
                ),
            )
            for m in chosen
        ]
        if decision.method in {
            ResolutionMethod.RANGE_REPORTED,
            ResolutionMethod.SCOPE_SEPARATED,
            ResolutionMethod.PERIOD_SEPARATED,
        }:
            item, worst = min(scored, key=lambda t: t[1].value)
            if decision.method is ResolutionMethod.RANGE_REPORTED:
                factor = self._cfg.confidence.range_factor
                return worst.value * factor, f"{item.evidence_id}: {worst.describe()}, x {factor}"
            return worst.value, f"weakest figure {item.evidence_id}: {worst.describe()}"
        item, best = scored[0]
        return best.value, f"{item.evidence_id}: {best.describe()}"

    # --------------------------------------------------------------------------- residual
    def _residual(
        self, conflict: Conflict, decision: Decision, case: Case, members: list[Evidence]
    ) -> str | None:
        method = decision.method
        diff = self._percent(conflict)
        if method is ResolutionMethod.SCOPE_SEPARATED:
            return "Whether the figures measure the same thing could not be confirmed."
        if method is ResolutionMethod.RANGE_REPORTED:
            return (
                f"The sources differ by up to {diff} with no identified cause and no basis for "
                "preferring one; the true value is unknown within the range."
            )
        if method is ResolutionMethod.HIGHEST_TIER:
            text = f"The cause of the {diff} difference was not identified."
            by_id = {m.evidence_id: m for m in members}
            soft = [by_id[i] for i in case.rejected if by_id[i].source.tier >= 3]
            if soft:
                text += (
                    " A rejected figure came from a tier-3 or lower source (commentary or news); "
                    "a different measure or scope there (misattribution) was not ruled out."
                )
            return text
        if method is ResolutionMethod.RESTATEMENT_LATEST:
            undated = [i for i, why in case.rejected.items() if "which filing" in why]
            if undated:
                return (
                    f"{len(undated)} record(s) carry the earlier figure without saying which "
                    "filing they reflect, and were set aside."
                )
        return None

    # -------------------------------------------------------------------------- disclosure
    def _disclose(
        self,
        conflict: Conflict,
        decision: Decision,
        case: Case,
        chosen: list[Evidence],
        members: list[Evidence],
        subject: str,
        residual: str | None,
    ) -> str:
        limit = self._cfg.disclosure.max_listed
        by_id = {m.evidence_id: m for m in members}

        def many(items: Sequence[Evidence]) -> str:
            return listing([describe(m, self._origins) for m in items], limit)

        method = decision.method
        rejected = [by_id[i] for i in sorted(case.rejected)]
        superseded = [by_id[i] for i in sorted(case.superseded)]
        if method is ResolutionMethod.RECONCILED_UNITS:
            return render(
                method, subject=subject, chosen=describe(chosen[0], self._origins),
                rejected=many(rejected),
            )  # fmt: skip
        if method is ResolutionMethod.SCOPE_SEPARATED:
            return render(
                method, subject=subject, count=str(len(chosen)), chosen=many(chosen),
                unstated=self._unstated(chosen),
            )  # fmt: skip
        if method is ResolutionMethod.PERIOD_SEPARATED:
            dated = [
                f"{describe(m, self._origins)} as of {m.source.as_of or 'an unstated date'}"
                for m in chosen
            ]
            return render(method, subject=subject, chosen=listing(dated, limit))
        if method is ResolutionMethod.RESTATEMENT_LATEST:
            return render(
                method, subject=subject, chosen=describe(chosen[0], self._origins),
                rejected=many(superseded),
            )  # fmt: skip
        cause = residual or ""
        if method is ResolutionMethod.HIGHEST_TIER:
            return render(
                method, subject=subject, chosen=describe(chosen[0], self._origins),
                basis=decision.basis, rejected=many(rejected), cause=cause,
            )  # fmt: skip
        lo = min(chosen, key=canonical_value)
        hi = max(chosen, key=canonical_value)
        return render(
            method, subject=subject, low=format_value(lo), high=format_value(hi),
            chosen=many(chosen), cause=cause,
        )  # fmt: skip

    def _unstated(self, chosen: list[Evidence]) -> str:
        basis_known = any(m.gaap_basis is not None for m in chosen)
        scope_known = any(m.scope is not None for m in chosen)
        labels = [
            self._origins.for_provenance(m.source).label
            for m in chosen
            if (basis_known and m.gaap_basis is None) or (scope_known and m.scope is None)
        ]
        return ", ".join(sorted(set(labels))) or "one source"

    # ----------------------------------------------------------------------------- stance
    def _stance(self, conflict: Conflict, members: list[Evidence]) -> Resolution:
        subject = f"{conflict.entity_id} {conflict.topic or 'overall'} (stance)"
        sides = [
            f"{self._origins.for_provenance(m.source).label}, tier {m.source.tier}"
            f"{', ' + str(m.source.as_of) if m.source.as_of else ''}"
            for m in sorted(members, key=rank_key)
        ]
        residual = (
            f"The sources take opposite positions on {conflict.topic}; the evidence does not "
            "show which is right."
        )
        return Resolution(
            conflict_id=conflict.conflict_id,
            method=ResolutionMethod.UNRESOLVED,
            cause=ConflictCause.TRUE_DISAGREEMENT,
            rationale=_fit(
                f"Conflict {conflict.conflict_id}: a qualitative conflict has no value to choose, "
                "so the tier rule does not apply and the positions are presented side by side. "
                f"Records: {', '.join(m.evidence_id for m in members)}."
            ),
            residual_uncertainty=residual,
            disclosure_text=_fit(
                render(
                    ResolutionMethod.UNRESOLVED,
                    subject=subject,
                    chosen=listing(sides, self._cfg.disclosure.max_listed),
                )
            ),
            confidence=self._cfg.confidence.unresolved_confidence,
        )
