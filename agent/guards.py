"""Loop guards of the ReAct executor (P24; PRD §17, §55-57, Blueprint §9).

Three failure modes of an agentic loop get a guard each, and each guard is a small, separately
testable object with no model and no I/O:

* **Circular reasoning** (:class:`CallGuard`, PRD §56). The fingerprint of (tool, canonical
  arguments) of every call is remembered for the session. A repeat is **blocked**: it never reaches
  the tool, the earlier observation is returned, and the event is logged. Two blocked repeats mean
  the model is going in circles, and a **replan** is requested.
* **Premature termination** (:class:`FinishGuard`, :class:`CoverageChecklist`, PRD §57). A step may
  not finish having observed nothing; and the run may not start synthesis until every required
  report section is ``satisfied`` or has its gap ``disclosed``.
* **Runaway cost** (:class:`BudgetGuard`). The run's call, token, attempt and time budgets
  (``Budgets``, ADR-007) are read before every call so an exhausted run stops cleanly and says why,
  rather than discovering it as an exception from the tool layer.

The iteration cap (3 per step, PRD §17) is enforced by the loop itself in :mod:`agent.core`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from pydantic import Field

from ara.budget import TaskBudget
from ara.clock import Clock, SystemClock
from ara.ids import args_fingerprint
from ara.models.base import AraModel
from ara.models.enums import StepStatus
from ara.models.planning import ResearchPlan

__all__ = [
    "BudgetGuard",
    "CallGuard",
    "CoverageChecklist",
    "CoverageReport",
    "DuplicateVerdict",
    "FinishGuard",
    "SectionCoverage",
    "SectionState",
    "StepCriterion",
    "call_fingerprint",
]


def call_fingerprint(tool: str, args: Mapping[str, Any]) -> str:
    """Return the fingerprint of a call: the tool and its canonically ordered arguments."""
    return args_fingerprint(tool, dict(args))


# ---------------------------------------------------------------------------- circular reasoning
@dataclass(frozen=True, slots=True)
class DuplicateVerdict:
    """What :meth:`CallGuard.check` found."""

    fingerprint: str
    duplicate: bool
    cached: Any = None
    """The earlier observation to return instead of calling the tool (None for a new call)."""
    first_call_id: str | None = None
    blocked_total: int = 0
    replan: bool = False


class CallGuard:
    """Remembers every call of a session and blocks identical repeats.

    Args:
        replan_after: Blocked repeats (session-wide) that request a replan (PRD §56: two).
    """

    def __init__(self, replan_after: int = 2) -> None:
        if replan_after < 1:
            raise ValueError("replan_after must be at least 1")
        self._replan_after = replan_after
        self._seen: dict[str, tuple[str, Any]] = {}
        self._blocked = 0

    @property
    def blocked(self) -> int:
        """Return how many repeats have been blocked since the last reset."""
        return self._blocked

    def __len__(self) -> int:
        """Return how many distinct calls are remembered."""
        return len(self._seen)

    def check(self, tool: str, args: Mapping[str, Any]) -> DuplicateVerdict:
        """Decide whether ``tool(args)`` repeats an earlier call; a repeat is counted as blocked."""
        fp = call_fingerprint(tool, args)
        earlier = self._seen.get(fp)
        if earlier is None:
            return DuplicateVerdict(fingerprint=fp, duplicate=False, blocked_total=self._blocked)
        self._blocked += 1
        return DuplicateVerdict(
            fingerprint=fp,
            duplicate=True,
            cached=earlier[1],
            first_call_id=earlier[0],
            blocked_total=self._blocked,
            replan=self._blocked >= self._replan_after,
        )

    def record(self, tool: str, args: Mapping[str, Any], call_id: str, observation: Any) -> str:
        """Remember a call that was made (or answered from memory); return its fingerprint.

        A failed call is remembered too: the identical call would fail the same way, so a repeat is
        refused and the model is steered to a different tool or different arguments.
        """
        fp = call_fingerprint(tool, args)
        self._seen.setdefault(fp, (call_id, observation))
        return fp

    def reset_blocked(self) -> None:
        """Clear the blocked-repeat count (after a replan was granted); calls stay remembered."""
        self._blocked = 0


# ---------------------------------------------------------------------------- budget
class BudgetGuard:
    """Reads the run budget before a call and says why it is spent, or None when it is not."""

    def __init__(self, budget: TaskBudget | None, clock: Clock | None = None) -> None:
        self._budget = budget
        self._clock = clock or SystemClock()

    def check(self) -> str | None:
        """Return the reason the run can make no further call, or None."""
        if self._budget is None:
            return None
        b = self._budget.budgets
        now = self._clock.now()
        if b.calls_remaining == 0:
            used = f"{b.logical_calls_used} of {b.max_logical_calls}"
            return f"the logical-call budget is spent ({used})"
        if b.attempts_used >= b.max_attempts:
            return f"the attempt budget is spent ({b.attempts_used} of {b.max_attempts})"
        if b.tokens_remaining == 0:
            return f"the token allowance is spent ({b.tokens_used} of {b.max_tokens})"
        if b.deadline is not None and now >= b.deadline:
            return f"the deadline ({b.deadline.isoformat()}) has passed"
        return None

    def steps_left(self, executed: int) -> int | None:
        """Return how many more steps the run may execute, or None when unbounded."""
        if self._budget is None:
            return None
        return max(self._budget.budgets.max_steps - executed, 0)


# ---------------------------------------------------------------------------- premature finish
class FinishGuard:
    """Turns back a step that tries to finish having observed nothing (PRD §57).

    Args:
        max_rejections: Attempts turned back before the step is failed instead.
    """

    def __init__(self, max_rejections: int) -> None:
        self._max = max_rejections
        self._rejected = 0

    @property
    def rejected(self) -> int:
        """Return how many finish attempts have been turned back."""
        return self._rejected

    def allow(self, observations: int) -> tuple[bool, bool]:
        """Return ``(allowed, give_up)`` for a finish attempt after ``observations`` observations.

        ``allowed`` is True when something was observed. Otherwise the attempt is rejected and, once
        the rejections exceed the limit, ``give_up`` is True: the step fails with its gap disclosed.
        """
        if observations > 0:
            return True, False
        self._rejected += 1
        return False, self._rejected > self._max


# ---------------------------------------------------------------------------- coverage checklist
class SectionState(StrEnum):
    """Where a required report section stands (PRD §57)."""

    SATISFIED = "satisfied"
    GAP_DISCLOSED = "gap_disclosed"
    PENDING = "pending"


class SectionCoverage(AraModel):
    """The state of one required section."""

    section: str
    state: SectionState
    steps: tuple[str, ...] = ()
    note: str | None = Field(default=None, max_length=500)


class StepCriterion(AraModel):
    """A step's success criterion and whether the step produced any evidence for it."""

    step_id: str
    criterion: str
    evidenced: bool | None = None
    """True when the step observed something, False when it ended without, None while pending."""


