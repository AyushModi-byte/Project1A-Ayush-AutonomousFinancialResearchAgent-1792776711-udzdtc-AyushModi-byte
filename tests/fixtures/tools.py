"""Test doubles for the tool pipeline.

Lives under ``tests/`` because CLAUDE.md §0.2 permits fixtures only here; no production module may
import it.

The doubles are deliberately *honest about being doubles*. :class:`EchoTool` performs no I/O and
says so in its provenance — ``DocType.CALCULATION``, the type reserved for a locally derived value —
so nothing produced here can be mistaken for retrieved data.

Operational metadata is varied through :func:`echo_class` rather than by assigning to an instance,
because :class:`~tools.base.BaseTool` declares it as ``ClassVar``: the registry resolves a spec from
the *class*, so a test that needs a different provider needs a different class, exactly as a real
tool does.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from ara.errors import ToolExecutionError
from ara.models.enums import DocType, ToolStatus
from ara.models.evidence import ToolResult
from ara.models.primitives import Provenance
from tools.base import BaseTool

__all__ = [
    "EchoArgs",
    "EchoData",
    "EchoTool",
    "FailingTool",
    "FakeClock",
    "FakeSleeper",
    "NoProvenanceTool",
    "SlowTool",
    "WrongOutputTool",
    "echo_class",
]


class EchoArgs(BaseModel):
    """Arguments for :class:`EchoTool`."""

    message: str = Field(min_length=1, max_length=100)
    repeat: int = Field(default=1, ge=1, le=5)


class EchoData(BaseModel):
    """Result payload for :class:`EchoTool`."""

    echoed: str
    length: int = Field(ge=0)


class EchoTool(BaseTool):
    """A tool that succeeds without touching the network.

    Declares a local, never-cached profile by default: no provider, and ``calculation`` as its cache
    class, which ``config/ttl.yaml`` maps to ``null``. A test that wants caching or quota passes
    those through :func:`echo_class`.
    """

    name = "echo"
    description = "Return the message it was given, repeated, for pipeline tests only."
    input_model = EchoArgs
    output_model = EchoData
    cache_class = "calculation"
    timeout_s = 5.0

    def __init__(self) -> None:
        self.calls: list[EchoArgs] = []

    async def run(self, args: BaseModel) -> ToolResult:
        """Echo the message and record that the call reached the tool."""
        assert isinstance(args, EchoArgs)
        self.calls.append(args)
        echoed = args.message * args.repeat
        return ToolResult(
            tool=self.name,
            status=ToolStatus.OK,
            data=EchoData(echoed=echoed, length=len(echoed)).model_dump(mode="json"),
            provenance=(
                Provenance(
                    tool=self.name,
                    doc_type=DocType.CALCULATION,
                    tier=1,
                    retrieved_at=datetime(2026, 10, 2, 12, 0, tzinfo=UTC),
                ),
            ),
        )


def echo_class(
    *,
    name: str = "echo",
    provider: str | None = None,
    cache_class: str | None = "calculation",
    timeout_s: float = 5.0,
    cost_requests: int = 1,
    cost_credits: int = 0,
    unlock_after_challenge: int | None = None,
    fallbacks: tuple[str, ...] = (),
) -> type[EchoTool]:
    """Return an :class:`EchoTool` subclass declaring the given operational metadata.

    The registry reads a tool's defaults off its class, so varying them means varying the class.
    Building one per test keeps each test's declared profile visible in the test itself rather than
    hidden in a shared fixture.
    """
    return type(
        f"Echo_{name}",
        (EchoTool,),
        {
            "name": name,
            "provider": provider,
            "cache_class": cache_class,
            "timeout_s": timeout_s,
            "cost_requests": cost_requests,
            "cost_credits": cost_credits,
            "unlock_after_challenge": unlock_after_challenge,
            "fallbacks": fallbacks,
        },
    )


class FailingTool(BaseTool):
    """A tool that always raises, for the error path."""

    name = "always_fails"
    description = "Raise a ToolExecutionError on every call, for error-path tests only."
    input_model = EchoArgs
    output_model = EchoData
    cache_class = "web_search"

    def __init__(self) -> None:
        self.attempts = 0

    async def run(self, args: BaseModel) -> ToolResult:
        """Count the attempt and fail.

        Raises:
            ara.errors.ToolExecutionError: Always.
        """
        del args
        self.attempts += 1
        raise ToolExecutionError("upstream returned 503", tool=self.name)


class SlowTool(BaseTool):
    """A tool that outlives its timeout, for the timeout wrapper.

    Sleeps on the real event loop rather than through an injected sleeper, because the thing under
    test *is* :func:`asyncio.wait_for` and a fake sleeper would not exercise it. The sleep is 60 s
    against a 10 ms timeout, so the test completes in milliseconds and cannot flake on a slow
    machine.
    """

    name = "slow"
    description = "Sleep far past its timeout, for timeout-wrapper tests only."
    input_model = EchoArgs
    output_model = EchoData
    timeout_s = 0.01

    def __init__(self) -> None:
        self.started = 0

    async def run(self, args: BaseModel) -> ToolResult:
        """Sleep until cancelled by the timeout."""
        del args
        self.started += 1
        await asyncio.sleep(60)
        raise AssertionError("unreachable: the timeout must fire first")


class WrongOutputTool(BaseTool):
    """A tool that reports success with a payload its own output model rejects."""

    name = "wrong_output"
    description = "Return a payload that violates the declared output schema, for output tests."
    input_model = EchoArgs
    output_model = EchoData

    async def run(self, args: BaseModel) -> ToolResult:
        """Return a payload whose ``length`` is negative, which :class:`EchoData` forbids."""
        del args
        return ToolResult(
            tool=self.name,
            status=ToolStatus.OK,
            data={"echoed": "x", "length": -5},
            provenance=(
                Provenance(
                    tool=self.name,
                    doc_type=DocType.CALCULATION,
                    tier=1,
                    retrieved_at=datetime(2026, 10, 2, 12, 0, tzinfo=UTC),
                ),
            ),
        )


class NoProvenanceTool(BaseTool):
    """A tool that reports success without citing a source."""

    name = "no_provenance"
    description = "Return a valid payload with empty provenance, for the groundedness check."
    input_model = EchoArgs
    output_model = EchoData

    async def run(self, args: BaseModel) -> ToolResult:
        """Return a schema-valid payload and no provenance at all."""
        del args
        return ToolResult(
            tool=self.name,
            status=ToolStatus.OK,
            data=EchoData(echoed="x", length=1).model_dump(mode="json"),
        )


class FakeClock:
    """A clock a test advances by hand, so expiry and deadlines need no waiting."""

    def __init__(self, start: datetime | None = None, *, monotonic: float = 1000.0) -> None:
        self._now = start or datetime(2026, 10, 2, 12, 0, tzinfo=UTC)
        self._monotonic = monotonic

    def now(self) -> datetime:
        """Return the current fake wall-clock time."""
        return self._now

    def monotonic(self) -> float:
        """Return the current fake monotonic counter."""
        return self._monotonic

    def advance(self, seconds: float) -> None:
        """Move both the wall clock and the monotonic counter forward by ``seconds``."""
        self._now += timedelta(seconds=seconds)
        self._monotonic += seconds


class FakeSleeper:
    """A sleeper that advances a :class:`FakeClock` instead of waiting.

    This is what makes the rate-limiter timing tests exact *and* instant: the bucket refills because
    time moved, and no test in this suite sleeps for real (CLAUDE.md §2).
    """

    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.slept: list[float] = []

    async def sleep(self, seconds: float) -> None:
        """Record the request and advance the clock by it."""
        self.slept.append(seconds)
        self.clock.advance(seconds)

    @property
    def total(self) -> float:
        """Return the total time slept."""
        return sum(self.slept)

    def calls(self) -> Sequence[float]:
        """Return each requested sleep, in order."""
        return tuple(self.slept)
