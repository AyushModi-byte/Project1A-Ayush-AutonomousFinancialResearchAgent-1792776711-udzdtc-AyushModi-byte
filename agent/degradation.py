"""The graceful-degradation protocol: say what is missing, why, and what to do (P36; PRD §54).

Source A4.3 asks for four things when a section cannot be completed: state which section is
incomplete and why, use the best information available, suggest what the user can do, and never
fabricate. :func:`build_degradation` turns what the run *recorded* - section coverage, the plan,
each step's calls and their error kinds, the circuit states - into a :class:`DegradationReport`:

* one :class:`~ara.models.report.DegradationNote` per incomplete section, with the section, the
  classified cause, the tools tried and how each ended, the impact, the suggestion (with places a
  person can look, by failed tool) and a non-positive confidence deduction;
* a completeness flag per section (``missing`` becomes ``disclosed_gap``; ``partial`` stays);
* a banner for every incomplete section and, when a *critical* section is incomplete, a caveat for
  the executive summary;
* the rule the drafter must follow for the gap sections, and the sections themselves, which the
  verifier uses to remove any claim written for one (``verification/gaps.py``).

Everything the reader is told is a statement about the run (what failed, with what error kind),
never a statement about the company. The report is a *view*: ``degradation_notes`` in the state
stays the raw event log, and the notes the gap checker wrote generically for a section the protocol
now explains better are left out of :attr:`DegradationReport.notes` (never lost: they remain in the
log).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final

from pydantic import Field

from agent.degradation_config import DegradationConfig, GapType, load_degradation_config
from agent.exec_models import StepRun
from ara.models.base import AraModel
from ara.models.enums import BreakerState, CoverageState, ReportSection, StepStatus
from ara.models.evidence import ToolCallRecord
from ara.models.planning import ResearchPlan
from ara.models.report import DegradationNote
from tools.report_models import ReportGeneratorArgs

__all__ = [
    "GENERIC_GAP_TRIED",
    "WEAK_SECTION_TRIED",
    "DegradationReport",
    "SectionDegradation",
    "build_degradation",
    "load_degradation_config",
    "partial_report_args",
]

#: ``DegradationNote.tried`` of the generic note the gap checker writes for an uncovered section.
GENERIC_GAP_TRIED: Final[str] = "the plan's steps for this section were run, skipped or failed"
#: ... and of the note written for a section resting on weak evidence.
WEAK_SECTION_TRIED: Final[str] = (
    "the plan's steps ran and the self-reflection pass found no stronger source"
)
_SUPERSEDED: Final[frozenset[str]] = frozenset({GENERIC_GAP_TRIED, WEAK_SECTION_TRIED})
#: Written by the renderer from the run itself; never a content gap.
_DERIVED: Final[frozenset[ReportSection]] = frozenset(
    {
        ReportSection.DATA_LIMITATIONS,
        ReportSection.SOURCES,
        ReportSection.CONFIDENCE_AND_VERIFICATION,
    }
)
_REFUSED_KINDS: Final[frozenset[str]] = frozenset({"auth", "configuration"})


class SectionDegradation(AraModel):
    """One incomplete section: its flag, why, and what was tried."""

    section: ReportSection
    state: CoverageState
    gap_type: GapType
    tools_tried: tuple[str, ...] = ()
    confidence_delta: float = Field(le=0.0, ge=-1.0)
    note: DegradationNote


class DegradationReport(AraModel):
    """What the report must say about its own gaps."""

    sections: tuple[SectionDegradation, ...] = ()
    notes: tuple[DegradationNote, ...] = ()
    """The notes for the report: the protocol's, plus every other note the run recorded."""
    completeness: dict[str, CoverageState] = Field(default_factory=dict)
    banners: dict[str, str] = Field(default_factory=dict)
    """Section value to the line shown at the top of that section."""
    caveat: str | None = None
    """Shown above the executive summary when a critical section is incomplete."""
    gap_sections: tuple[str, ...] = ()
    """Sections with no content: no claim may be written for them."""
    partial_sections: tuple[str, ...] = ()
    confidence_delta: float = Field(default=0.0, le=0.0, ge=-1.0)
    drafter_rule: str = ""

    def notes_with(self, recorded: Sequence[DegradationNote]) -> tuple[DegradationNote, ...]:
        """Return this report's notes plus any later ``recorded`` note it does not already cover.

        Nodes after the synthesizer (the drafter, the reporter, the verifier) add notes of their
        own; a generic note for a section the protocol explained is still left out.
        """
        covered = {f.section for f in self.sections}
        later = tuple(
            n
            for n in recorded
            if n not in self.notes
            and not (n.section in covered and any(t in _SUPERSEDED for t in n.tried))
        )
        return (*self.notes, *later)

    @property
    def complete(self) -> bool:
        """Return True when no section is incomplete."""
        return not self.sections


