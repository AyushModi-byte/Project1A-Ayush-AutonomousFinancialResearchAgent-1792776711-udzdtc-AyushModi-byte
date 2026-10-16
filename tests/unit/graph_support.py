"""Shared helpers for the graph tests (P25).

The pipeline under test is the REAL one: the real query analyzer and SEC ticker table, the real
disambiguator and policies, the real planner (default-plan path unless a test scripts the model),
the real ``StepExecutor`` over a real ``ToolRegistry``/``ToolExecutor``, the real context manager,
and a real SQLite checkpointer. The doubles are the tools (echo stubs under real tool names, as in
the executor tests) and the executor's language model, :class:`AutoReasoner`, which answers each
Thought-Action-Observation turn from the prompt it is shown. Nothing here is imported by
production code (CLAUDE.md §0.2).
"""

from __future__ import annotations

import json
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from langchain_core.runnables import RunnableConfig

from agent.disambiguation import Disambiguator
from agent.drafter import Drafter
from agent.llm.base import ModelResult
from agent.parser import ReActTurn
from agent.plan_config import load_planning_config
from agent.planner import Planner
from agent.query_config import load_query_analysis_config
from ara.budget import TaskBudget
from ara.config import BudgetsConfig, load_budgets_config
from ara.models.planning import Budgets
from ara.origins import load_origin_map
from ara.tracing import SpanExporter, Tracer
from ara.usage import TokenUsage
from graph.build import build_graph
from graph.checkpoint import checkpoint_config, open_checkpointer
from graph.config import GraphConfig, load_graph_config
from graph.runtime import GraphRuntime, RunOptions
from graph.state import GraphState
from memory.context_manager import ContextManager
from tests.unit.disambig_support import disambiguator
from tests.unit.exec_support import DEFAULT_TOOLS, build, make_registry, task_budget
from tests.unit.norm_support import SMALL_TABLE, make_collector
from tests.unit.plan_support import POLICY
from tests.unit.query_support import FixedClock, analyzer, load_cases
from tools.report_generator import ReportGeneratorTool
from tools.tool_registry import ToolRegistry
from verification.config import load_verification_config
from verification.pipeline import VerificationPipeline

CFG: GraphConfig = load_graph_config()
SESSION = "ses_graphtest01"

#: Challenge query 1, verbatim from the source (read from the shared case table, not retyped).
MICROSOFT: str = next(c["query"] for c in load_cases() if c["id"] == "c1_microsoft_profile")
#: Challenge query 6: ambiguous by design, so an interactive run asks about it.
BANKS: str = next(c["query"] for c in load_cases() if c["id"].startswith("c6"))

_CANDIDATES = re.compile(r"Candidate tools in order of preference: ([^\n]+)")
_STEP = re.compile(r"STEP (\S+)")


class AutoReasoner:
    """An executor model that follows the plan: call the first usable candidate, then finish.

    It reads the step prompt it is given (the candidate tools and the observations so far), so it
    needs no script and keeps working when a replan changes the steps. ``fail_tools`` lists tools
    the stub registry makes fail; after an error observation it tries the next candidate.
    """

    def __init__(self, *, tokens: int = 50) -> None:
        self.tokens = tokens
        self.prompts: list[str] = []
        self.calls_by_step: dict[str, list[str]] = {}

    async def generate_model(
        self,
        task: Any,
        prompt: str,
        schema: type[Any],
        *,
        system: str | None = None,
        max_output_tokens: int | None = None,
    ) -> ModelResult[Any]:
        assert task == "reason"
        self.prompts.append(prompt)
        step_id = _STEP.search(prompt).group(1)  # type: ignore[union-attr]
        candidates = [c.strip() for c in _CANDIDATES.search(prompt).group(1).split(",")]  # type: ignore[union-attr]
        done = self.calls_by_step.setdefault(step_id, [])
        has_ok = "status=ok" in prompt
        left = [c for c in candidates if c not in done]
        if has_ok or not left:
            reply = _turn("finish", finding=f"{step_id} gathered what it could [E1].")
        else:
            done.append(left[0])
            reply = _turn(
                "call_tool", tool=left[0], args={"message": f"{step_id} figures", "repeat": 1}
            )
        value = ReActTurn.model_validate(reply)
        return ModelResult(
            value=value,
            provider="scripted",
            model="auto-1",
            usage=TokenUsage(input_tokens=self.tokens, total_tokens=self.tokens),
            raw_text=json.dumps(reply),
        )


