"""Recall steps: reading memory for a company needs no model (P48; ADR-135).

A plan step whose only tool is ``vector_db_search`` and that names companies asks one thing: what
memory holds about each of them. Which question to put is fixed by ``config/recall.yaml`` (the
topics of the memory brief), so the executor runs the searches itself, one per company and topic,
with the company's ticker as a hard filter (a record about one company never stands in for
another). The calls are ordinary tool calls: budgeted, traced, normalised into evidence that cites
the original source, and counted like any other. Spending model turns on this would cost tokens
and add variance to a step that has no judgement in it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from pydantic import ValidationError

from agent.exec_models import ToolIntent
from ara.models.evidence import ToolCallRecord
from ara.models.memory import MemoryHit
from ara.models.planning import PlanStep
from ara.models.recall import RecallHit
from memory.recall_convert import to_memory_hit

__all__ = ["RECALL_TOOL", "RecallScript", "is_recall_step", "recall_intents", "recalled_hits"]

RECALL_TOOL = "vector_db_search"


@dataclass(frozen=True, slots=True)
class RecallScript:
    """The questions a recall step puts to memory for each company."""

    topics: tuple[str, ...]
    top_k: int


def is_recall_step(step: PlanStep) -> bool:
    """Whether ``step`` only reads memory for named companies."""
    return step.tool_candidates == (RECALL_TOOL,) and bool(step.subject_tickers)


def recall_intents(step: PlanStep, script: RecallScript) -> list[ToolIntent]:
    """Return one search per company and topic, each filtered to its company."""
    return [
        ToolIntent(
            tool=RECALL_TOOL,
            args={
                "query": f"{ticker} {topic}",
                "top_k": script.top_k,
                "filter": {"ticker": ticker},
            },
            need=f"Recall what memory holds about {ticker}: {topic}",
            expected_output="Stored passages with their original sources",
        )
        for ticker in step.subject_tickers
        for topic in script.topics
    ]


def recalled_hits(calls: Iterable[ToolCallRecord], step_id: str) -> list[MemoryHit]:
    """Return the passages a recall step read, each marked as having answered ``step_id``.

    The step's alternative was fetching each company's filings and news afresh; the stored passage
    stood in for that, which is what AB-4 counts. A passage found by several searches counts once.
    """
    found: dict[str, MemoryHit] = {}
    for call in calls:
        data = call.result.data if call.result.succeeded else None
        raw = data.get("hits") if isinstance(data, dict) else None
        for item in raw if isinstance(raw, list) else ():
            try:
                hit = RecallHit.model_validate(item)
            except ValidationError:
                continue
            found.setdefault(hit.record.id, to_memory_hit(hit, satisfied_step=step_id))
    return list(found.values())
