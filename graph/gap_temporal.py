"""Temporal-sensitivity re-check, near the end of a flagged run (P26; FR-010, PRD §15, §57).

A query the analyzer flagged time-sensitive ("what's happening with ...") is answered from calls
made minutes apart; the cache may also have served some of them. Before synthesis the run
therefore repeats the few *volatile* calls (news, web search, the live profile) with the cache
bypassed, once, if the budget allows, and stamps every volatile observation with the date it is
true as of. Nothing is invented: a refresh that fails or is refused is reported as such, and a
payload that differs from the first retrieval is flagged ``changed`` so the synthesizer can treat
the older observation as superseded.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime

from pydantic import Field

from ara.ids import content_hash
from ara.models.base import AraModel
from ara.models.evidence import ToolCallRecord
from graph.gap_config import TemporalConfig

__all__ = ["TemporalStamp", "latest_volatile", "payload_digest", "select_due"]


class TemporalStamp(AraModel):
    """One volatile observation and when it is true as of (FR-010)."""

    call_id: str
    tool: str
    as_of: date
    retrieved_at: datetime
    refreshed_by: str | None = None
    """Call id of the re-check, or ``None`` when it was not refreshed."""
    changed: bool | None = None
    """True when the refresh returned a different payload; ``None`` when not refreshed."""
    note: str = Field(max_length=300)


def payload_digest(call: ToolCallRecord) -> str:
    """Return a stable hash of what a call returned (provenance timestamps excluded)."""
    return content_hash(json.dumps(call.result.data, sort_keys=True, default=str))


def latest_volatile(
    calls: Sequence[ToolCallRecord], config: TemporalConfig
) -> tuple[ToolCallRecord, ...]:
    """Return the latest successful call per (tool, arguments) among the volatile tools."""
    latest: dict[tuple[str, str], ToolCallRecord] = {}
    for call in calls:
        if call.tool in config.volatile_tools and call.result.succeeded:
            latest[(call.tool, call.args_fingerprint)] = call
    return tuple(latest.values())


def select_due(
    volatile: Sequence[ToolCallRecord], config: TemporalConfig, *, now: datetime
) -> tuple[ToolCallRecord, ...]:
    """Return the volatile calls worth repeating, oldest first, at most the cap.

    A call is due when it ran at least ``min_age_seconds`` ago or the cache served it.
    """
    due = [
        c
        for c in volatile
        if c.result.cache_hit or (now - c.started_at).total_seconds() >= config.min_age_seconds
    ]
    due.sort(key=lambda c: c.started_at)
    return tuple(due[: config.max_refreshes])
