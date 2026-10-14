"""The ordered resolution rules (P29; PRD §38; Blueprint §8 steps 1-4).

A conflict reaches the rules with its members and its cause candidates (P28). The rules run in the
order the specification gives, and each one either *concludes* (returning a :class:`Decision`) or
sets members aside and passes the rest on:

1. **units** - a power-of-ten difference is a scale slip: the mis-scaled records are set aside, when
   the evidence says which side is right (a better tier, or more independent origins);
2. **temporal** - records of one period with different as-of dates are kept, each under its date;
3. **restatement** - the newest filing wins, older ones are superseded and the change is disclosed;
4. **definition** - a scope or basis that was not stated is a doubt about comparability: the figures
   are kept apart and labelled, not ranked;
5. **tier** - the highest tier wins; on equal tiers a primary origin beats a derived one, then the
   newer as-of date;
6. **range** - still tied: report the range of the tied figures. **Never an average.**

A restatement or scale slip is positive evidence and is more specific than an unstated definition
or a different as-of date, so those are tried first; the unstated definition then stops the tier
rule from papering over a doubt about what was measured. Whatever rule concludes names the cause.
The tier rule and the range are only reached for ``TRUE_DISAGREEMENT`` (the model forbids the tier
rule for a reconcilable cause). Every step that runs writes a line to the log, including the steps
that found nothing: the rationale shows what was checked, not only what decided.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ara.models.enums import ConflictCause, ResolutionMethod
from ara.models.evidence import Evidence
from ara.origins import OriginMap
from synthesis.conflict_compare import Comparator
from synthesis.conflict_config import QuantitativeConfig
from synthesis.conflict_values import canonical_value, is_scale_slip, rank_key, reference_of
from synthesis.independence import by_origin

__all__ = ["Case", "Decision", "Rules"]


@dataclass(slots=True)
class Case:
    """One conflict being resolved: who is still contending and what has been set aside."""

    members: list[Evidence]
    causes: frozenset[ConflictCause]
    live: list[Evidence] = field(default_factory=list)
    rejected: dict[str, str] = field(default_factory=dict)
    superseded: dict[str, str] = field(default_factory=dict)
    log: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Start with every member contending, best-ranked first."""
        if not self.live:
            self.live = sorted(self.members, key=rank_key)


@dataclass(frozen=True, slots=True)
class Decision:
    """What the rules concluded."""

    method: ResolutionMethod
    cause: ConflictCause
    chosen: tuple[Evidence, ...]
    basis: str = ""
    """Why this value over the others, for the tier rule's disclosure."""


def _stamp(item: Evidence) -> date | None:
    """Return the date the record describes: its own as-of, else its source as-of."""
    return item.as_of.date() if item.as_of else item.source.as_of


