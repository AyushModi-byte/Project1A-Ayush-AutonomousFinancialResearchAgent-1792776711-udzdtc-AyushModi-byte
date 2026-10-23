"""Shared helpers and fixtures for test_episodic_memory and its parts (split in P57)."""

from __future__ import annotations

from datetime import UTC, datetime

from ara.models.enums import ToolStatus
from ara.models.evidence import AttemptRecord, ToolCallRecord, ToolResult
from memory.episodic import EpisodicStore
from tests.unit.episodic_support import (
    episode,
    outcome,
)


# ------------------------------------------------------------------ lessons: avoid_first
def _runs(failed: int, total: int, tool: str = "financial_data_api") -> list[object]:
    return [
        episode(n, outcomes=[outcome(tool, 2, failures=1 if n <= failed else 0)], tools=(tool,))
        for n in range(1, total + 1)
    ]


async def _record(st: EpisodicStore, eps: list[object]) -> None:
    for ep in eps:
        await st.record_episode(ep)  # type: ignore[arg-type]


# ------------------------------------------------------------------ compaction
async def _two_types(st: EpisodicStore) -> None:
    n = 0
    for qtype in ("earnings", "risk"):
        for i in range(4):
            n += 1
            await st.record_episode(
                episode(
                    n,
                    qtype=qtype,
                    days_ago=1 if qtype == "earnings" else 10,
                    tools=("financial_data_api",),
                    outcomes=[outcome("financial_data_api", 2, failures=1 if i < 3 else 0)],
                )
            )


# ------------------------------------------------------------------ trace helpers
def _call(
    tool: str,
    status: ToolStatus,
    minute: int,
    attempts: tuple[AttemptRecord, ...] = (),
    served_by: str | None = None,
) -> ToolCallRecord:
    result = ToolResult(
        tool=tool,
        status=status,
        data={"x": 1} if status is not ToolStatus.ERROR else {},
        provenance=(),
        error="boom" if status is ToolStatus.ERROR else None,
        attempts=attempts,
        confidence_penalty=0.1 if status is ToolStatus.FALLBACK else 0.0,
        served_by=served_by,
    )
    return ToolCallRecord(
        call_id=f"call_{minute}",
        tool=tool,
        args_fingerprint="a" * 12,
        reason="test",
        result=result,
        started_at=datetime(2026, 10, 7, 9, minute, tzinfo=UTC),
    )


__all__ = ["_call", "_record", "_runs", "_two_types"]
