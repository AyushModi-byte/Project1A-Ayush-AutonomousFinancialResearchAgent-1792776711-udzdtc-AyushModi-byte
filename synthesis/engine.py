"""The conflict-detection engine (P28; PRD §35-§37; Blueprint §8 steps 1-3).

``ConflictEngine.detect`` takes the run's :class:`~ara.models.evidence.Evidence` and returns a
:class:`~synthesis.conflict_models.DetectionResult`:

1. group numeric evidence by (entity, metric, period label) - a group with one record is a missing
   period or a single source, **not** a conflict;
2. split each group into comparable buckets (period convention, unit, currency, scope, basis) and
   record what was set apart as a finding instead of a conflict;
3. in each bucket, compare every pair against the tolerance (the audited value is the reference
   where there is one; the printed precision of a figure widens the tolerance to its rounding);
4. a bucket with a pair beyond tolerance is a :class:`~ara.models.synthesis.Conflict`, carrying its
   cause candidates (restatement, scale slip, definition, temporal) and, above the flag threshold,
   a flag;
5. qualitative conflicts between sentiment and text sources, by stance.

Nothing here decides which value is right and nothing averages: that is resolution (P29). The
engine is deterministic and order-independent, and the conflict ids are derived from the members, so
detecting twice over the same evidence yields the same conflicts.
"""

from __future__ import annotations

from decimal import Decimal
from hashlib import sha256

from ara.models.enums import ConflictKind
from ara.models.evidence import Evidence
from ara.models.synthesis import Conflict
from synthesis.conflict_causes import diagnose
from synthesis.conflict_config import ConflictConfig, load_conflict_config
from synthesis.conflict_groups import Bucket, comparable_buckets, group_numeric
from synthesis.conflict_models import ComparabilityFinding, DetectionResult
from synthesis.conflict_stance import StanceClassifier, detect_stance_conflicts
from synthesis.conflict_values import (
    canonical_value,
    period_of,
    relative_difference,
    rounding_half_width,
)

__all__ = ["ConflictEngine"]


class _Pair:
    """The comparison of two records: how far apart they are and whether that is a disagreement."""

    __slots__ = ("difference", "disagrees", "tolerance")

    def __init__(self, difference: Decimal | None, tolerance: Decimal, disagrees: bool) -> None:
        self.difference = difference
        self.tolerance = tolerance
        self.disagrees = disagrees


