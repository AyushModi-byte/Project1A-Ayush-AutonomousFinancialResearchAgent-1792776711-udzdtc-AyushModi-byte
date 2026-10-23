"""The failure matrix: every tool x every fault kind through the whole call path (P50; PRD 72-73).

Each cell sends one call for one of the twelve manifest tools through the real executor (retry with
1 s x 2 backoff, circuit breaker) and the real fallback walker, with the fault injector installed
as the gate inside each attempt (ADR-136). Three questions per cell:

* **a persistent fault** - the call must fail honestly: the right error class and outcome, the
  retries the policy allows (and none it does not), no data, and no breaker trip it should not
  cause;
* **a one-off fault** - the call must recover where the policy says it can (retry, one re-fetch),
  and where it cannot, it must either be served by a disclosed fallback or fail with the reason;
* **the breaker** - failures that count open the circuit after three, and the next call is refused
  without an attempt; failures that do not count never open it.

The expected values are written out per fault kind from the specification (PRD section 46, Blueprint
section 9, source A4.3), not read from the policy files, so a changed policy disagrees with the
table rather than agreeing with itself. The stand-in tools take the real argument models of the
four tools whose chains vary arguments; the other eight take echo arguments, since the walker
varies nothing for them.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any

import pytest
from pydantic import BaseModel

from agent.breaker_config import load_breaker_config
from agent.circuit_breaker import CircuitBreakerRegistry
from agent.fallback_chains import ChainWalker
from agent.fault_injection import INJECTED_MARKER, FaultConfig, FaultInjector, FaultKind, FaultRule
from ara.fallbacks import load_fallbacks
from ara.models.enums import AttemptOutcome, BreakerState, DocType, ErrorClass, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from tests.fixtures.tools import EchoData, FakeClock, echo_class
from tests.unit.fallback_support import FDA, MODELS
from tests.unit.fallback_support import registry as shim_registry
from tests.unit.test_retry_integration import real_policy
from tests.unit.test_tool_executor_support import Harness
from tools.manifest import load_manifest

pytestmark = pytest.mark.stress

TOOLS = tuple(load_manifest().tools)
NOW = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)
MAX_RETRIES = 5  # source A4.3: at most five retries, up to six attempts in all
BREAKER_FAILURES = 3  # consecutive failures that open a circuit (Blueprint section 9)


def opens_after(tool: str) -> int:
    """Failures that open ``tool``'s circuit: the default, unless config/breaker.yaml overrides."""
    return load_breaker_config().for_tool(tool).consecutive_failures


ARGS: dict[str, dict[str, Any]] = {
    "financial_data_api": dict(FDA),
    "sec_filing_search": {"ticker": "MSFT", "filing_type": "10-K"},
    "web_search": {"query": "microsoft earnings", "providers": ["tavily"]},
    "earnings_transcript": {"ticker": "MSFT", "quarter": "Q1", "year": 2026, "sources": ["fmp"]},
}
ECHO_ARGS: dict[str, Any] = {"message": "hi", "repeat": 1}


@dataclass(frozen=True, slots=True)
class Cell:
    """What one fault kind must do, from the specification."""

    outcome: AttemptOutcome
    error_class: ErrorClass
    retried: bool
    refetched: bool
    breaker: bool


CELLS: dict[FaultKind, Cell] = {
    FaultKind.TIMEOUT: Cell(AttemptOutcome.TIMEOUT, ErrorClass.TRANSIENT, True, False, True),
    FaultKind.RATE_LIMITED: Cell(
        AttemptOutcome.RATE_LIMITED, ErrorClass.TRANSIENT, True, False, False
    ),
    FaultKind.SERVER_ERROR: Cell(
        AttemptOutcome.SERVER_ERROR, ErrorClass.TRANSIENT, True, False, True
    ),
    FaultKind.MALFORMED_JSON: Cell(
        AttemptOutcome.MALFORMED, ErrorClass.PERMANENT, False, True, False
    ),
    FaultKind.AUTH_ERROR: Cell(
        AttemptOutcome.AUTH_ERROR, ErrorClass.PERMANENT, False, False, False
    ),
    FaultKind.EMPTY_RESULT: Cell(
        AttemptOutcome.DATA_QUALITY, ErrorClass.QUALITY, False, False, False
    ),
    FaultKind.STALE_DATA: Cell(
        AttemptOutcome.DATA_QUALITY, ErrorClass.QUALITY, False, False, False
    ),
}


