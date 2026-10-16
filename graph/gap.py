"""The gap check: a pure decision over the coverage checklist (P25, P26; PRD §57, ERR-005).

Given the plan, what has run and what the budget allows, decide one of: keep going, replan, or stop
and synthesize with every uncovered section disclosed. No I/O, no clock, no model - a function of
its arguments, so each branch is a table-driven unit test.

This is the **coverage and bounds core** of the gap checker (ADR-083, ADR-088): it honours the
executor's replan request and the budget, asks for a replan over a coverage gap when a failed step
still has an untried tool, and accepts one more reason from the caller (``extra_replan``: change
signals and the reflection pass, ``graph/gap_*.py``). It applies the ``max_replans`` bound to every
reason alike. *Which* steps would close a gap is decided outside it (P26); a gap nothing can fix is
disclosed rather than guessed at.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import NamedTuple

from agent.degradation import GENERIC_GAP_TRIED
from agent.exec_models import StepRun
from agent.exec_plan import coverage_report
from agent.guards import CoverageReport, SectionState
from ara.models.enums import CoverageState, ReportSection, StepStatus
from ara.models.evidence import ToolCallRecord
from ara.models.planning import ResearchPlan
from ara.models.report import DegradationNote
from graph.config import RoutingConfig
from graph.progress import pending_steps, retryable_failures

__all__ = ["GapDecision", "check_gaps", "gap_notes", "stopped_early"]

_COVERAGE = {
    SectionState.SATISFIED: CoverageState.COMPLETE,
    SectionState.GAP_DISCLOSED: CoverageState.DISCLOSED_GAP,
    SectionState.PENDING: CoverageState.MISSING,
}


class GapDecision(NamedTuple):
    """What the gap checker concluded."""

    report: CoverageReport
    coverage: dict[str, CoverageState]
    replan_reason: str | None
    degrade_reason: str | None
    notes: tuple[DegradationNote, ...]


def gap_notes(
    sections: Sequence[str], why: str, reasons: Mapping[str, str] | None = None
) -> tuple[DegradationNote, ...]:
    """One disclosed gap per section the research could not cover (PRD §54, §57).

    ``reasons`` gives a section its own recorded cause (a failed step's error); ``why`` covers
    the rest.
    """
    return tuple(
        DegradationNote(
            section=ReportSection(section),
            cause=(reasons or {}).get(section, why),
            tried=(GENERIC_GAP_TRIED,),
            impact=f"the {section} section cannot be written from gathered evidence",
            user_suggestion="Re-run with more budget or supply a source for this section.",
        )
        for section in sections
    )


def stopped_early(why: str) -> DegradationNote:
    """The disclosure for a run cut short, so it reaches the report even with no gap section."""
    return DegradationNote(
        section=ReportSection.DATA_LIMITATIONS,
        cause=why,
        tried=("the research loop ran until the stated limit stopped it",),
        impact="steps that had not run were not attempted, so coverage is lower than planned",
        user_suggestion="Re-run with a larger budget or a narrower request.",
    )


def check_gaps(
    *,
    plan: ResearchPlan,
    required: Sequence[str],
    composed: Sequence[str],
    report_tool: str,
    status: Mapping[str, StepStatus],
    runs: Sequence[StepRun],
    calls: Sequence[ToolCallRecord],
    last: StepRun | None,
    replans: int,
    routing: RoutingConfig,
    budget_reason: str | None,
    steps_left: int | None,
    already_degraded: str | None = None,
    extra_replan: str | None = None,
) -> GapDecision:
    """Decide the next move after a step.

    Args:
        plan: The current plan.
        required: The template's required sections.
        composed: Sections the report step writes itself.
        report_tool: The report step's tool id.
        status: Step statuses so far.
        runs: Every step run so far.
        calls: Every logical tool call so far.
        last: The run of the step that just finished, if any.
        replans: How many replans have happened.
        routing: The loop bounds.
        budget_reason: Why the budget forbids more work now, or ``None``.
        steps_left: Steps the budget still allows, or ``None`` when unlimited.
        already_degraded: A degrade reason an earlier node set; it is kept, not overwritten.
        extra_replan: A reason to revise the plan that the executor did not raise: a change signal
            (restatement, segment change, new entity) or the reflection pass's extra steps (P26).
            It ranks below the executor's own request and above the retry of a failed step, and is
            subject to the same ``max_replans`` bound.
    """
    report = coverage_report(plan, required, composed, report_tool, status, runs=runs)
    coverage = {s.section: _COVERAGE[s.state] for s in report.sections}
    pending = pending_steps(plan, status, report_tool)
    uncovered = [s.section for s in report.sections if s.state is not SectionState.SATISFIED]
    recorded = {s.section: s.note for s in report.sections if s.note and s.section in uncovered}

    degrade = already_degraded or budget_reason
    if degrade is None and pending and steps_left == 0:
        degrade = "the step limit for this run was reached"

    replan: str | None = None
    if degrade is None:
        if last is not None and last.replan_requested:
            replan = last.replan_reason or "the executor asked for a replan"
        elif extra_replan:
            replan = extra_replan
        elif not pending and uncovered:
            fixable = retryable_failures(plan, status, calls)
            if fixable:
                replan = (
                    f"sections {', '.join(uncovered)} are uncovered; "
                    f"retry {', '.join(fixable)} with another tool"
                )
    if replan is not None and replans >= routing.max_replans:
        degrade = f"replan bound reached ({routing.max_replans}): {replan}"
        replan = None

    notes: tuple[DegradationNote, ...] = ()
    if degrade is not None and degrade != already_degraded:
        notes = (stopped_early(degrade),)
    if uncovered and (degrade is not None or (not pending and replan is None)):
        why = degrade or "no step produced evidence for the section and none can be retried"
        notes = (*notes, *gap_notes(uncovered, why, recorded))
        coverage = {**coverage, **dict.fromkeys(uncovered, CoverageState.DISCLOSED_GAP)}
    return GapDecision(report, coverage, replan, degrade, notes)
