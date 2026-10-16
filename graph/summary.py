"""Render a finished run as a plain-language summary and a JSON state dump (P25).

The deliverable of a run is the report (``report.md``, P37); this **run summary** is its audit
record. It lists what was asked, what was assumed, what was planned and run, what each tool returned
(status only - no payload interpretation), what was not done, and why, and says whether a report was
written and how far it was verified. It carries a banner stating the run mode, so a replayed run
cannot be mistaken for a live one.

Nothing here computes a financial figure or interprets a tool payload. Step "findings" are the
executor's own one-line summaries and are labelled unverified.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from enum import Enum
from typing import Any

from pydantic import BaseModel

from graph.runtime import OFFLINE_REPLAY
from graph.state import GraphState

__all__ = ["render_summary", "state_to_json"]

_BANNERS = {
    OFFLINE_REPLAY: (
        "**OFFLINE REPLAY - recorded data, no live calls, no language model.** Steps were driven "
        "by fixed rules and tool results are replayed from cassettes recorded on earlier dates. "
        "Nothing below reflects current market data."
    ),
    "live": "**Live run** - real providers within the free-tier budget.",
    "test": "**Test run** - injected test doubles.",
}


def _cell(text: object, limit: int = 80) -> str:
    """One table cell: single line, pipes escaped, bounded."""
    value = str(text).replace("\n", " ").replace("|", "/")
    return value if len(value) <= limit else f"{value[: limit - 1]}…"


def _table(header: list[str], rows: list[list[object]]) -> list[str]:
    if not rows:
        return ["(none)", ""]
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return [*lines, ""]


def _report_line(state: GraphState) -> str:
    """Say whether a report was written and how far it was verified (never more than that)."""
    report = state.get("final_report")
    if report is None:
        return "**No report was written for this run;** the sections below record what happened."
    status = state.get("verification_status", "not_run")
    return (
        f"**This is the run record, not the report.** The report is `report.md` "
        f"(verification: {status}); every statement in it is tagged and cited."
    )


def render_summary(state: GraphState, *, absent_tools: tuple[str, ...] = ()) -> str:
    """Return the Markdown run summary for ``state``."""
    request = state.get("request")
    plan = state.get("plan")
    budgets = state.get("budgets")
    mode = state.get("mode", "test")
    lines = [
        "# ARA-1 run summary",
        "",
        f"> {_BANNERS.get(mode, mode)}",
        f"> {_report_line(state)}",
        "",
        "## Request",
        "",
        f"- Query: {state.get('query_raw', '')}",
        f"- Session: `{state.get('session_id', '')}`; trace: `{state.get('trace_id', '')}`",
    ]
    if request is not None:
        lines.append(
            f"- Urgency: {request.urgency.value}; format: {request.output_format.value}; "
            f"interactive: {request.interactive}"
        )
    analysis = state.get("analysis")
    if analysis is not None:
        profile = analysis.profile
        lines.append(
            f"- Classified as **{profile.query_type.value}** ({analysis.method}); entities: "
            + (", ".join(e.name for e in profile.entities) or "none resolved")
        )
    lines += ["", "## Assumptions", ""]
    assumptions = state.get("assumptions", ())
    lines += [
        f"- **{a.dimension}**: {a.chosen} (alternatives: {', '.join(a.alternatives) or 'none'})"
        for a in assumptions
    ] or ["None were needed."]
    lines += ["", "## Plan", ""]
    if plan is None:
        lines.append("No plan was produced.")
    else:
        status = state.get("step_status", {})
        runs = state.get("step_runs", {})
        lines.append(
            f"Method: {state.get('plan_method') or 'unknown'}; version {plan.version}; "
            f"replans: {state.get('replans', 0)}."
        )
        lines.append("")
        lines += _table(
            ["step", "tools", "status", "calls", "summary (unverified)"],
            [
                [
                    s.step_id,
                    ", ".join(s.tool_candidates),
                    status[s.step_id].value if s.step_id in status else "-",
                    len(runs[s.step_id].calls) if s.step_id in runs else 0,
                    (runs[s.step_id].summary or "") if s.step_id in runs else "",
                ]
                for s in plan.steps
            ],
        )
    lines += ["## Tool calls", ""]
    lines += _table(
        ["tool", "step", "status", "cached", "served by"],
        [
            [
                c.tool,
                c.step_id or "-",
                c.result.status.value,
                c.result.cache_hit,
                c.result.served_by,
            ]
            for c in state.get("tool_calls", ())
        ],
    )
    lines += ["## Coverage of required sections", ""]
    lines += _table(
        ["section", "state"], [[k, v.value] for k, v in sorted(state.get("coverage", {}).items())]
    )
    lines += ["## Degradations and gaps", ""]
    report = state.get("degradation")
    recorded = state.get("degradation_notes", ())
    notes = report.notes_with(recorded) if report is not None else recorded
    lines += [f"- **{n.section.value}** - {n.cause}. {n.impact}" for n in notes] or ["None."]
    reason = state.get("degrade_reason")
    lines += ["", f"Run stopped early: {reason}" if reason else "The run was not cut short.", ""]
    if absent_tools:
        lines += [f"Tools declared but not available in this run: {', '.join(absent_tools)}.", ""]
    lines += ["## Budget", ""]
    if budgets is not None:
        lines.append(
            f"- Logical calls: {budgets.logical_calls_used} of {budgets.max_logical_calls}; "
            f"attempts: {budgets.attempts_used} of {budgets.max_attempts}; "
            f"tokens: {budgets.tokens_used} of {budgets.max_tokens}; "
            f"degraded: {budgets.degraded}."
        )
    appendix = state.get("verification_appendix")
    failures = tuple(state.get("errors", ()))
    lines += [
        f"- Errors: {len(failures)} recorded, {sum(e.recovered for e in failures)} recovered "
        f"(by retry, an alternative source or memory); the rest are disclosed.",
        f"- Verification status: {state.get('verification_status', 'not_run')}",
        *(
            [
                f"- Claims: {appendix.verified} verified, {appendix.corrected} corrected, "
                f"{appendix.downgraded} downgraded, {appendix.unverifiable} unverifiable, "
                f"{appendix.removed} removed (of {appendix.total})."
            ]
            if appendix is not None
            else []
        ),
        f"- Trace: {state.get('trace_ref') or 'not recorded'}",
        "",
    ]
    return "\n".join(lines)


def _jsonable(value: Any) -> Any:
    """Convert state values (models, enums, sets, tuples) to JSON-compatible data."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(_jsonable(k)): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value) if isinstance(value, (set, frozenset)) else value
        return [_jsonable(v) for v in items]
    return value


def state_to_json(state: GraphState) -> str:
    """Return the full final state as indented JSON (for audit and debugging)."""
    return json.dumps(_jsonable(dict(state)), indent=2, sort_keys=True, default=str)
