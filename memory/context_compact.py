"""Folding steps into the rolling summary, and the last-resort eviction (PRD §23; MEM-001).

Both return new values; the manager decides what to keep. :func:`merge_steps` is verified by
:func:`memory.context_summary.summarize_verified`, so what it returns keeps every figure of what
went in. :func:`evict_oldest` is the one place a figure may leave the prompt, and it names the fact
it removed so the manager can record it.
"""

from __future__ import annotations

from collections.abc import Sequence

from memory.context_models import FactRef, RollingSummary, StepSummary
from memory.context_policy import ContextPolicy
from memory.context_summary import (
    ExtractiveSummarizer,
    Summarizer,
    SummarySource,
    fact_line,
    summarize_verified,
)

__all__ = ["evict_oldest", "merge_steps"]


async def merge_steps(
    rolling: RollingSummary | None,
    steps: Sequence[StepSummary],
    *,
    summarizer: Summarizer | None,
    fallback: ExtractiveSummarizer,
    policy: ContextPolicy,
) -> RollingSummary:
    """Return ``rolling`` with ``steps`` folded in, verified to keep every figure of both."""
    sources = [SummarySource(s.step_id, s.text, s.facts) for s in steps]
    if rolling is not None:
        sources.insert(0, SummarySource("earlier", rolling.text, rolling.facts))
    text, method, facts = await summarize_verified(
        sources,
        summarizer=summarizer,
        fallback=fallback,
        target_tokens=policy.summary.target_tokens,
        attempts=policy.summary.llm_attempts,
    )
    return RollingSummary(
        text=text,
        facts=facts,
        covers_steps=(*(rolling.covers_steps if rolling else ()), *(s.step_id for s in steps)),
        method=method,
        version=(rolling.version + 1) if rolling else 1,
    )


def evict_oldest(rolling: RollingSummary) -> tuple[RollingSummary | None, FactRef | None]:
    """Remove the oldest fact from ``rolling``; return what is left and the fact that left."""
    if not rolling.facts:
        return None, None
    gone, rest = rolling.facts[0], rolling.facts[1:]
    lines = dict.fromkeys(fact_line(f) for f in rest)
    if not lines:
        return None, gone
    return (
        RollingSummary(
            text="\n".join(lines),
            facts=rest,
            covers_steps=rolling.covers_steps,
            method="extractive",
            version=rolling.version + 1,
        ),
        gone,
    )
