"""Helpers for the maximum-context stress (P50): long filings pushed through a context manager."""

from __future__ import annotations

from datetime import UTC, datetime

from ara.models.enums import DocType
from ara.models.primitives import Provenance
from memory.context_manager import ContextManager
from memory.context_policy import load_context_policy

__all__ = ["DOCS", "PIN", "POLICY", "run_filings"]

DOCS = 40
NOW = datetime(2026, 10, 23, 12, 0, tzinfo=UTC)
PIN = "Pinned: NVIDIA fiscal 2026 revenue was $130.5 billion and the report must say so."
POLICY = load_context_policy()


def provenance(i: int) -> Provenance:
    return Provenance(
        tool="sec_filing_search",
        doc_type=DocType.FILING_10K,
        tier=1,
        url=f"https://www.sec.gov/Archives/edgar/data/1045810/filing-{i}.htm",
        retrieved_at=NOW,
    )


def long_filing(i: int) -> dict[str, str]:
    """About 60,000 characters of distinct prose with figures, like a filing section."""
    para = (
        f"Section {i}: revenue from segment {i} was ${i}.7 billion, up {i}% year over year, "
        "driven by demand for accelerated computing, partly offset by supply constraints and "
        "export controls described in the risk factors. "
    )
    return {"text": (para * 300)[:60_000]}


def step_note(i: int) -> str:
    """What a step established: a few figures and a long paragraph of working notes."""
    notes = (
        f"Segment {i} revenue was ${i}.7 billion and grew {i}% in fiscal 2026. "
        "The filing attributes the change to accelerated computing demand, notes supply "
        "constraints, and discusses export controls at length in the risk factors. "
    )
    return notes * 12


async def run_filings(manager: ContextManager) -> tuple[float, int, bool]:
    peak, summaries, summarised = 0.0, 0, False
    for i in range(1, DOCS + 1):
        digest = manager.ingest_tool_output("sec_filing_search", long_filing(i), provenance(i))
        assert digest.tokens_original > POLICY.ingest.large_output_tokens  # really a long document
        assert digest.tokens_digest < digest.tokens_original  # the prompt carries a digest only
        await manager.record_step(f"S{i}", step_note(i), evidence_ids=digest.evidence_ids[:1])
        prompt = manager.build_prompt()
        assert prompt.tokens <= prompt.input_budget <= prompt.budget
        assert PIN.split(":")[1].strip()[:40] in prompt.text  # the pinned finding is verbatim
        peak = max(peak, prompt.tokens / prompt.input_budget)
        summarised = summarised or prompt.summarized
        summaries = max(summaries, len(prompt.omitted_facts))
    return peak, summaries, summarised