class CoverageReport(AraModel):
    """The checklist at a point in the run."""

    sections: tuple[SectionCoverage, ...] = ()
    criteria: tuple[StepCriterion, ...] = ()

    @property
    def blocking(self) -> tuple[str, ...]:
        """Sections that are neither satisfied nor disclosed as gaps."""
        return tuple(s.section for s in self.sections if s.state is SectionState.PENDING)

    @property
    def can_synthesize(self) -> bool:
        """Return True when nothing blocks synthesis (satisfied, or a gap disclosed)."""
        return not self.blocking


class CoverageChecklist:
    """The checklist derived from the template and the plan.

    Args:
        plan: The plan being executed.
        required_sections: The template's required sections.
        composed: Sections the report step itself writes; they are not research products and are
            not on the checklist.
        report_tool: The tool id of the report step, which is not a research step.
    """

    def __init__(
        self,
        plan: ResearchPlan,
        required_sections: Sequence[str],
        composed: Sequence[str] = (),
        *,
        report_tool: str = "report_generator",
    ) -> None:
        self._plan = plan
        self._report_tool = report_tool
        skip = set(composed)
        self._sections = [s for s in required_sections if s not in skip]

    def report(
        self,
        status: Mapping[str, StepStatus],
        *,
        evidenced: Mapping[str, bool],
        disclosed: Mapping[str, str],
    ) -> CoverageReport:
        """Build the report from the steps' statuses.

        Args:
            status: Step id to status.
            evidenced: Step id to whether the step observed anything.
            disclosed: Step id to the reason its failure was disclosed (an error record, an
                abandon reason). A failed step with no disclosed reason does not close its section.
        """
        declared = {g.section: g.reason for g in self._plan.gaps}
        research = [s for s in self._plan.steps if s.tool_candidates[0] != self._report_tool]
        sections: list[SectionCoverage] = []
        for section in self._sections:
            if section in declared:
                sections.append(
                    SectionCoverage(
                        section=section, state=SectionState.GAP_DISCLOSED, note=declared[section]
                    )
                )
                continue
            ids = tuple(s.step_id for s in research if section in s.target_sections)
            done = [
                i
                for i in ids
                if status.get(i) in {StepStatus.DONE, StepStatus.SATISFIED_BY_MEMORY}
                and evidenced.get(i, False)
            ]
            terminal = {
                StepStatus.DONE,
                StepStatus.SATISFIED_BY_MEMORY,
                StepStatus.FAILED,
                StepStatus.SKIPPED,
            }
            if done:
                sections.append(
                    SectionCoverage(
                        section=section, state=SectionState.SATISFIED, steps=tuple(done)
                    )
                )
            elif ids and all(status.get(i) in terminal and i in disclosed for i in ids):
                why = "; ".join(f"{i}: {disclosed[i]}" for i in ids)
                sections.append(
                    SectionCoverage(
                        section=section, state=SectionState.GAP_DISCLOSED, steps=ids, note=why[:500]
                    )
                )
            else:
                note = None if ids else "no step targets this section and no gap is declared"
                sections.append(
                    SectionCoverage(
                        section=section, state=SectionState.PENDING, steps=ids, note=note
                    )
                )
        criteria = tuple(
            StepCriterion(
                step_id=s.step_id,
                criterion=s.success_criteria,
                evidenced=evidenced.get(s.step_id)
                if status.get(s.step_id) not in (None, StepStatus.PENDING)
                else None,
            )
            for s in research
        )
        return CoverageReport(sections=tuple(sections), criteria=criteria)