class ConflictEngine:
    """Detect conflicts and comparability differences in a set of evidence.

    Args:
        config: The loaded ``config/conflict.yaml`` (loaded from the project when omitted).
        classifier: Stance classifier for text sources; without one only sentiment records are
            checked for stance conflicts and the result says the text path was skipped.
    """

    def __init__(
        self, config: ConflictConfig | None = None, classifier: StanceClassifier | None = None
    ) -> None:
        self._config = config or load_conflict_config()
        self._classifier = classifier

    # --------------------------------------------------------------------------- one pair
    def _compare(self, a: Evidence, b: Evidence) -> _Pair:
        cfg = self._config.quantitative
        va, vb = canonical_value(a), canonical_value(b)
        if a.source.tier != b.source.tier:
            better, worse = (a, b) if a.source.tier < b.source.tier else (b, a)
            ref, value = canonical_value(better), canonical_value(worse)
        else:
            ref, value = (va, vb) if abs(va) >= abs(vb) else (vb, va)
        tolerance = Decimal(str(cfg.tolerance))
        if cfg.rounding_allowance and ref != 0:
            half_a = rounding_half_width(a.quantity) if a.quantity else None
            half_b = rounding_half_width(b.quantity) if b.quantity else None
            if half_a is not None and half_b is not None:
                tolerance = max(tolerance, (half_a + half_b) / abs(ref))
        difference = relative_difference(value, ref)
        return _Pair(difference, tolerance, difference is None or difference > tolerance)

    def _evaluate(self, bucket: Bucket) -> tuple[Conflict | None, bool]:
        """Return the conflict in ``bucket`` (or None) and whether the bucket agreed."""
        cfg = self._config.quantitative
        members = sorted(bucket.members, key=lambda e: e.evidence_id)
        worst: _Pair | None = None
        for i, a in enumerate(members):
            for b in members[i + 1 :]:
                pair = self._compare(a, b)
                if pair.disagrees and (
                    worst is None
                    or pair.difference is None
                    or (worst.difference is not None and pair.difference > worst.difference)
                ):
                    worst = pair
        if worst is None:
            return None, True
        flag = Decimal(str(cfg.flag_threshold))
        diagnosis = diagnose(
            members,
            cfg,
            tolerance=worst.tolerance,
            unstated=bucket.basis_unstated or bucket.scope_unstated,
        )
        first = members[0]
        ids = tuple(m.evidence_id for m in members)
        digest = sha256("|".join(("num", *self._key(first), *ids)).encode()).hexdigest()[:10]
        return (
            Conflict(
                conflict_id=f"cf_{digest}",
                kind=ConflictKind.QUANTITATIVE,
                entity_id=first.entity_id or "",
                metric=first.metric or "",
                period=period_of(first),
                members=ids,
                cause_candidates=diagnosis.causes,
                detected_by="numeric_tolerance",
                max_relative_difference=worst.difference,
                tolerance_applied=worst.tolerance,
                flagged=worst.difference is None or worst.difference > flag,
                notes=diagnosis.notes,
            ),
            False,
        )

    @staticmethod
    def _key(item: Evidence) -> tuple[str, str, str]:
        return (
            item.entity_id or "",
            item.metric or "",
            item.period.fiscal_label if item.period else "",
        )

    # ----------------------------------------------------------------------- the whole set
    def _keep_finding(self, finding: ComparabilityFinding, by_id: dict[str, Evidence]) -> bool:
        """Scope and basis findings matter only when the values actually differ."""
        if finding.kind in {"unit", "currency", "period"}:
            return True
        values = [by_id[m] for m in finding.members]
        pairs = (self._compare(a, b) for i, a in enumerate(values) for b in values[i + 1 :])
        return any(p.disagrees for p in pairs)

    def detect_numeric(self, evidence: list[Evidence]) -> DetectionResult:
        """Detect quantitative conflicts and comparability findings; no model is involved."""
        by_id = {e.evidence_id: e for e in evidence}
        grouped = group_numeric(evidence)
        findings: list[ComparabilityFinding] = []
        conflicts: list[Conflict] = []
        examined = agreeing = single = 0
        for key in sorted(grouped.groups):
            members = grouped.groups[key]
            if len(members) < 2:
                single += 1
                continue
            for bucket in comparable_buckets(key, members, findings):
                if len(bucket.members) < 2:
                    continue
                examined += 1
                conflict, agreed = self._evaluate(bucket)
                agreeing += agreed
                if conflict is not None:
                    conflicts.append(conflict)
        kept = tuple(f for f in findings if self._keep_finding(f, by_id))
        notes = (
            (
                f"{grouped.skipped_no_entity} numeric record(s) have no entity or metric "
                "and were not compared",
            )
            if grouped.skipped_no_entity
            else ()
        )
        return DetectionResult(
            conflicts=tuple(sorted(conflicts, key=lambda c: c.conflict_id)),
            findings=kept,
            groups_examined=examined,
            groups_agreeing=agreeing,
            single_record_groups=single,
            notes=notes,
        )

    async def detect(self, evidence: list[Evidence]) -> DetectionResult:
        """Detect quantitative and stance conflicts among ``evidence``."""
        numeric = self.detect_numeric(evidence)
        stance, notes = await detect_stance_conflicts(
            evidence,
            self._config.stance,
            self._classifier,
            doc_types=frozenset(self._config.stance.doc_types),
        )
        return numeric.model_copy(
            update={
                "conflicts": numeric.conflicts + tuple(stance),
                "notes": numeric.notes + tuple(notes),
            }
        )
