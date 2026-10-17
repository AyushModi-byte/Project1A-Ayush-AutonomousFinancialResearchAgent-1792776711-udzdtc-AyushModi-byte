"""Pairwise judging of a report against the gold summary (P41; PRD §65, §66).

The judge sees two anonymous summaries of one company and says which is better. The report is shown
first in the even samples and second in the odd ones (four samples, two in each order), so a
preference for a position gives equal high and low preferences and the median stays neutral. A value
needs at least one valid sample in each order. The value is the median preference on a 1-5 scale
where 5 means the report is much better
than the gold summary, 3 equal and 1 much worse. Identity redaction, tag neutralisation, the
instruction flag and the cache are the P40 judge's (:mod:`evaluation.judge`).
"""

from __future__ import annotations

import hashlib
import json
import statistics

from ara.errors import AraError
from ara.models.base import AraModel
from evaluation.judge import SYSTEM_PROMPT, JudgeCache, MemoryJudgeCache, prepare
from evaluation.judge_models import JudgeModel
from evaluation.rubric import JudgeSettings, load_rubrics

__all__ = ["PairwiseJudge", "PairwiseVerdict"]

_TASK = (
    "Two analysts each wrote a summary of the same company. Decide which is the better research "
    "summary: more accurate on the facts both state, more complete on what matters to an "
    "investor, clearer, and honest about what is unknown. Do not prefer a summary for its length "
    "or its position. Score from 1 to 5: 1 = A is much better, 2 = A is somewhat better, "
    "3 = about equal, 4 = B is somewhat better, 5 = B is much better. Put in items the passages "
    "(quoted exactly from either summary) that decided your score."
)


class PairwiseVerdict(AraModel):
    """The median preference for the report over the gold summary."""

    value: float | None
    reason_if_none: str | None = None
    preferences: tuple[float, ...] = ()
    """Each valid sample on the report-versus-gold scale (5 = the report is much better)."""
    models: tuple[str, ...] = ()
    failed_samples: tuple[str, ...] = ()
    injection_flags: tuple[str, ...] = ()
    rationale: str = ""


class PairwiseJudge:
    """Compares two texts with an injected model and cache."""

    def __init__(
        self,
        model: JudgeModel,
        settings: JudgeSettings | None = None,
        cache: JudgeCache | None = None,
        *,
        samples: int = 4,
        min_valid: int = 2,
    ) -> None:
        self._model = model
        self._settings = settings or load_rubrics().settings
        self._cache: JudgeCache = cache if cache is not None else MemoryJudgeCache()
        self._samples = samples
        self._min_valid = min_valid

    def compare(self, report_text: str, gold_text: str) -> PairwiseVerdict:
        """Return the verdict for ``report_text`` against ``gold_text``."""
        half = self._settings.max_input_chars // 2
        report = prepare(report_text, self._settings)
        gold = prepare(gold_text, self._settings)
        prefs: list[float] = []
        orders: set[bool] = set()
        models: list[str] = []
        failed: list[str] = []
        rationale = ""
        for sample in range(self._samples):
            report_first = sample % 2 == 0
            first, second = (report, gold) if report_first else (gold, report)
            prompt = (
                f"{_TASK}\n\n<document>\nSUMMARY A\n{first.text[:half]}\n\nSUMMARY B\n"
                f"{second.text[:half]}\n</document>"
            )
            key = hashlib.sha256(
                json.dumps(
                    ["pairwise", SYSTEM_PROMPT, prompt, self._model.identity(sample), sample]
                ).encode("utf-8")
            ).hexdigest()
            completion = self._cache.get(key)
            if completion is None:
                try:
                    completion = self._model.complete(SYSTEM_PROMPT, prompt, sample=sample)
                except AraError as exc:
                    failed.append(f"sample {sample}: {exc.message[:160]}")
                    continue
                self._cache.put(key, completion)
            score = completion.reply.score
            if not 1 <= score <= 5:
                failed.append(f"sample {sample}: the score {score} is outside 1-5")
                continue
            prefs.append(float(6 - score if report_first else score))
            orders.add(report_first)
            models.append(completion.model)
            rationale = rationale or completion.reply.rationale
        flags = tuple(dict.fromkeys((*report.injection_flags, *gold.injection_flags)))
        common = {
            "preferences": tuple(prefs),
            "models": tuple(dict.fromkeys(models)),
            "failed_samples": tuple(failed),
            "injection_flags": flags,
            "rationale": rationale,
        }
        if len(prefs) < self._min_valid or len(orders) < 2:
            reason = (
                f"{len(prefs)} of {self._samples} pairwise samples were valid "
                f"(at least {self._min_valid}, in both orders, are needed): " + "; ".join(failed)
            )
            return PairwiseVerdict(value=None, reason_if_none=reason[:500], **common)  # type: ignore[arg-type]
        return PairwiseVerdict(value=float(statistics.median(prefs)), **common)  # type: ignore[arg-type]
