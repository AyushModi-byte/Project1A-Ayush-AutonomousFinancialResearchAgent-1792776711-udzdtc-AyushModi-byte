"""The two sections that describe the run itself: scope and methodology (P37; PRD §44, §54).

They are *records*, not claims: every line is read from what the run recorded (the query, the
assumptions it disclosed, which tools ran and how each call ended, which evidence the report cites,
what memory returned, what the budget allowed). They state nothing about the company, so they carry
no FACT tag and are not verified as claims; like Data Limitations they are written by code from
recorded state, never by a model, and where a fact was not recorded they say so.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from agent.fault_injection import INJECTED_MARKER
from ara.models.enums import ToolStatus
from ara.models.evidence import Evidence, ToolCallRecord
from ara.models.memory import MemoryHit
from ara.models.planning import Assumption, Budgets
from ara.models.primitives import EntityRef
from ara.models.runtime import ErrorRecord
from synthesis.bundle import SynthesisBundle

__all__ = ["RunFacts", "methodology_record", "scope_record"]

_MODE_NOTE = {
    "offline_replay": (
        "**This run replayed recorded provider responses.** No live call was made and no language "
        "model was used; the figures describe the dates of the recordings, not today."
    ),
    "live": "This run used live providers within the free-tier budget.",
    "test": "This run used injected test doubles.",
}


@dataclass(frozen=True, slots=True)
class RunFacts:
    """What the run recorded, as the two records read it."""

    query: str
    mode: str
    template_title: str
    max_pages: int
    entities: tuple[EntityRef, ...]
    assumptions: tuple[Assumption, ...]
    tool_calls: tuple[ToolCallRecord, ...]
    evidence: tuple[Evidence, ...]
    cited_evidence: frozenset[str]
    memory_hits: tuple[MemoryHit, ...]
    memory_note: str | None
    plan_method: str | None
    plan_version: int | None
    replans: int
    budgets: Budgets | None
    errors: tuple[ErrorRecord, ...]
    bundle: SynthesisBundle | None
    stop_reason: str | None


def _names(entities: Sequence[EntityRef]) -> str:
    if not entities:
        return "none resolved"
    return "; ".join(f"{e.name} ({e.ticker})" if e.ticker else e.name for e in entities)


def _span(evidence: Sequence[Evidence]) -> str:
    if not evidence:
        return "No evidence was retrieved, so no data date applies."
    retrieved = sorted(e.source.retrieved_at.date() for e in evidence)
    dated: list[date] = [e.as_of.date() if e.as_of else e.source.as_of for e in evidence]  # type: ignore[misc]
    known = sorted(d for d in dated if d is not None)
    span = (
        f"retrieved {retrieved[0]}"
        if retrieved[0] == retrieved[-1]
        else f"retrieved between {retrieved[0]} and {retrieved[-1]}"
    )
    latest = f"; the most recent as-of date among the sources is {known[-1]}" if known else ""
    return (
        f"Evidence was {span}{latest}. Each statement about a current state (market value, "
        "headcount, officers) carries the as-of date of its source."
    )


def scope_record(facts: RunFacts) -> str:
    """Write Scope & Assumptions from the query, the resolved entities and the disclosed choices."""
    lines = [
        f"**Question asked:** {facts.query.strip()}",
        "",
        f"**Companies researched:** {_names(facts.entities)}.",
        f"**Report shape:** {facts.template_title}, at most {facts.max_pages} page(s).",
        "",
        f"**Data currency.** {_span(facts.evidence)}",
        _MODE_NOTE.get(facts.mode, f"Run mode: {facts.mode}."),
        "",
        "**Assumptions made to answer the question.**",
        "",
    ]
    if facts.assumptions:
        for item in facts.assumptions:
            others = f" Not assumed: {'; '.join(item.alternatives)}." if item.alternatives else ""
            lines.append(f"- {item.dimension}: {item.chosen}. {item.rationale.strip()}{others}")
    else:
        lines.append("- None were needed: the question named what it asked about.")
    lines.extend(_next_steps(facts))
    return "\n".join(lines)


def _next_steps(facts: RunFacts) -> list[str]:
    """Offer each reading that was not assumed as a follow-up request."""
    offered = [item for item in facts.assumptions if item.alternatives]
    if not offered:
        return []
    lines = [
        "",
        "**Alternatives you can ask for next.** Each re-runs the research on another reading:",
        "",
    ]
    lines.extend(f"- {item.dimension}: {'; '.join(item.alternatives)}." for item in offered)
    return lines


def _tool_rows(facts: RunFacts) -> list[str]:
    calls: dict[str, Counter[str]] = defaultdict(Counter)
    for call in facts.tool_calls:
        calls[call.tool][call.result.status.value] += 1
    made = Counter(e.source.tool for e in facts.evidence)
    cited = Counter(e.source.tool for e in facts.evidence if e.evidence_id in facts.cited_evidence)
    rows = [
        "| Tool | Calls | Outcomes | Evidence records | Cited in this report |",
        "|---|---|---|---|---|",
    ]
    for tool in sorted(calls):
        outcomes = ", ".join(f"{k} {v}" for k, v in sorted(calls[tool].items()))
        rows.append(
            f"| {tool} | {sum(calls[tool].values())} | {outcomes} | {made.get(tool, 0)} | "
            f"{cited.get(tool, 0)} |"
        )
    return rows


def _fallbacks(facts: RunFacts) -> list[str]:
    served = [
        c for c in facts.tool_calls if c.result.status is ToolStatus.FALLBACK or c.result.served_by
    ]
    if not served:
        return ["No call was served by a fallback source."]
    out = []
    for call in served:
        why = (call.result.disclosure or "no disclosure was recorded").strip()
        penalty = call.result.confidence_penalty
        stated = "Confidence reduced by" in why  # the chain walker's disclosure already says it
        cost = f" Confidence reduced by {penalty:.2f}." if penalty and not stated else ""
        out.append(
            f"- {call.tool} was served by {call.result.served_by or 'a fallback'}: {why}{cost}"
        )
    return out


def _failure_rows(facts: RunFacts) -> list[str]:
    """Every recorded failure: which tool, what kind, how many tries and how it ended."""
    rows = [
        "| Tool | Failure | Injected | Attempts | Outcome |",
        "|---|---|---|---|---|",
    ]
    for e in sorted(facts.errors, key=lambda r: r.occurred_at):
        outcome = f"recovered ({e.recovery_method})" if e.recovered else "not recovered; disclosed"
        injected = "yes" if INJECTED_MARKER in e.message else "no"
        rows.append(
            f"| {e.tool or e.component} | {e.error_kind or e.error_class.value} | {injected} | "
            f"{e.attempts} | {outcome} |"
        )
    return rows


def _memory(facts: RunFacts) -> str:
    if facts.memory_note and not facts.memory_hits:
        return f"Long-term memory: {facts.memory_note}"
    used = sum(h.used_in_report for h in facts.memory_hits)
    satisfied = sum(h.satisfied_step is not None for h in facts.memory_hits)
    return (
        f"Long-term memory was consulted before any external call: {len(facts.memory_hits)} "
        f"record(s) returned, {satisfied} replaced an external call, {used} used in this report."
    )


def methodology_record(facts: RunFacts) -> str:
    """Write Research Methodology: plan, tools used, fallbacks, memory, synthesis and budget."""
    plan = (
        f"The plan (version {facts.plan_version}, produced by {facts.plan_method or 'unknown'}) "
        f"was revised {facts.replans} time(s)."
        if facts.plan_version is not None
        else "No plan was recorded."
    )
    lines = [plan, "", "**Tools used.**", "", *_tool_rows(facts), "", "**Fallbacks.**", ""]
    lines += _fallbacks(facts)
    recovered = sum(e.recovered for e in facts.errors)
    lines += [
        "",
        f"**Failures.** {len(facts.errors)} failure(s) were recorded; {recovered} were recovered "
        "by a retry, an alternative source or memory, and the rest are disclosed in Data "
        "Limitations.",
        *(["", *_failure_rows(facts)] if facts.errors else []),
        "",
        f"**Memory.** {_memory(facts)}",
    ]
    if facts.bundle is not None:
        b = facts.bundle
        lines += [
            "",
            f"**Synthesis.** {len(b.conflicts)} conflict(s) detected and {len(b.resolutions)} "
            f"resolved by rule (never averaged); {len(b.triangulations)} figure(s) checked for "
            f"independent corroboration; {len(b.calculations)} new calculation(s) by the "
            f"calculation engine; {len(b.threads)} narrative thread(s); {len(b.insights)} "
            "insight(s).",
        ]
    if facts.budgets is not None:
        lines += [
            "",
            f"**Budget.** {facts.budgets.logical_calls_used} of {facts.budgets.max_logical_calls} "
            f"logical calls, {facts.budgets.attempts_used} of {facts.budgets.max_attempts} "
            f"attempts, {facts.budgets.tokens_used} of {facts.budgets.max_tokens} model tokens.",
        ]
    if facts.stop_reason:
        lines += ["", f"**The run stopped early:** {facts.stop_reason}."]
    lines += [
        "",
        "How claims were checked is in Confidence & Verification Notes; what could not be found is "
        "in Data Limitations.",
    ]
    return "\n".join(lines)
