"""The result side of the tool executor: the runner protocol and the failure translation (P51).

Split out of :mod:`tools.executor` (TD-231: that file had reached 597 of 600 lines). Everything here
is re-exported from :mod:`tools.executor`, so no caller changes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel

from ara.attempts import trail_of
from ara.error_policy import ErrorPolicy, default_error_policy
from ara.errors import AraError
from ara.models.enums import ToolStatus
from ara.models.evidence import AttemptRecord, ToolResult

__all__ = ["ToolRunner", "canonical_args", "failure_result", "ms"]


@runtime_checkable
class ToolRunner(Protocol):
    """Anything that can run a logical tool call and return its :class:`ToolResult`.

    Exists so that a caller can be wrapped: :class:`ToolExecutor` is the real implementation and the
    graph depends on this protocol, so a decorator changes a constructor argument, not a call site.
    """

    async def execute(
        self,
        name: str,
        args: Mapping[str, Any],
        *,
        cache_class: str | None = None,
        bypass_cache: bool = False,
    ) -> ToolResult:
        """Run one logical call to ``name``."""
        ...


def failure_result(
    tool: str,
    exc: BaseException,
    *,
    latency_ms: int,
    delay_ms: int = 0,
    attempt: int = 1,
    policy: ErrorPolicy | None = None,
) -> ToolResult:
    """Build an error :class:`ToolResult` from ``exc``, with a classified attempt record.

    Module-level rather than a method, because two callers need this exact translation and a second
    copy would drift: :class:`ToolExecutor` uses it for real failures and
    ``agent.fault_injection.FaultInjector`` for injected ones, so an injected 429 and a real 429
    produce the same shape. That is what makes a fault-injected run a rehearsal rather than a
    different code path.

    Args:
        tool: Tool the failure is attributed to.
        exc: The failure. An :class:`~ara.errors.AraError` supplies its own redacted message and
            :class:`~ara.models.enums.ErrorClass`; anything else is treated as permanent, because an
            exception that never declared itself retryable must not be retried on a guess.
        latency_ms: Wall time already spent.
        delay_ms: Backoff or pacing delay that preceded the attempt.
        attempt: 1-based attempt number.
        policy: The error policy; the shipped one by default.
    """
    chosen = policy or default_error_policy()
    verdict = chosen.classify(exc)
    message = exc.message if isinstance(exc, AraError) else str(exc)
    trail = trail_of(exc)
    if trail:
        first = trail[0].model_copy(update={"delay_ms": max(delay_ms, trail[0].delay_ms)})
        return ToolResult(
            tool=tool,
            status=ToolStatus.ERROR,
            error=message[:500],
            latency_ms=latency_ms,
            attempts=(first, *trail[1:]),
        )
    return ToolResult(
        tool=tool,
        status=ToolStatus.ERROR,
        error=message[:500],
        latency_ms=latency_ms,
        attempts=(
            AttemptRecord(
                attempt=attempt,
                tool=tool,
                outcome=verdict.outcome,
                delay_ms=delay_ms,
                latency_ms=latency_ms,
                error_class=verdict.error_class.value,
                error_kind=verdict.kind.value,
                message=message[:500],
            ),
        ),
    )


def ms(seconds: float) -> int:
    """Return ``seconds`` as whole milliseconds, never negative."""
    return max(0, int(seconds * 1000))


def canonical_args(model: BaseModel) -> dict[str, Any]:
    """Return the cache-key form of validated arguments (defaults spelled out or not, one key)."""
    dumped: dict[str, Any] = model.model_dump(mode="json")
    return dumped
