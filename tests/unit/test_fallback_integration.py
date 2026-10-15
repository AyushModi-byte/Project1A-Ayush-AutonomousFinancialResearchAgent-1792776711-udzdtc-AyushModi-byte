"""The chain walker over the real tool pipeline and the step executor (P34; AB-2)."""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from agent.core import StepExecutor
from agent.error_handler import ErrorHandler
from agent.fallback_chains import ChainFallbackHook, ChainWalker
from ara.errors import ToolUnavailableError
from ara.fallbacks import load_fallbacks
from ara.ids import IdFactory
from ara.models.enums import DocType, StepStatus, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from tests.fixtures.tools import EchoData
from tests.unit.exec_support import (
    CFG,
    STAMP,
    abandon,
    finish,
    llm,
    make_registry,
    task_budget,
    turn,
)
from tests.unit.fallback_support import FDA
from tests.unit.plan_support import step
from tests.unit.query_support import FixedClock
from tools.base import BaseTool
from tools.executor import ToolExecutor
from tools.financial_api import FinancialDataApiTool

STEP = step("s1", ("financial_data_api",), objective="Retrieve revenue", subject_tickers=("MSFT",))
FALLBACKS = load_fallbacks()


class FinancialStub(BaseTool):
    """``financial_data_api`` with its real argument model; works only for the providers given."""

    name = "financial_data_api"
    description = "Statements, for fallback tests only."
    input_model = FinancialDataApiTool.input_model
    output_model = EchoData
    cache_class = "calculation"
    timeout_s = 5.0

    def __init__(self, works_for: tuple[str, ...]) -> None:
        self.works_for = works_for
        self.providers: list[list[str]] = []

    async def run(self, args: BaseModel) -> ToolResult:
        providers = list(getattr(args, "providers", []))
        self.providers.append(providers)
        if not any(p in self.works_for for p in providers):
            raise ToolUnavailableError("upstream 503", tool=self.name, status_code=503)
        return ToolResult(
            tool=self.name,
            status=ToolStatus.OK,
            data=EchoData(echoed=",".join(providers), length=3).model_dump(mode="json"),
            provenance=(
                Provenance(
                    tool=self.name,
                    doc_type=DocType.CALCULATION,
                    tier=1,
                    retrieved_at=STAMP,
                    url="https://example.test/f",
                ),
            ),
        )


def runtime(
    stub: FinancialStub, *, calls: int = 20, ending: dict[str, Any] | None = None
) -> tuple[StepExecutor, ChainWalker]:
    registry = make_registry(names=(), extra=(stub,))
    budget = task_budget(calls=calls)
    executor = ToolExecutor(registry, task_budget=budget, clock=FixedClock())
    walker = ChainWalker(executor, registry, config=FALLBACKS, clock=FixedClock())
    steps = StepExecutor(
        llm=llm(
            turn(
                action="call_tool",
                tool="financial_data_api",
                tool_args_json=json.dumps(FDA),
                need="get the statements",
                expected_output="income statement",
            ),
            ending or finish("Revenue was reported [E1]."),
        ),
        runner=walker,
        registry=registry,
        config=CFG,
        budget=budget,
        clock=FixedClock(),
        errors=ErrorHandler(IdFactory(), FixedClock(), fallback=ChainFallbackHook(FALLBACKS)),
    )
    return steps, walker


async def test_a_step_whose_primary_fails_is_served_by_the_next_provider_and_says_so() -> None:
    stub = FinancialStub(works_for=("sec_xbrl",))
    steps, _ = runtime(stub)
    run = await steps.run_step(STEP)
    assert run.status is StepStatus.DONE
    assert stub.providers == [["fmp"], ["sec_xbrl"]]
    (call,) = run.calls
    assert call.result.status is ToolStatus.FALLBACK
    assert call.result.served_by == "financial_data_api:sec_xbrl"
    assert call.result.confidence_penalty >= 0.10
    # The result is valid against the tool's own output model, as the pipeline checked.
    assert call.result.data["echoed"] == "sec_xbrl"


async def test_the_failed_primary_is_a_recovered_error_naming_the_fallback_that_served() -> None:
    steps, _ = runtime(FinancialStub(works_for=("yahoo",)))
    run = await steps.run_step(STEP)
    (record,) = run.errors
    assert record.recovered
    assert record.recovery_method == "fallback:financial_data_api:yahoo"
    assert record.error_kind == "outage"
    assert record.disclosed  # an outage is always disclosed


async def test_the_model_is_told_the_answer_came_from_a_fallback() -> None:
    steps, _ = runtime(FinancialStub(works_for=("sec_xbrl",)))
    run = await steps.run_step(STEP)
    assert run.calls  # the observation the model read carries the disclosure
    from agent.exec_prompt import summarize_result

    text = summarize_result(run.calls[0].result, 500)
    assert "served_by=financial_data_api:sec_xbrl" in text
    assert "NOTE: financial_data_api failed (outage" in text


async def test_when_the_whole_chain_fails_the_step_degrades_with_every_error_unrecovered() -> None:
    stub = FinancialStub(works_for=())
    steps, walker = runtime(stub, ending=abandon())
    run = await steps.run_step(STEP)
    assert stub.providers == [["fmp"], ["sec_xbrl"], ["yahoo"], ["alphavantage"]]
    assert run.status is StepStatus.FAILED
    assert run.calls[0].result.status is ToolStatus.ERROR
    assert "fallback chain exhausted" in (run.calls[0].result.error or "")
    assert all(not e.recovered for e in run.errors)
    assert run.errors, "the failure must be on the record, not swallowed"
    assert run.error is not None
    assert [e.outcome for e in walker.events] == ["failed", "failed", "failed"]


async def test_each_fallback_call_is_a_logical_call_against_the_run_budget() -> None:
    stub = FinancialStub(works_for=("yahoo",))
    steps, walker = runtime(stub, calls=2, ending=abandon())  # the primary and one variant; no more
    run = await steps.run_step(STEP)
    assert stub.providers == [["fmp"], ["sec_xbrl"]]
    assert run.calls[0].result.status is ToolStatus.ERROR
    assert [e.outcome for e in walker.events] == ["failed", "stopped"]


async def test_a_primary_that_works_walks_nothing() -> None:
    stub = FinancialStub(works_for=("fmp",))
    steps, walker = runtime(stub)
    run = await steps.run_step(STEP)
    assert stub.providers == [["fmp"]]
    assert run.errors == ()
    assert walker.events == ()
