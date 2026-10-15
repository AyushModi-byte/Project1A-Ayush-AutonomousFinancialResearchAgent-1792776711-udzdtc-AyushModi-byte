"""Shared builders for the P26 gap-checker tests (tests only; CLAUDE.md §0.2)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any

from agent.llm.base import ModelResult
from ara.models.enums import EntityKind, ToolStatus
from ara.models.evidence import ToolCallRecord, ToolResult
from ara.models.primitives import EntityRef
from ara.usage import TokenUsage
from graph.gap_config import GapConfig, load_gap_config
from tests.unit.plan_support import NOW

CFG: GapConfig = load_gap_config()


def record(
    tool: str = "sec_filing_search",
    data: dict[str, Any] | None = None,
    *,
    call_id: str = "call_1",
    step_id: str | None = "s1",
    status: ToolStatus = ToolStatus.OK,
    penalty: float = 0.0,
    served_by: str | None = None,
    cache_hit: bool = False,
    started: datetime = NOW,
    fingerprint: str = "f" * 16,
    args: dict[str, Any] | None = None,
    material: bool = False,
    disclosure: str | None = None,
) -> ToolCallRecord:
    """One logical call with the result the test needs."""
    result = (
        ToolResult(tool=tool, status=status, error="boom")
        if status is ToolStatus.ERROR
        else ToolResult(
            tool=tool,
            status=status,
            data=data or {"text": "ordinary prose"},
            confidence_penalty=penalty,
            served_by=served_by,
            cache_hit=cache_hit,
            material=material,
            disclosure=disclosure,
        )
    )
    return ToolCallRecord(
        call_id=call_id,
        step_id=step_id,
        tool=tool,
        args_fingerprint=fingerprint,
        args_redacted=args or {"ticker": "MSFT"},
        reason="test",
        result=result,
        started_at=started,
    )


def company(ticker: str, name: str) -> EntityRef:
    return EntityRef(name=name, kind=EntityKind.COMPANY, ticker=ticker, cik="0000000001")


def resolver(known: dict[str, EntityRef]) -> Callable[[str], EntityRef | None]:
    """A name resolver over a fixed table (lower-cased full names only)."""

    def resolve(name: str) -> EntityRef | None:
        return known.get(name.lower())

    return resolve


class ScriptedReflector:
    """A reflection model that returns scripted drafts (or raises), recording its prompts."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.prompts: list[str] = []

    async def generate_model(self, task: Any, prompt: str, schema: type[Any], **kw: Any) -> Any:
        self.prompts.append(prompt)
        reply = self.replies.pop(0) if self.replies else {"gaps": [], "extra_steps": []}
        if isinstance(reply, Exception):
            raise reply
        return ModelResult(
            value=schema.model_validate(reply),
            provider="scripted",
            model="reflect-1",
            usage=TokenUsage(input_tokens=30, total_tokens=30),
            raw_text="{}",
        )
