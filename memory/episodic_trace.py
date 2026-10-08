"""Episode facts from the run's tool-call trace (PRD §25: lessons come from the trace).

A call counts as a *success* when it returned ``ok`` or ``partial`` from its own route, as a
*fallback* when a fallback source served it, and as a *failure* when it returned an error. The
three never overlap, so ``successes + fallbacks + failures`` equals the calls.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from ara.models.enums import AttemptOutcome, ToolStatus
from ara.models.evidence import ToolCallRecord
from ara.models.memory import EpisodeOutcome
from memory.episodic_models import NotableEvent

__all__ = ["events_from_calls", "outcomes_from_calls", "tool_sequence"]


def tool_sequence(calls: Sequence[ToolCallRecord]) -> tuple[str, ...]:
    """Return the tools in the order they were first called (repeat calls are not repeated)."""
    return tuple(dict.fromkeys(c.tool for c in sorted(calls, key=lambda c: c.started_at)))


def outcomes_from_calls(calls: Sequence[ToolCallRecord]) -> tuple[EpisodeOutcome, ...]:
    """Summarise the trace per tool."""
    tally: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for call in calls:
        row = tally[call.tool]
        row[0] += 1
        status = call.result.status
        if status is ToolStatus.ERROR:
            row[2] += 1
        elif status is ToolStatus.FALLBACK:
            row[3] += 1
        else:
            row[1] += 1
    return tuple(
        EpisodeOutcome(tool=tool, calls=r[0], successes=r[1], failures=r[2], fallbacks_used=r[3])
        for tool, r in sorted(tally.items())
    )


def events_from_calls(session_id: str, calls: Sequence[ToolCallRecord]) -> list[NotableEvent]:
    """Return the notable events in a trace: breaker trips and fallback successes."""
    events: list[NotableEvent] = []
    for call in calls:
        if call.result.status is ToolStatus.FALLBACK:
            events.append(
                NotableEvent(
                    session_id=session_id,
                    tool=call.tool,
                    kind="fallback_success",
                    detail=f"served by {call.result.served_by}",
                    at=call.started_at,
                )
            )
        if any(a.outcome is AttemptOutcome.CIRCUIT_OPEN for a in call.result.attempts):
            events.append(
                NotableEvent(
                    session_id=session_id,
                    tool=call.tool,
                    kind="breaker_trip",
                    detail="circuit open on an attempt",
                    at=call.started_at,
                )
            )
        if any(a.outcome is AttemptOutcome.BUDGET_EXHAUSTED for a in call.result.attempts):
            events.append(
                NotableEvent(
                    session_id=session_id,
                    tool=call.tool,
                    kind="budget_exhausted",
                    detail="budget exhausted on an attempt",
                    at=call.started_at,
                )
            )
    return events