class Rules:
    """Run the ordered rules over a :class:`Case`."""

    def __init__(self, config: QuantitativeConfig, comparator: Comparator, origins: OriginMap):
        self._cfg = config
        self._cmp = comparator
        self._origins = origins

    # ------------------------------------------------------------------------------ helpers
    def clusters(self, items: list[Evidence]) -> list[list[Evidence]]:
        """Group ``items`` into clusters of mutually agreeing figures, best-ranked seed first."""
        clusters: list[list[Evidence]] = []
        for item in sorted(items, key=rank_key):
            for cluster in clusters:
                if self._cmp.agree(cluster[0], item):
                    cluster.append(item)
                    break
            else:
                clusters.append([item])
        return clusters

    def _origin_count(self, items: list[Evidence]) -> int:
        return len(by_origin(items, self._origins))

    # ------------------------------------------------------------------------------- the run
    def decide(self, case: Case) -> Decision:
        """Apply the rules in order and return the first conclusion (the range at the latest)."""
        for step in (self._units, self._temporal, self._restatement, self._definition, self._tier):
            decision = step(case)
            if decision is not None:
                return decision
        return self._range(case)

    # ------------------------------------------------------------------ 1. comparability: units
    def _units(self, case: Case) -> Decision | None:
        if ConflictCause.UNIT_OR_SCALE not in case.causes:
            case.log.append("1. Units: no sign of a unit or scale slip.")
            return None
        ref = reference_of(case.live)
        ref_value = canonical_value(ref)
        ref_support = [m for m in case.live if self._cmp.agree(ref, m)]
        slipped = [
            m
            for m in case.live
            if m is not ref
            and is_scale_slip(canonical_value(m), ref_value, slack=self._cfg.scale_slip_slack)
        ]
        confirmed = []
        for m in slipped:
            m_support = [x for x in case.live if self._cmp.agree(m, x)]
            if ref.source.tier < m.source.tier or self._origin_count(ref_support) > (
                self._origin_count(m_support)
            ):
                confirmed.append(m)
        if not confirmed:
            case.log.append(
                "1. Units: values differ by a power of ten, but nothing says which side is "
                "mis-scaled (equal tier and equal support), so no scale correction was made."
            )
            return None
        for m in confirmed:
            case.rejected[m.evidence_id] = (
                "mis-scaled: differs by a power of ten from the better-supported value"
            )
            case.live.remove(m)
        case.log.append(
            f"1. Units: {', '.join(m.evidence_id for m in confirmed)} differ from "
            f"{ref.evidence_id} by a power of ten and the other side is better supported; "
            "set aside."
        )
        if len(self.clusters(case.live)) == 1:
            return Decision(
                ResolutionMethod.RECONCILED_UNITS, ConflictCause.UNIT_OR_SCALE, tuple(case.live)
            )
        return None

    # ------------------------------------------------------------------------ 2. temporal
    def _temporal(self, case: Case) -> Decision | None:
        if ConflictCause.TEMPORAL not in case.causes:
            case.log.append("2. Temporal: the records share one as-of date (or none is stated).")
            return None
        if ConflictCause.RESTATEMENT in case.causes:
            case.log.append(
                "2. Temporal: as-of dates differ, but filing dates and changed values point to a "
                "restatement, which is more specific; see step 3."
            )
            return None
        case.log.append("2. Temporal: the records carry different as-of dates; kept, each dated.")
        return Decision(ResolutionMethod.PERIOD_SEPARATED, ConflictCause.TEMPORAL, tuple(case.live))

    # --------------------------------------------------------------------- 3. restatement
    def _restatement(self, case: Case) -> Decision | None:
        if ConflictCause.RESTATEMENT not in case.causes:
            case.log.append("3. Restatement: no filing was reissued with a changed value.")
            return None
        dated = [m for m in case.live if m.filing_date is not None]
        links = {m.supersedes for m in case.live if m.supersedes}
        newest = max((m.filing_date for m in dated if m.filing_date), default=None)
        winners = [m for m in dated if m.filing_date == newest] or [
            m for m in case.live if m.supersedes
        ]
        if not winners:
            case.log.append(
                "3. Restatement: signalled, but no record names its filing; not applied."
            )
            return None
        lead = reference_of(winners)
        superseded: dict[str, str] = {}
        rejected: dict[str, str] = {}
        for m in case.live:
            if m in winners or self._cmp.agree(lead, m):
                continue
            older = m.filing_date is not None and newest is not None and m.filing_date < newest
            if older or m.evidence_id in links:
                superseded[m.evidence_id] = f"superseded by {lead.evidence_id}"
            else:
                rejected[m.evidence_id] = (
                    "does not say which filing it reflects and disagrees with the latest one"
                )
        if not superseded:
            case.log.append(
                "3. Restatement: signalled, but no earlier figure disagrees with the latest; "
                "not applied."
            )
            return None
        case.superseded.update(superseded)
        case.rejected.update(rejected)
        gone = set(case.superseded) | set(case.rejected)
        case.live = [m for m in case.live if m.evidence_id not in gone]
        case.log.append(
            f"3. Restatement: the newest filing ({lead.evidence_id}"
            + (f", {newest.date().isoformat()}" if newest else "")
            + f") wins; superseded: {', '.join(sorted(case.superseded))}."
        )
        if len(self.clusters(case.live)) == 1:
            return Decision(
                ResolutionMethod.RESTATEMENT_LATEST, ConflictCause.RESTATEMENT, tuple(case.live)
            )
        return None

    # --------------------------------------------------------------------- 4. definition
    def _definition(self, case: Case) -> Decision | None:
        if ConflictCause.DEFINITION not in case.causes:
            case.log.append("4. Definition: every record states its scope and accounting basis.")
            return None
        case.log.append(
            "4. Definition: a record does not state its scope or basis, so the figures cannot be "
            "shown to measure the same thing; kept apart and labelled, not ranked."
        )
        return Decision(
            ResolutionMethod.SCOPE_SEPARATED, ConflictCause.DEFINITION, tuple(case.live)
        )

    # ------------------------------------------------------------------------- 5. tier
    def _top(self, case: Case) -> tuple[list[list[Evidence]], int]:
        clusters = self.clusters(case.live)
        best = min(min(m.source.tier for m in c) for c in clusters)
        return [c for c in clusters if min(m.source.tier for m in c) == best], best

    def _tier(self, case: Case) -> Decision | None:
        top, best = self._top(case)
        if len(top) == 1:
            case.log.append(f"5. Tier: the best source tier present is {best}, held by one value.")
            return self._pick(case, top[0], f"tier {best}, the most reliable source present")
        primary = [
            c
            for c in top
            if any(
                self._origins.for_provenance(m.source).is_primary
                for m in c
                if m.source.tier == best
            )
        ]
        if len(primary) == 1:
            case.log.append(
                f"5. Tier: several values at tier {best}; one is from a primary origin."
            )
            return self._pick(case, primary[0], f"tier {best}, from a primary origin")
        pool = primary or top
        dates = [max((d for m in c if (d := _stamp(m))), default=None) for c in pool]
        if all(d is not None for d in dates) and len({*dates}) == len(dates):
            winner = pool[dates.index(max(d for d in dates if d))]
            case.log.append(f"5. Tier: tied at tier {best}; the newer as-of date breaks the tie.")
            return self._pick(case, winner, f"tier {best}, with the newest as-of date")
        case.log.append(
            f"5. Tier: {len(pool)} values tie at tier {best} (same kind of origin, no newer "
            "as-of date); the tier rule cannot choose."
        )
        return None

    def _pick(self, case: Case, cluster: list[Evidence], basis: str) -> Decision:
        keep = {m.evidence_id for m in cluster}
        for m in case.live:
            if m.evidence_id not in keep:
                case.rejected[m.evidence_id] = f"disagrees with the value chosen on {basis}"
        case.live = list(cluster)
        return Decision(
            ResolutionMethod.HIGHEST_TIER,
            ConflictCause.TRUE_DISAGREEMENT,
            tuple(cluster),
            basis=basis,
        )

    # ------------------------------------------------------------------------- 6. range
    def _range(self, case: Case) -> Decision:
        top, best = self._top(case)
        tied = [m for c in top for m in c]
        keep = {m.evidence_id for m in tied}
        for m in case.live:
            if m.evidence_id not in keep:
                case.rejected[m.evidence_id] = f"below the tied tier-{best} values"
        case.live = tied
        case.log.append(f"6. Range: {len(top)} irreconcilable values tie; the range is reported.")
        return Decision(
            ResolutionMethod.RANGE_REPORTED, ConflictCause.TRUE_DISAGREEMENT, tuple(tied)
        )