class ScriptedRandom(random.Random):
    """A generator whose first draw is below any probability and every later draw is above it.

    With a single-kind rule at probability 0.5 this makes the first attempt fail and every later
    one pass, which is the "one-off fault" the recovery questions need.
    """

    def __init__(self) -> None:
        super().__init__(0)
        self._draws = 0

    def random(self) -> float:
        self._draws += 1
        return 0.0 if self._draws == 1 else 0.999

    def randrange(self, start: int, stop: int | None = None, step: int = 1) -> int:
        del start, stop, step
        return 0


def stand_in(tool: str) -> Any:
    """A stand-in with the real name and, where the walker varies arguments, the real model."""
    base = echo_class(name=tool, cache_class=None)
    model = MODELS.get(tool)

    class Stand(base):  # type: ignore[valid-type, misc]
        async def run(self, args: BaseModel) -> ToolResult:
            self.calls.append(args)
            return ToolResult(
                tool=tool,
                status=ToolStatus.OK,
                data=EchoData(echoed="ok", length=2).model_dump(mode="json"),
                provenance=(
                    Provenance(tool=tool, doc_type=DocType.CALCULATION, tier=1, retrieved_at=NOW),
                ),
            )

    if model is not None:
        Stand.input_model = model
    return Stand


def gate_for(kind: FaultKind, *, one_off: bool) -> FaultInjector:
    config = FaultConfig(
        name=f"matrix_{kind.value}",
        seed=1,
        default=FaultRule(probability=0.5 if one_off else 1.0, kinds=(kind,)),
    )
    return FaultInjector(config=config, rng=ScriptedRandom() if one_off else None)


class Rig:
    """One tool behind the real executor and walker, with the injector as the gate."""

    def __init__(self, tool: str, kind: FaultKind, *, one_off: bool) -> None:
        self.tool = tool
        self.instance = stand_in(tool)()
        self.gate = gate_for(kind, one_off=one_off)
        self.breaker = CircuitBreakerRegistry(clock=FakeClock())
        self.harness = Harness(
            self.instance,
            with_cache=False,
            with_governor=False,
            retry=real_policy(),
            faults=self.gate,
            breaker=self.breaker,
        )
        self.walker = ChainWalker(self.harness.executor, shim_registry(), clock=FakeClock())
        self.args = ARGS.get(tool, ECHO_ARGS)

    @property
    def has_chain(self) -> bool:
        return bool(load_fallbacks().wired_steps(self.tool))

    async def call(self, *, walk: bool = True) -> ToolResult:
        runner = self.walker if walk else self.harness.executor
        return await runner.execute(self.tool, self.args)

    def close(self) -> None:
        self.harness.close()


