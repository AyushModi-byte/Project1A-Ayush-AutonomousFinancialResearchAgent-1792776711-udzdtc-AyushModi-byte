"""Laying out the prompt sections and choosing the digest (PRD §23; MEM-001).

Pure functions over what the manager holds, so the layout and the budget arithmetic can be read and
tested apart from the session lifecycle. Section order is fixed: query, assumptions, plan, pinned
findings, progress (rolling summary then recent steps), evidence digest. Everything but the digest
is *history*: it is what summarisation can shrink and what the digest budget is measured after.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Final

from ara.models.enums import StepStatus
from ara.models.evidence import Evidence
from ara.models.planning import Assumption, ResearchPlan
from memory.context_digest import DigestItem, select_diverse, source_key
from memory.context_models import PinnedFact, RollingSummary, StepSummary
from memory.context_policy import ContextPolicy
from memory.context_tokens import TokenCounter

__all__ = [
    "HEADERS",
    "digest_items",
    "fixed_sections",
    "progress_section",
    "referenced_ids",
    "select_digest",
    "tokens_of",
]

HEADERS: Final = {
    "query": "## Query",
    "assumptions": "## Assumptions",
    "plan": "## Plan",
    "pinned": "## Pinned findings (always kept)",
    "progress": "## Progress so far",
    "digest": "## Evidence digest (ask for an id to read the full item)",
}
_JOIN_TOKENS: Final = 2  # the blank line between sections


def fixed_sections(
    query: str,
    assumptions: Sequence[Assumption],
    plan: ResearchPlan | None,
    status: Mapping[str, StepStatus],
    pins: Sequence[PinnedFact],
) -> list[tuple[str, str]]:
    """Return the sections that are never summarised: query, assumptions, plan, pins."""
    sections = [("query", query.strip())]
    if assumptions:
        lines = (
            f"- {a.assumption_id} {a.dimension}: {a.chosen} (confidence {a.confidence:.2f})"
            for a in assumptions
        )
        sections.append(("assumptions", "\n".join(lines)))
    if plan is not None:
        steps = (
            f"{s.step_id} [{status.get(s.step_id, StepStatus.PENDING).value}] {s.objective[:140]}"
            for s in plan.steps
        )
        sections.append(("plan", "\n".join(steps)))
    if pins:
        sections.append(("pinned", "\n".join(f"{p.pin_id}: {p.text}" for p in pins)))
    return sections


def progress_section(
    rolling: RollingSummary | None, steps: Sequence[StepSummary]
) -> tuple[str, str] | None:
    """Return the progress section, or None before any step has completed."""
    parts: list[str] = []
    if rolling is not None:
        parts.append(f"Earlier steps (summarised):\n{rolling.text}")
    parts.extend(f"{s.step_id}: {s.text}" for s in steps)
    return ("progress", "\n".join(parts)) if parts else None


def tokens_of(sections: Iterable[tuple[str, str]], counter: TokenCounter) -> int:
    """Return the estimated tokens of ``sections`` including their headers and separators."""
    return sum(counter.count(f"{HEADERS[name]}\n{body}") + _JOIN_TOKENS for name, body in sections)


def referenced_ids(
    pins: Sequence[PinnedFact], steps: Sequence[StepSummary], keep_recent: int
) -> set[str]:
    """Return the evidence ids pinned findings and the recent steps cite: shown first."""
    ids: set[str] = set()
    for pin in pins:
        ids.update(pin.evidence_ids)
        ids.update(i for f in pin.facts for i in f.ref_ids)
    for step in steps[-keep_recent:] if keep_recent else ():
        ids.update(step.evidence_ids)
    return ids


def digest_items(
    evidence: Mapping[str, Evidence],
    arrival: Mapping[str, int],
    lines: Mapping[str, str],
    groups: Mapping[str, tuple[str, ...]],
    group_lines: Mapping[str, str],
    referenced: set[str],
) -> list[DigestItem]:
    """Return one candidate line per chunked document and per stand-alone evidence record."""
    grouped = {i for ids in groups.values() for i in ids}
    items = [
        DigestItem(
            name,
            ids,
            group_lines[name],
            evidence[ids[0]].source.tier,
            source_key(evidence[ids[0]]),
            arrival[ids[0]],
            bool(referenced & set(ids)),
        )
        for name, ids in groups.items()
    ]
    items.extend(
        DigestItem(
            ev_id, (ev_id,), lines[ev_id], ev.source.tier, source_key(ev), arrival[ev_id],
            ev_id in referenced,
        )
        for ev_id, ev in evidence.items()
        if ev_id not in grouped
    )  # fmt: skip
    return items


def select_digest(
    items: Sequence[DigestItem], budget: int, policy: ContextPolicy, counter: TokenCounter
) -> tuple[list[DigestItem], list[DigestItem]]:
    """Split ``budget`` 40:30 between primary and supporting sources, then pass on unused room.

    Returns (chosen in prompt order, omitted).
    """
    split = policy.split
    cut = policy.digest.primary_max_tier
    primary = [i for i in items if i.tier <= cut]
    support = [i for i in items if i.tier > cut]
    share = split.primary_data / (split.primary_data + split.supporting_evidence)
    p_limit = int(budget * share)
    p_chosen, p_left = select_diverse(primary, p_limit, counter)
    s_chosen, s_left = select_diverse(support, budget - p_limit, counter)
    used = sum(counter.count(i.line) + 1 for i in (*p_chosen, *s_chosen))
    spill, omitted = select_diverse([*p_left, *s_left], max(0, budget - used), counter)
    chosen = sorted([*p_chosen, *s_chosen, *spill], key=lambda i: (i.tier, -i.seq, i.key))
    return chosen, omitted
