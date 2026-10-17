"""A finished run as the evaluator reads it, and the report the evaluator writes (P38).

The evaluator reads only what a run left on disk (``report.md``, ``state.json``, ``trace.jsonl``,
P37), so a run can be evaluated long after it ended, on another machine, or by a different version
of the engines. Nothing here imports the graph: the state is read as JSON, and a metric engine
that needs a typed record validates the part it reads.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from pydantic import Field

from ara.errors import EvaluationError
from ara.models.base import AraModel
from ara.models.enums import MetricID
from ara.models.runtime import MetricResult
from ara.tracing import Span
from evaluation.attribution_models import Attribution
from evaluation.badges import BadgeOutcome
from evaluation.benchmarks.results import BenchmarkReport
from evaluation.judge_models import JudgeVerdict
from evaluation.scoring import ChallengeScore

__all__ = [
    "EvaluationReport",
    "MetricOutcome",
    "OutcomeStatus",
    "RunArtifacts",
    "RunFacts",
    "load_run",
]

REPORT_FILE: Final[str] = "report.md"
STATE_FILE: Final[str] = "state.json"
TRACE_FILE: Final[str] = "trace.jsonl"


@dataclass(frozen=True, slots=True)
class RunArtifacts:
    """The three files of a run, parsed."""

    directory: Path
    report_markdown: str
    state: Mapping[str, Any]
    spans: tuple[Span, ...]


class OutcomeStatus(StrEnum):
    """What became of a metric in this evaluation."""

    COMPUTED = "computed"
    PENDING = "pending"
    """No engine exists yet (automated: P39, judge: P40); the value is ``None`` with the reason."""
    NOT_AVAILABLE = "not_available"
    """An engine ran and the metric cannot be computed for this run (the reason says why)."""


class MetricOutcome(AraModel):
    """One metric's result with its place in the evaluation."""

    result: MetricResult
    name: str
    kind: str
    status: OutcomeStatus
    pending_prompt: str | None = None
    judge: JudgeVerdict | None = None
    """The judge's verdict: the source of a judge metric's value, or the companion review of an
    auto+judge metric (whose value stays the automated one, P40)."""


class RunFacts(AraModel):
    """What identifies the run being evaluated."""

    directory: str
    session_id: str | None
    mode: str | None
    template: str | None
    query: str | None
    claims: int
    evidence: int
    tool_calls: int
    spans: int


class EvaluationReport(AraModel):
    """The evaluation of one run (``metrics.json``)."""

    generated_at: datetime
    run: RunFacts
    challenge: int | None
    outcomes: tuple[MetricOutcome, ...]
    score: ChallengeScore | None
    score_note: str | None = None
    badges: tuple[BadgeOutcome, ...] = ()
    notes: tuple[str, ...] = Field(default=())
    benchmark: BenchmarkReport | None = None
    """The comparison with the company's gold summary (P41), when it was asked for."""
    attribution: Attribution | None = None
    """Where the report's accuracy and insight come from (P41), when it was asked for."""

    def outcome(self, metric: MetricID) -> MetricOutcome:
        """Return the outcome for ``metric``."""
        return next(o for o in self.outcomes if o.result.metric_id is metric)

    def counts(self) -> dict[str, int]:
        """Return how many metrics are computed, pending and not available."""
        tally = {s.value: 0 for s in OutcomeStatus}
        for item in self.outcomes:
            tally[item.status.value] += 1
        return tally


def load_run(directory: Path) -> RunArtifacts:
    """Read a run directory.

    Raises:
        ara.errors.EvaluationError: A file is missing or does not parse; every problem is listed.
    """
    problems: list[str] = []
    paths = {name: directory / name for name in (REPORT_FILE, STATE_FILE, TRACE_FILE)}
    for name, path in paths.items():
        if not path.is_file():
            problems.append(f"{name} is missing")
    if problems:
        raise EvaluationError(
            f"{directory} is not a finished run: " + "; ".join(problems),
            context={"directory": str(directory)},
        )
    try:
        state = json.loads(paths[STATE_FILE].read_text(encoding="utf-8"))
    except ValueError as exc:
        raise EvaluationError(f"{STATE_FILE} is not valid JSON: {exc}") from exc
    if not isinstance(state, dict):
        raise EvaluationError(f"{STATE_FILE} does not hold a state object")
    spans: list[Span] = []
    for number, line in enumerate(paths[TRACE_FILE].read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            spans.append(Span.from_line(line))
        except ValueError as exc:
            raise EvaluationError(
                f"{TRACE_FILE} line {number} is not a span: {str(exc)[:200]}"
            ) from exc
    return RunArtifacts(
        directory, paths[REPORT_FILE].read_text(encoding="utf-8"), state, tuple(spans)
    )