def test_the_matrix_covers_every_manifest_tool_and_every_fault_kind() -> None:
    assert len(TOOLS) == 12
    assert set(CELLS) == set(FaultKind)
    assert set(ARGS) <= set(TOOLS)


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("kind", list(FaultKind))
async def test_a_persistent_fault_fails_honestly_with_the_retries_the_policy_allows(
    tool: str, kind: FaultKind
) -> None:
    cell = CELLS[kind]
    rig = Rig(tool, kind, one_off=False)
    try:
        result = await rig.call()
        assert result.status is not ToolStatus.OK
        assert not result.data  # no fault ever fabricates data
        assert INJECTED_MARKER in (result.error or "")
        first = result.attempts[0]
        assert (first.outcome, first.error_class) == (cell.outcome, cell.error_class.value)
        assert rig.instance.calls == []  # every attempt was struck before the tool
        refused = sum(1 for a in result.attempts if a.outcome is AttemptOutcome.CIRCUIT_OPEN)
        # every attempt was struck, except the calls an open circuit refused without trying; the
        # trail keeps the most recent 20 attempts of a long chain walk
        struck = len(result.attempts) - refused
        if rig.has_chain:
            assert rig.gate.attempts[tool] >= struck
        else:
            assert rig.gate.attempts[tool] == struck
        delays = rig.harness.sleeper.calls()
        schedule = tuple(float(2**n) for n in range(MAX_RETRIES))
        if cell.retried:
            assert delays
            assert delays[0] == 1.0
            # every wait is either the first of a call (1 s) or double the one before (1 s x 2^n)
            assert all(d == 1.0 or d == 2 * prev for prev, d in pairwise(delays))
        if not rig.has_chain:
            made = (1 + (MAX_RETRIES if cell.retried else 0)) + (1 if cell.refetched else 0)
            expected_attempts = min(made, 1 + MAX_RETRIES) if cell.retried else made
            assert len(result.attempts) == expected_attempts
            assert delays == (schedule if cell.retried else ())
            assert rig.breaker.state(tool) is BreakerState.CLOSED  # one failed call is not three
        else:
            assert result.disclosure or result.error  # the chain's outcome is on the record
    finally:
        rig.close()


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("kind", list(FaultKind))
async def test_a_one_off_fault_is_recovered_where_the_policy_allows_and_disclosed_where_not(
    tool: str, kind: FaultKind
) -> None:
    cell = CELLS[kind]
    rig = Rig(tool, kind, one_off=True)
    try:
        result = await rig.call()
        assert (result.attempts[0].outcome, result.attempts[0].error_class) == (
            cell.outcome,
            cell.error_class.value,
        )
        if cell.retried:
            assert result.status is ToolStatus.OK
            assert [a.outcome for a in result.attempts] == [cell.outcome, AttemptOutcome.SUCCESS]
            assert rig.harness.sleeper.calls() == (1.0,)
            assert len(rig.instance.calls) == 1
        elif cell.refetched:
            assert result.status is ToolStatus.OK
            assert "asked once more" in (result.disclosure or "")
            assert len(rig.instance.calls) == 1
        else:
            assert result.status is not ToolStatus.ERROR or result.error
            assert result.status is not ToolStatus.OK  # never passed off as a clean success
            if result.status is ToolStatus.FALLBACK:
                assert result.served_by is not None
                assert result.served_by.startswith(f"{tool}:")
                assert result.confidence_penalty > 0
                assert tool in (result.disclosure or "")
            else:
                assert INJECTED_MARKER in (result.error or "")
                assert not rig.instance.calls or rig.has_chain
    finally:
        rig.close()


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("kind", list(FaultKind))
async def test_only_the_failures_that_count_open_the_circuit_and_an_open_circuit_costs_no_attempt(
    tool: str, kind: FaultKind
) -> None:
    cell = CELLS[kind]
    rig = Rig(tool, kind, one_off=False)
    try:
        for _ in range(opens_after(tool)):
            await rig.call(walk=False)
        if cell.breaker:
            assert rig.breaker.state(tool) is BreakerState.OPEN
            before = dict(rig.gate.attempts)
            refused = await rig.call(walk=False)
            assert refused.status is not ToolStatus.OK
            assert refused.attempts[-1].outcome is AttemptOutcome.CIRCUIT_OPEN
            assert rig.gate.attempts == before  # no attempt, so no quota and no provider call
        else:
            assert rig.breaker.state(tool) is BreakerState.CLOSED
            before_attempts = rig.gate.attempts[tool]
            await rig.call(walk=False)
            assert rig.gate.attempts[tool] > before_attempts  # still attempted
    finally:
        rig.close()


def test_the_default_breaker_threshold_is_the_specified_three() -> None:
    assert load_breaker_config().defaults.consecutive_failures == BREAKER_FAILURES
