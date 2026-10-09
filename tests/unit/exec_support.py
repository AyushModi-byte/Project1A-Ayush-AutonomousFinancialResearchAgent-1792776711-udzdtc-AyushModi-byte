"""Shared helpers for the executor tests (P24).

The pipeline under test is the REAL one: a real :class:`~tools.tool_registry.ToolRegistry` over the
real manifest, a real :class:`~tools.executor.ToolExecutor` (argument validation, budget, tracing),
and a real :class:`~memory.service.LongTermMemory` where memory is involved. The doubles are the
tools themselves (stubs registered under real tool names that count how often they are reached) and
the language model (a scripted client). "Never reaches the tool" is therefore checked against the
tool's own call counter, not against the executor's account of itself.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from agent.core import StepExecutor
from agent.exec_config import ExecutorConfig, load_executor_config
from ara.budget import TaskBudget
from ara.errors import ToolExecutionError
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.planning import Budgets
from ara.models.primitives import Provenance
from ara.tracing import Tracer
from tests.fixtures.tools import EchoArgs, EchoData, EchoTool, echo_class
from tests.unit.query_support import FixedClock, ScriptedLLM
from tools.base import BaseTool
from tools.executor import ToolExecutor
from tools.manifest import load_manifest
from tools.tool_registry import ToolRegistry

CFG: ExecutorConfig = load_executor_config()
STAMP = datetime(2026, 10, 2, 12, 0, tzinfo=UTC)

#: Tools registered by default: the ones the plan fixtures use.
DEFAULT_TOOLS = (
    "company_profile",
    "financial_data_api",
    "sec_filing_search",
    "web_search",
    "news_sentiment",
    "fact_checker",
    "calculation_engine",
)


class FailingStub(EchoTool):
    """Raises on every call (counted), to drive the retry-needed path."""

    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0

    async def run(self, args: BaseModel) -> ToolResult:
        self.attempts += 1
        self.calls.append(args)  # type: ignore[arg-type]
        raise ToolExecutionError("upstream returned 503", tool=self.name)


class TranscriptArgs(BaseModel):
    """Arguments of the transcript stub: the keys long-term memory is queried by."""

    ticker: str = Field(min_length=1, max_length=16)
    quarter: str = Field(pattern="^Q[1-4]$")
    year: int = Field(ge=2000, le=2100)


def transcript_tool() -> BaseTool:
    """A stub ``earnings_transcript`` whose arguments match what memory substitution needs."""

    class Stub(BaseTool):
        name = "earnings_transcript"
        description = "Return the transcript of an earnings call, for executor tests only."
        input_model = TranscriptArgs
        output_model = EchoData
        cache_class = "calculation"
        timeout_s = 5.0

        def __init__(self) -> None:
            self.calls: list[TranscriptArgs] = []

        async def run(self, args: BaseModel) -> ToolResult:
            assert isinstance(args, TranscriptArgs)
            self.calls.append(args)
            return ToolResult(
                tool=self.name,
                status=ToolStatus.OK,
                data=EchoData(echoed=f"{args.ticker} call", length=9).model_dump(mode="json"),
                provenance=(
                    Provenance(
                        tool=self.name,
                        doc_type=DocType.EARNINGS_TRANSCRIPT,
                        tier=1,
                        retrieved_at=STAMP,
                        url="https://example.test/call",
                    ),
                ),
            )

    return Stub()


def make_registry(
    *,
    failing: tuple[str, ...] = (),
    disabled: tuple[str, ...] = (),
    names: tuple[str, ...] = DEFAULT_TOOLS,
    extra: tuple[BaseTool, ...] = (),
) -> ToolRegistry:
    """Register stub tools under real names; ``failing`` ones raise on every call."""
    registry = ToolRegistry(manifest=load_manifest())
    for name in names:
        if name in failing:
            cls = type(
                f"Failing_{name}",
                (FailingStub,),
                {"name": name, "cache_class": "calculation", "timeout_s": 5.0},
            )
            registry.register(cls())
        else:
            registry.register(echo_class(name=name)())
    for tool in extra:
        registry.register(tool)
    for name in disabled:
        registry.set_enabled(name, False)
    return registry


def stub(registry: ToolRegistry, name: str) -> Any:
    """Return the registered stub for ``name`` (to read its call counter)."""
    return registry.tool(name)


def reached(registry: ToolRegistry, name: str) -> int:
    """How many times the tool itself was reached."""
    return len(stub(registry, name).calls)


# ---------------------------------------------------------------------------- turns
def call(
    tool: str,
    message: str = "revenue",
    *,
    repeat: int = 1,
    need: str = "get the figures",
    **kw: Any,
) -> dict[str, Any]:
    """A scripted call_tool turn for an echo-style tool."""
    return turn(
        action="call_tool",
        tool=tool,
        tool_args_json=json.dumps({"message": message, "repeat": repeat}),
        need=need,
        expected_output="the figures",
        **kw,
    )


def turn(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "need": "continue the step",
        "action": "finish",
        "tool": None,
        "tool_args_json": None,
        "alternatives_rejected": [],
        "expected_output": "-",
        "finding": None,
        "reason": None,
    }
    base.update(kw)
    return base


def finish(finding: str = "Revenue was reported [E1].") -> dict[str, Any]:
    return turn(action="finish", finding=finding)


def abandon(reason: str = "the data is not available") -> dict[str, Any]:
    return turn(action="abandon", reason=reason)


def llm(*replies: Any, **kw: Any) -> ScriptedLLM:
    return ScriptedLLM(*replies, task="reason", **kw)


# ---------------------------------------------------------------------------- executor
def task_budget(calls: int = 20, tokens: int = 25_000, steps: int = 30) -> TaskBudget:
    return TaskBudget(
        Budgets(
            max_logical_calls=calls, max_attempts=calls * 2, max_tokens=tokens, max_steps=steps
        ),
        clock=FixedClock(),
    )


def build(
    model: ScriptedLLM,
    registry: ToolRegistry,
    *,
    budget: TaskBudget | None = None,
    tracer: Tracer | None = None,
    config: ExecutorConfig = CFG,
    **kw: Any,
) -> StepExecutor:
    """A step executor over the real tool pipeline."""
    runner = ToolExecutor(registry, tracer=tracer, task_budget=budget, clock=FixedClock())
    return StepExecutor(
        llm=model,
        runner=runner,
        registry=registry,
        config=config,
        budget=budget,
        tracer=tracer,
        clock=FixedClock(),
        **kw,
    )


__all__ = [
    "CFG",
    "DEFAULT_TOOLS",
    "EchoArgs",
    "abandon",
    "build",
    "call",
    "finish",
    "llm",
    "make_registry",
    "reached",
    "stub",
    "task_budget",
    "transcript_tool",
    "turn",
]
