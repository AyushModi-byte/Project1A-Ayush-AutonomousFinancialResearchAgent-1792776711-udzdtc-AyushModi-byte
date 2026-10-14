"""Score the conflict engine against the labelled cases (P28 acceptance).

``evaluate`` runs every case in ``tests/fixtures/conflicts/labelled.yaml`` through a fresh
:class:`~synthesis.engine.ConflictEngine` and compares what it found with the label. Precision and
recall are over the *conflict / no-conflict* decision per case (the unit the specification talks
about); the cause, finding, flag and stance checks are reported separately because they answer
different questions. ``scripts/eval_conflicts.py`` writes the numbers to ``results/``; the test
asserts the thresholds in :data:`THRESHOLDS`.
"""

from __future__ import annotations

from typing import Any, Final

from pydantic import Field

from ara.models.base import AraModel
from ara.models.enums import ConflictKind
from ara.models.evidence import Evidence
from synthesis.engine import ConflictEngine
from tests.unit.conflict_support import load_cases, make_evidence

__all__ = ["THRESHOLDS", "EvalReport", "build_evidence", "evaluate"]

#: Minimums the labelled set must reach. Set before the first run (see docs/synthesis.md); they
#: are about the decision, because a missed conflict and an invented one cost differently: a
#: false conflict only adds a disclosure, a missed one lets two numbers sit side by side unflagged.
THRESHOLDS: Final[dict[str, float]] = {
    "precision": 0.95,
    "recall": 0.90,
    "cause_accuracy": 0.85,
    "finding_recall": 0.90,
    "flag_accuracy": 0.90,
}


class EvalReport(AraModel):
    """Counts and rates from one scored run."""

    cases: int
    true_positive: int
    false_positive: int
    false_negative: int
    true_negative: int
    precision: float
    recall: float
    cause_accuracy: float
    cause_cases: int
    finding_recall: float
    finding_cases: int
    flag_accuracy: float
    flag_cases: int
    stance_cases: int
    stance_correct: int
    mismatches: tuple[str, ...] = Field(default=())


def build_evidence(case: dict[str, Any]) -> list[Evidence]:
    """Build a case's evidence records."""
    out: list[Evidence] = []
    for spec in case["evidence"]:
        fields = dict(spec)
        evidence_id = fields.pop("id")
        value = fields.pop("value", "100")
        out.append(make_evidence(evidence_id, None if value is None else str(value), **fields))
    return out


def _rate(hit: int, total: int) -> float:
    return 1.0 if total == 0 else hit / total


async def evaluate(cases: list[dict[str, Any]] | None = None) -> EvalReport:
    """Score the engine on ``cases`` (default: the shipped labelled set)."""
    engine = ConflictEngine()
    tp = fp = fn = tn = 0
    cause_hit = cause_n = finding_hit = finding_n = flag_hit = flag_n = 0
    stance_n = stance_ok = 0
    mismatches: list[str] = []
    for case in cases if cases is not None else load_cases():
        result = await engine.detect(build_evidence(case))
        expect = case["expect"]
        predicted = bool(result.conflicts)
        wanted = bool(expect["conflict"])
        tp += predicted and wanted
        fp += predicted and not wanted
        fn += wanted and not predicted
        tn += (not predicted) and (not wanted)
        if predicted != wanted:
            mismatches.append(f"{case['id']}: expected conflict={wanted}, got {predicted}")
        if "cause" in expect:
            cause_n += 1
            causes = {c.value for conflict in result.conflicts for c in conflict.cause_candidates}
            if expect["cause"] in causes:
                cause_hit += 1
            else:
                mismatches.append(f"{case['id']}: cause {expect['cause']} not in {sorted(causes)}")
        if "finding" in expect:
            finding_n += 1
            kinds = {f.kind for f in result.findings}
            if expect["finding"] in kinds:
                finding_hit += 1
            else:
                mismatches.append(f"{case['id']}: finding {expect['finding']} not in {kinds}")
        if "flagged" in expect:
            flag_n += 1
            if any(c.flagged for c in result.conflicts) == bool(expect["flagged"]):
                flag_hit += 1
            else:
                mismatches.append(f"{case['id']}: flagged expected {expect['flagged']}")
        if expect.get("stance"):
            stance_n += 1
            if any(c.kind is ConflictKind.STANCE for c in result.conflicts):
                stance_ok += 1
            else:
                mismatches.append(f"{case['id']}: expected a stance conflict")
    return EvalReport(
        cases=tp + fp + fn + tn,
        true_positive=tp,
        false_positive=fp,
        false_negative=fn,
        true_negative=tn,
        precision=_rate(tp, tp + fp),
        recall=_rate(tp, tp + fn),
        cause_accuracy=_rate(cause_hit, cause_n),
        cause_cases=cause_n,
        finding_recall=_rate(finding_hit, finding_n),
        finding_cases=finding_n,
        flag_accuracy=_rate(flag_hit, flag_n),
        flag_cases=flag_n,
        stance_cases=stance_n,
        stance_correct=stance_ok,
        mismatches=tuple(mismatches),
    )
