"""The graph's working state: the Blueprint §3 fields plus the control fields its edges read (P25).

:class:`~ara.models.state.ResearchState` is the normative state (Blueprint §3, tested for
completeness). The *edges* of the Blueprint §2 graph need a few facts that are not research
products: how many replans have happened, why the run is degraded, what the analyzer and
disambiguator decided, the planning context a replan must reuse, and what each step run reported.
Those are control state, so they live here, in a subclass, rather than being bolted onto the
normative model (ADR-082).

Everything is a Pydantic model or a plain value so the SQLite checkpoint can serialise it. Counters
and flags are last-write-wins; ``step_runs`` merges by step id so a step re-run after a replan
replaces its earlier record instead of duplicating it.
"""

from __future__ import annotations

from typing import Annotated, Any

from agent.degradation import DegradationReport
from agent.disambig_models import DecisionRecord
from agent.exec_models import StepRun
from agent.guards import CoverageReport
from agent.plan_models import PlanContext
from agent.query_models import AnalysisResult
from ara.errors import GraphStateError
from ara.models.planning import PlanStep
from ara.models.report import Claim
from ara.models.state import ResearchState, merge_mapping, union_set
from graph.gap_reflect import Reflection
from graph.gap_temporal import TemporalStamp
from memory.episodic_models import RankedHint
from synthesis.bundle import SynthesisBundle
from synthesis.conflict_models import ComparabilityFinding
from verification.models import ClaimFix, PendingFix, VerificationAppendix

__all__ = ["GraphState", "control_fields", "need"]


class GraphState(ResearchState, total=False):
    """:class:`ResearchState` plus the control fields (ADR-082)."""

    analysis: AnalysisResult | None
    decision: DecisionRecord | None
    plan_context: PlanContext | None
    ranked_hints: tuple[RankedHint, ...]
    """The episodic hints the planner orders by; ``strategy_hints`` keeps only their text."""
    plan_method: str
    """How the current plan was produced: ``llm``, ``llm_repaired`` or ``default``."""
    plan_valid: bool
    """Whether the plan validator accepted the current plan."""
    plan_repairs: int
    replans: int
    replan_reason: str | None
    """Set by the gap checker when it routes to a replan; cleared by the planner once applied."""
    degrade_reason: str | None
    """Why the run was routed straight to synthesis (budget, circuit, replan bound), or ``None``."""
    route: str
    """The gap checker's last decision: continue, replan, refresh, synthesize or degrade (P26)."""
    route_reason: str | None
    replan_steps: tuple[PlanStep, ...]
    """Steps the gap checker wants added by the next replan; the planner clears them."""
    signals_handled: Annotated[frozenset[str], union_set]
    """Keys of change signals already acted on (a signal triggers at most one revision)."""
    reflected: bool
    """True once the self-reflection pass has run (it runs at most once per run)."""
    reflection: Reflection | None
    section_confidence: dict[str, str]
    """Low-confidence sections and why, as of the last gap check."""
    temporal_checked: bool
    temporal_stamps: tuple[TemporalStamp, ...]
    comparability: tuple[ComparabilityFinding, ...]
    """Pairs set apart as not comparable (scope, basis, unit, period); never conflicts (P28)."""
    degradation: DegradationReport | None
    """The report's account of its own gaps: notes, flags, banners, caveat, gap sections (P36)."""
    bundle: SynthesisBundle | None
    """The synthesis stage product for the drafter (P30): threads, insights, alignments, counts."""
    confidence: Annotated[dict[str, float], merge_mapping]
    """Confidence by evidence id and calculation id (P29); a calculation is its weakest input."""
    corrections: int
    step_runs: Annotated[dict[str, StepRun], merge_mapping]
    coverage_report: CoverageReport | None
    verification_status: str
    """``not_run`` (nothing to verify), ``failed`` (repairs pending) or ``passed`` (P31)."""
    claim_fixes: Annotated[dict[str, ClaimFix], merge_mapping]
    """Repairs applied to claims during the correction loop, by claim id (P31)."""
    pending_fixes: dict[str, PendingFix]
    """Repairs the verifier proposed and the corrector has not yet applied."""
    verified_claims: tuple[Claim, ...]
    """The claims that survived verification, with their final text and confidence."""
    verification_appendix: VerificationAppendix | None
    """Verification data for the report's confidence-and-verification section."""
    cited_evidence: Annotated[frozenset[str], union_set]
    """Evidence ids the final report cites (P37); AB-1 counts a call useful only if cited."""
    mode: str
    """``live``, ``offline_replay`` or ``test``; disclosed in the summary and the trace."""


def control_fields() -> frozenset[str]:
    """Return the names :class:`GraphState` adds to :class:`ResearchState`."""
    return frozenset(GraphState.__annotations__) - frozenset(ResearchState.__annotations__)


def need(state: GraphState, key: str) -> Any:
    """Return ``state[key]``, or raise :class:`~ara.errors.GraphStateError` if it is absent or None.

    For the few fields a node cannot work without and an earlier node must have set.
    """
    value = state.get(key)
    if value is None:
        raise GraphStateError(
            f"the graph state has no {key!r}; a node ran before its producer",
            context={"field": key},
        )
    return value
