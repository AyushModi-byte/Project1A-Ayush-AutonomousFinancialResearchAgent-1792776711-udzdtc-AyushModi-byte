"""Re-running one earlier call with the cache bypassed (P26; FR-010, PRD §57).

The end-of-run temporal re-check (``graph/gap_temporal.py``) asks the executor to repeat a volatile
call so the report can say what is true *now*, not what the cache held. That is the one place an
identical call is deliberate, so it does not go through the circular-reasoning guard (which exists
to stop a model repeating itself by accident); it does go through the run budget, the tool
executor's own pipeline (validation, rate limit, breaker, retry) and the same call record, so the
refresh costs a logical call, is traced and is auditable like any other.
"""

from __future__ import annotations

from agent.guards import BudgetGuard
from ara.clock import Clock
from ara.errors import AraError, BudgetExhaustedError, InvalidRequestError
from ara.ids import IdFactory
from ara.logging import REDACTED
from ara.models.evidence import ToolCallRecord
from tools.executor import ToolRunner, failure_result

__all__ = ["can_refresh", "refresh_call"]


def can_refresh(original: ToolCallRecord) -> bool:
    """Return False when the recorded arguments were masked, so the call cannot be repeated."""
    return REDACTED not in repr(original.args_redacted)


async def refresh_call(
    original: ToolCallRecord,
    *,
    runner: ToolRunner,
    budget_guard: BudgetGuard,
    ids: IdFactory,
    clock: Clock,
    step_id: str,
) -> ToolCallRecord:
    """Repeat ``original`` against the live source and return the new record.

    Raises:
        ara.errors.BudgetExhaustedError: The run budget forbids another call.
        ara.errors.InvalidRequestError: The arguments were masked at recording time.
    """
    if not can_refresh(original):
        raise InvalidRequestError(
            f"{original.tool} cannot be refreshed: its arguments were masked when recorded",
            context={"call_id": original.call_id},
        )
    why = budget_guard.check()
    if why is not None:
        raise BudgetExhaustedError(why)
    started = clock.now()
    try:
        result = await runner.execute(original.tool, original.args_redacted, bypass_cache=True)
    except BudgetExhaustedError:
        raise
    except AraError as exc:
        result = failure_result(original.tool, exc, latency_ms=0)
    return ToolCallRecord(
        call_id=ids.call_id(),
        step_id=step_id,
        tool=original.tool,
        args_fingerprint=original.args_fingerprint,
        args_redacted=dict(original.args_redacted),
        reason=f"temporal re-check of {original.call_id}: the query is time-sensitive",
        expected_output=original.expected_output,
        result=result,
        started_at=started,
    )