def build_degradation(
    *,
    coverage: Mapping[str, CoverageState],
    plan: ResearchPlan | None,
    step_status: Mapping[str, StepStatus],
    step_runs: Mapping[str, StepRun],
    calls: Sequence[ToolCallRecord],
    circuit_state: Mapping[str, BreakerState],
    section_confidence: Mapping[str, str],
    notes: Sequence[DegradationNote],
    required: Sequence[str] = (),
    producers: Mapping[str, tuple[str, ...]] | None = None,
    has_evidence: bool = True,
    config: DegradationConfig | None = None,
) -> DegradationReport:
    """Build the report's account of its gaps from what the run recorded.

    Args:
        coverage: The gap checker's flag per section.
        plan: The current plan (a replan may have removed steps that already ran).
        step_status: Status of each step.
        step_runs: Each step's run, for the budget cut-off.
        calls: Every logical tool call, in order.
        circuit_state: The circuit states, for a gap caused by open circuits.
        section_confidence: Why a partial section is weak.
        notes: The notes the run recorded; generic ones the protocol explains better are dropped.
        required: The template's required sections. One the gap checker never judged (the report
            step writes it from the others) is a gap too when the run has no evidence at all:
            nothing can be written from nothing.
        producers: Section to the tools that produce it. A call whose step a replan removed is
            attributed to a section through this map.
        has_evidence: Whether the run produced any evidence record.
        config: ``config/degradation.yaml``.
    """
    cfg = config or load_degradation_config()
    findings: list[SectionDegradation] = []
    flags: dict[str, CoverageState] = dict(coverage)
    judged = dict(coverage)
    if not has_evidence:
        for key in required:
            if key not in judged and ReportSection(key) not in cfg.never_gaps:
                judged[key] = CoverageState.MISSING
    for key, state in judged.items():
        section = ReportSection(key)
        if section in _DERIVED or state in {CoverageState.COMPLETE, CoverageState.NOT_APPLICABLE}:
            continue
        flag = (
            CoverageState.PARTIAL if state is CoverageState.PARTIAL else CoverageState.DISCLOSED_GAP
        )
        flags[key] = flag
        findings.append(
            _section_finding(
                section,
                flag,
                plan,
                step_status,
                step_runs,
                calls,
                circuit_state,
                section_confidence.get(key),
                (producers or {}).get(key, ()),
                cfg,
            )
        )
    covered = {f.section for f in findings}
    kept = tuple(
        n for n in notes if not (n.section in covered and any(t in _SUPERSEDED for t in n.tried))
    )
    final_notes = (*kept, *(f.note for f in findings))
    gaps = tuple(f.section.value for f in findings if f.state is CoverageState.DISCLOSED_GAP)
    partial = tuple(f.section.value for f in findings if f.state is CoverageState.PARTIAL)
    caveat = _caveat(findings, cfg)
    banners = {f.section.value: _banner(f, cfg) for f in findings}
    if caveat is not None:
        banners[ReportSection.EXECUTIVE_SUMMARY.value] = caveat
    delta = max(sum(f.confidence_delta for f in findings), cfg.max_report_confidence_delta)
    return DegradationReport(
        sections=tuple(findings),
        notes=final_notes,
        completeness=flags,
        banners=banners,
        caveat=caveat,
        gap_sections=gaps,
        partial_sections=partial,
        confidence_delta=round(delta, 4),
        drafter_rule=cfg.drafter_rule.format(sections=", ".join(gaps)).strip() if gaps else "",
    )


def _section_finding(
    section: ReportSection,
    flag: CoverageState,
    plan: ResearchPlan | None,
    step_status: Mapping[str, StepStatus],
    step_runs: Mapping[str, StepRun],
    calls: Sequence[ToolCallRecord],
    circuit_state: Mapping[str, BreakerState],
    weak: str | None,
    producers: Sequence[str],
    cfg: DegradationConfig,
) -> SectionDegradation:
    in_plan = {s.step_id for s in (plan.steps if plan else ())}
    steps = [s.step_id for s in (plan.steps if plan else ()) if section.value in s.target_sections]
    # A replan can remove a step after it ran; its calls are still this section's attempts when the
    # tool is one that produces the section.
    mine = [
        c for c in calls if c.step_id in steps or (c.step_id not in in_plan and c.tool in producers)
    ]
    outcomes = _outcomes(mine)
    gap = (
        GapType.NOTHING_GATHERED
        if section is ReportSection.EXECUTIVE_SUMMARY
        else _classify(flag, steps, step_status, step_runs, mine, circuit_state)
    )
    text = cfg.gap_types[gap]
    values = {
        "section": section.value.replace("_", " "),
        "tools": ", ".join(outcomes) or "no tool was called",
        "detail": (weak or "some sources answered, others did not")[:200],
    }
    tried = tuple(f"{tool}: {how}" for tool, how in outcomes.items()) or (
        ("every other section was attempted and none produced evidence",)
        if gap is GapType.NOTHING_GATHERED
        else ("no tool was called for this section",)
    )
    delta = text.confidence_delta
    note = DegradationNote(
        section=section,
        cause=text.cause.format_map(values)[:500],
        tried=tried,
        impact=text.impact.format_map(values)[:1000],
        user_suggestion=_suggestion(text.suggestion, outcomes, cfg)[:1000],
        confidence_delta=delta,
    )
    return SectionDegradation(
        section=section,
        state=flag,
        gap_type=gap,
        tools_tried=tuple(outcomes),
        confidence_delta=delta,
        note=note,
    )