def first_candidate(prompt: str) -> str:
    """The first candidate tool the step prompt lists."""
    found = _CANDIDATES.search(prompt)
    if found is None:
        raise AssertionError("not a step prompt")
    return found.group(1).split(",")[0].strip()


def _turn(
    action: str, *, tool: str | None = None, args: dict[str, Any] | None = None, **kw: Any
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "need": "continue the step",
        "action": action,
        "tool": tool,
        "tool_args_json": json.dumps(args) if args is not None else None,
        "alternatives_rejected": [],
        "expected_output": "the figures",
        "finding": None,
        "reason": None,
    }
    base.update(kw)
    return base


@dataclass
class Rig:
    """A runtime and the pieces a test wants to inspect."""

    rt: GraphRuntime
    registry: ToolRegistry
    reasoner: AutoReasoner
    tracer: Tracer
    budget: TaskBudget


def make_runtime(
    query: str = MICROSOFT,
    *,
    registry: ToolRegistry | None = None,
    reasoner: AutoReasoner | None = None,
    options: RunOptions | None = None,
    budget: TaskBudget | None = None,
    planner_llm: Any = None,
    config: GraphConfig | None = None,
    disambiguator_: Disambiguator | None = None,
    budgets_config: BudgetsConfig | None = None,
    exporter: SpanExporter | None = None,
    **extra: Any,
) -> Rig:
    """Build a runtime over the real analyzer, planner and executor."""
    reg = registry or make_registry(names=(*DEFAULT_TOOLS, "report_generator"))
    clock = FixedClock()
    if "report_generator" in reg:
        # The reporter node renders through the real report generator (P37); every other tool in
        # these graph tests is an echo double.
        assets = Path(tempfile.gettempdir()) / "ara_graph_test_assets"
        reg.register(ReportGeneratorTool(assets_dir=assets, clock=clock), replace=True)
    brain = reasoner or AutoReasoner()
    tbudget = budget or TaskBudget(
        Budgets(max_logical_calls=40, max_attempts=80, max_tokens=200_000, max_steps=30),
        clock=clock,
    )
    tracer = Tracer(trace_id="tr_graphtest", clock=clock, exporter=exporter)
    context = ContextManager(query, clock=clock, session_id=SESSION)
    collector = make_collector(SMALL_TABLE)
    executor = build(
        brain,  # type: ignore[arg-type]
        reg,
        budget=tbudget,
        tracer=tracer,
        context=context,
        sink=collector,
    )
    planning = load_planning_config()
    extra.setdefault(
        "verifier", VerificationPipeline(load_verification_config(), load_origin_map())
    )
    extra.setdefault("drafter", Drafter())
    rt = GraphRuntime(
        analyzer=analyzer(None),
        disambiguator=disambiguator_ or disambiguator(),
        planner=Planner(
            llm=planner_llm, config=planning, recall_policy=POLICY, clock=clock, budget=tbudget
        ),
        executor=executor,
        registry=reg,
        context=context,
        budget=tbudget,
        tracer=tracer,
        analysis_config=load_query_analysis_config(),
        budgets_config=budgets_config or load_budgets_config(),
        planning_config=planning,
        graph_config=config or CFG,
        options=options or RunOptions(interactive=False),
        clock=clock,
        collector=collector,
        **extra,
    )
    return Rig(rt, reg, brain, tracer, tbudget)


def degrade_reason(state: GraphState) -> str:
    """The run's degrade reason, which the test expects to be set."""
    reason = state.get("degrade_reason")
    assert reason is not None
    return reason


def initial(query: str = MICROSOFT, session: str = SESSION) -> dict[str, Any]:
    """The input the CLI passes: identity and the words, nothing else."""
    return {"session_id": session, "trace_id": "tr_graphtest", "query_raw": query}


def run_config(session: str = SESSION) -> RunnableConfig:
    return checkpoint_config(session, CFG.routing.recursion_limit)


async def run_graph(rig: Rig, tmp_path: Path, query: str = MICROSOFT) -> GraphState:
    """Run the whole graph once against a SQLite checkpoint and return the final state."""
    async with open_checkpointer(tmp_path / "ckpt.sqlite") as saver:
        graph = build_graph(rig.rt, saver)
        result = await graph.ainvoke(initial(query), run_config())
        return cast(GraphState, result)


__all__ = [
    "BANKS",
    "CFG",
    "MICROSOFT",
    "SESSION",
    "AutoReasoner",
    "Rig",
    "degrade_reason",
    "first_candidate",
    "initial",
    "make_runtime",
    "run_config",
    "run_graph",
    "task_budget",
]
