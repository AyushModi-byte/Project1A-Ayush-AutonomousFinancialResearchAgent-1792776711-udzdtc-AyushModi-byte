"""The services the graph's nodes call (P25; Blueprint §2 "no business logic in nodes").

A node is a thin wrapper: it reads the state, calls one function on one service held here, and
returns the state delta. Nothing in :mod:`graph.nodes` constructs a client, opens a file or reads
the clock; all of that is injected through :class:`GraphRuntime`, which is what lets the same nodes
run against live providers, recorded cassettes or a scripted model (CLAUDE.md §2 injection).

:class:`RunOptions` carries what the person running the agent chose: urgency, format, whether a
question may be asked, and which mode the run is in. The mode is recorded in the state and printed
in the summary, so a run on recorded data can never be mistaken for a live one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from agent.circuit_breaker import CircuitBreakerRegistry
from agent.core import StepExecutor
from agent.degradation import load_degradation_config
from agent.degradation_config import DegradationConfig
from agent.disambiguation import Disambiguator
from agent.drafter import Drafter
from agent.plan_config import PlanningConfig
from agent.planner import Planner
from agent.query_analyzer import QueryAnalyzer, StructuredLLM
from agent.query_config import QueryAnalysisConfig
from agent.sector_scope import SectorScoper
from ara.budget import TaskBudget
from ara.clock import Clock, SystemClock
from ara.config import BudgetsConfig
from ara.ids import IdFactory
from ara.models.enums import ReportFormat, Stakeholder, Urgency
from ara.tracing import Tracer
from graph.config import GraphConfig
from graph.gap_config import GapConfig, load_gap_config
from graph.gap_signals import NameResolver
from memory.context_manager import ContextManager
from memory.episodic import EpisodicStore
from memory.service import LongTermMemory
from synthesis.composer import SynthesisComposer
from synthesis.engine import ConflictEngine
from synthesis.normalize.sink import EvidenceCollector
from synthesis.settlement import Settler
from tools.report_config import ReportPolicy, load_policy
from tools.tool_registry import ToolRegistry
from verification.pipeline import VerificationPipeline

__all__ = ["LIVE", "OFFLINE_REPLAY", "TEST", "GraphRuntime", "RunMode", "RunOptions"]

#: The modes a run can be in. Printed in the summary and stored in ``state['mode']``.
RunMode = str
LIVE: RunMode = "live"
OFFLINE_REPLAY: RunMode = "offline_replay"
TEST: RunMode = "test"


@dataclass(frozen=True, slots=True)
class RunOptions:
    """What the person running the agent chose."""

    urgency: Urgency = Urgency.STANDARD
    output_format: ReportFormat | None = None
    stakeholder: Stakeholder | None = None
    interactive: bool = True
    mode: RunMode = TEST
    fault_profile: str = "off"
    seed: int | None = None
    """Overrides the fault profile's seed (the only randomness in a run); ``None`` keeps it."""
    output_dir: Path | None = None
    challenges_completed: int | None = None
    """``None`` enables every tool (the default). A number runs in progression mode, where a tool
    with an ``unlock_after`` rule in the manifest is available once that many challenges are done
    (source B4.4, ADR-012)."""


@dataclass(slots=True)
class GraphRuntime:
    """Everything a node may call, injected once.

    ``memory`` and ``episodic`` are optional on purpose: a run on a machine without the embedder (or
    with memory disabled) proceeds, and the memory-recall node says so as a degradation note rather
    than pretending to have consulted memory.
    """

    analyzer: QueryAnalyzer
    disambiguator: Disambiguator
    planner: Planner
    executor: StepExecutor
    registry: ToolRegistry
    context: ContextManager
    budget: TaskBudget
    tracer: Tracer
    analysis_config: QueryAnalysisConfig
    budgets_config: BudgetsConfig
    planning_config: PlanningConfig
    graph_config: GraphConfig
    options: RunOptions = field(default_factory=RunOptions)
    memory: LongTermMemory | None = None
    episodic: EpisodicStore | None = None
    clock: Clock = field(default_factory=SystemClock)
    ids: IdFactory = field(default_factory=IdFactory)
    memory_unavailable: str | None = None
    """Why semantic memory is not in use (shown in the memory-recall disclosure), or ``None``."""
    degradation_config: DegradationConfig = field(default_factory=load_degradation_config)
    """Gap texts, suggestions and the caveat rule (``config/degradation.yaml``, P36)."""
    gap_config: GapConfig = field(default_factory=load_gap_config)
    """Change cues, the reflection pass and the temporal re-check (``config/gap.yaml``)."""
    reflection_llm: StructuredLLM | None = None
    """The model the self-reflection pass proposes with; ``None`` runs its rules alone."""
    name_resolver: NameResolver | None = None
    """Company name to SEC-table entity, for new-entity discovery; ``None`` disables discovery."""
    sector_scoper: SectorScoper | None = None
    """Filters the companies memory holds to a sector by SIC (P48); ``None`` skips scoping."""
    collector: EvidenceCollector | None = None
    """Turns each completed tool call into evidence (P27); ``None`` leaves tool results raw."""
    conflict_engine: ConflictEngine | None = None
    """Detects conflicts and comparability differences in the evidence (P28); ``None`` skips it."""
    composer: SynthesisComposer | None = None
    """Derived analysis, alignment, insights and threads (P30); ``None`` skips them."""
    settler: Settler | None = None
    """Resolves conflicts, triangulates and scores confidence (P29); ``None`` skips it."""
    verifier: VerificationPipeline | None = None
    """Verifies the draft's claims and repairs or removes what fails (P31); ``None`` skips it."""
    drafter: Drafter | None = None
    """Writes the draft report and its claims from the run's records (P37); ``None`` skips it."""
    report_policy: ReportPolicy = field(default_factory=load_policy)
    """Headings and the disclaimer every report carries (``config/report.yaml``)."""
    breaker: CircuitBreakerRegistry | None = None
    """The per-tool circuit breakers (P35); ``None`` runs without a state to publish."""
    trace_ref: str | None = None
    """Where this run writes its trace, recorded in the state by the memory writer."""