def _outcomes(calls: Sequence[ToolCallRecord]) -> dict[str, str]:
    """Return how each tool ended for these calls: its error kind, or that it answered."""
    out: dict[str, str] = {}
    for call in calls:
        if call.result.succeeded:
            out[call.tool] = "answered"
            continue
        last = call.result.attempts[-1] if call.result.attempts else None
        out.setdefault(
            call.tool, f"failed ({last.error_kind if last and last.error_kind else 'unknown'})"
        )
    return out


def _failed_kinds(calls: Sequence[ToolCallRecord]) -> list[str]:
    kinds: list[str] = []
    for call in calls:
        if call.result.succeeded:
            continue
        last = call.result.attempts[-1] if call.result.attempts else None
        kinds.append(last.error_kind if last and last.error_kind else "unknown")
    return kinds


def _classify(
    flag: CoverageState,
    steps: Sequence[str],
    step_status: Mapping[str, StepStatus],
    step_runs: Mapping[str, StepRun],
    calls: Sequence[ToolCallRecord],
    circuit_state: Mapping[str, BreakerState],
) -> GapType:
    if flag is CoverageState.PARTIAL:
        return GapType.PARTIAL_DATA
    if not steps and not calls:
        return GapType.NOT_PLANNED
    if steps and all(step_status.get(s) is StepStatus.SKIPPED for s in steps):
        return GapType.DEPENDENCY
    if any(step_runs[s].budget_exhausted for s in steps if s in step_runs):
        return GapType.BUDGET_STOPPED
    if not calls:
        return GapType.NO_TOOL_CALLED
    if any(c.result.succeeded for c in calls):
        return GapType.NO_DATA_FOUND
    kinds = _failed_kinds(calls)
    if all(k == "circuit_open" for k in kinds) or all(
        circuit_state.get(c.tool) is BreakerState.OPEN for c in calls
    ):
        return GapType.CIRCUIT_OPEN
    if all(k in {"quota_exhausted", "rate_limited"} for k in kinds):
        return GapType.QUOTA_EXHAUSTED
    if all(k in _REFUSED_KINDS for k in kinds):
        return GapType.TOOL_UNAVAILABLE
    return GapType.ALL_TOOLS_FAILED


def _suggestion(base: str, outcomes: Mapping[str, str], cfg: DegradationConfig) -> str:
    extras = [
        cfg.alternatives[t]
        for t, how in outcomes.items()
        if t in cfg.alternatives and how != "answered"
    ]
    return " ".join([base.strip(), *dict.fromkeys(extras)])


def _banner(finding: SectionDegradation, cfg: DegradationConfig) -> str:
    return cfg.banner.format(
        state=finding.state.value.replace("_", " "), cause=finding.note.cause.strip()
    )


def _caveat(findings: Sequence[SectionDegradation], cfg: DegradationConfig) -> str | None:
    critical = [f for f in findings if f.section in cfg.critical_sections]
    if not critical:
        return None
    names = [f.section.value.replace("_", " ") for f in critical]
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    return cfg.caveat.format(
        names=joined[:1].upper() + joined[1:], them="it" if len(names) == 1 else "them"
    )


def partial_report_args(
    report: DegradationReport, *, template: str, title: str, report_id: str | None = None
) -> ReportGeneratorArgs:
    """Return the ``report_generator`` arguments for a report with nothing it may state.

    No section content is passed, so every required section renders as ``Not completed`` with its
    note, the banners and the executive-summary caveat are shown, and Data Limitations lists every
    degradation. This is the honest report of a run whose sources all failed: it contains no
    figure, because there is no evidence to cite.
    """
    return ReportGeneratorArgs(
        template=template,
        title=title,
        sections=[],
        degradations=list(report.notes),
        banners={ReportSection(k): v for k, v in report.banners.items()},
        report_id=report_id,
    )
