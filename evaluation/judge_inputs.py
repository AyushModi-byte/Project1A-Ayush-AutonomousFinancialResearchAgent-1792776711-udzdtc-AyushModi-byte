"""What the judge reads for each rubric (P40): a text built from a run, or the reason there is none.

Every builder strips the evidence handles (``[E12]``) so the judge reads prose, not bookkeeping, and
returns ``(None, reason)`` when the run has nothing for the rubric to judge (a report without an
executive summary, a run without a risk section) so the metric says why it has no value instead of
being scored on an empty text.
"""

from __future__ import annotations

import re
from typing import Any, Final

from evaluation.metric_config import MetricConfig
from evaluation.rubric import Inputs
from evaluation.run_view import RunView, strip_markers

__all__ = ["build_input", "page_estimate"]

_PERIOD: Final = re.compile(r"\b(FY\s?\d{2,4}|Q[1-4]\b|(?:19|20)\d{2})", re.IGNORECASE)
_CUT: Final[int] = 600
Built = tuple[str | None, str]


def page_estimate(markdown: str, config: MetricConfig) -> float:
    """Return the report length in pages at the configured words per page."""
    return len(markdown.split()) / config.words_per_page


def _section(markdown: str, heading: str) -> str | None:
    match = re.search(
        rf"^## {re.escape(heading)}\s*$(.*?)(?=^## |\Z)", markdown, re.MULTILINE | re.DOTALL
    )
    return match.group(1).strip() if match else None


def _plan(v: RunView) -> Built:
    state = v.artifacts.state
    plan = state.get("plan")
    if not isinstance(plan, dict) or not plan.get("steps"):
        return None, "the run recorded no plan"
    lines = [f"Query: {state.get('query_raw') or 'not recorded'}", "", "Plan (current version):"]
    for step in plan["steps"]:
        lines.append(
            f"- {step.get('step_id')}: {step.get('objective')} | tools: "
            f"{', '.join(step.get('tool_candidates') or ()) or 'none'} | sections: "
            f"{', '.join(step.get('target_sections') or ()) or 'none'} | depends on: "
            f"{', '.join(step.get('depends_on') or ()) or 'none'}"
        )
    for gap in plan.get("gaps") or ():
        lines.append(f"Declared gap in {gap.get('section')}: {gap.get('reason')}")
    history = state.get("plan_history") or ()
    lines += ["", f"Revisions: {len(history)}"]
    for rev in history:
        lines.append(
            f"- version {rev.get('version')} ({rev.get('trigger')}): {rev.get('reason')} | added "
            f"{list(rev.get('steps_added') or ())}, changed "
            f"{list(rev.get('steps_changed') or ())}, "
            f"removed {list(rev.get('steps_removed') or ())}"
        )
    return "\n".join(lines), ""


def _periods(v: RunView) -> Built:
    lines: list[str] = []
    for s in v.statements:
        if not s.evidence_ids or not _PERIOD.search(strip_markers(s.text)):
            continue
        labels = sorted(
            {
                str((v.evidence[i].get("period") or {}).get("fiscal_label") or "no period")
                for i in s.evidence_ids
                if i in v.evidence
            }
        )
        lines.append(
            f"- {strip_markers(s.text)}\n  (evidence period: {', '.join(labels) or 'none'})"
        )
    if not lines:
        return None, "no cited statement names a period in its text"
    return "\n".join(lines), ""


def _risks(v: RunView, config: MetricConfig) -> Built:
    cues = tuple(c.lower() for c in config.risk_cues)
    factors = [
        str(e.get("text") or "")
        for e in v.evidence.values()
        if (e.get("source") or {}).get("tool") == "sec_filing_search"
        and str((e.get("source") or {}).get("doc_type")) in config.risk_doc_types
        and any(c in str(e.get("text") or "").lower() for c in cues)
    ]
    if not factors:
        return None, "no 10-K risk-factor text was retrieved, so there is nothing to compare with"
    risks = [strip_markers(s.text) for s in v.statements if s.section == config.risk_section]
    lines = ["Risk passages from the company's filing:"]
    lines += [f"- {' '.join(f.split())[:_CUT]}" for f in factors]
    lines += ["", "Risk statements of the report:"]
    lines += [f"- {r}" for r in risks] or ["- (the report states no risk)"]
    return "\n".join(lines), ""


def _outlook(v: RunView) -> Built:
    picked = [
        s
        for s in v.statements
        if s.section == "outlook_scenarios" or (s.kind == "INTERPRETATION" and s.assumptions)
    ]
    if not picked:
        return None, "the report has no forward-looking or scenario statement"
    lines: list[str] = []
    for s in picked:
        calc_values = [
            f"{v.calcs[c].get('calc_type')}={v.calcs[c].get('result')}"
            for c in s.calc_ids
            if c in v.calcs
        ]
        lines.append(
            f"- {strip_markers(s.text)}\n  assumptions: {'; '.join(s.assumptions) or 'none stated'}"
            + (f"\n  figures: {', '.join(calc_values)}" if calc_values else "")
        )
    return "\n".join(lines), ""


def _format(v: RunView) -> Built:
    out: list[str] = []
    for line in v.markdown.splitlines():
        stripped = strip_markers(line)
        if stripped.startswith("|"):
            out.append(stripped[:_CUT])
        elif stripped.startswith("#"):
            out.append(stripped)
        elif stripped:
            out.append(stripped[:160] + (" ..." if len(stripped) > 160 else ""))
    return "\n".join(out), ""


def build_input(kind: Inputs, v: RunView, config: MetricConfig) -> Built:
    """Return the text the judge reads for ``kind``, or ``(None, reason)``."""
    markdown = v.markdown
    if kind == "report":
        return strip_markers(markdown), ""
    if kind == "summary_body":
        heading = config.headings.get("executive_summary", "Executive Summary")
        summary = _section(markdown, heading)
        if not summary:
            return None, "the report has no executive summary to compare with the body"
        body = markdown.replace(summary, "", 1)
        return f"EXECUTIVE SUMMARY\n{strip_markers(summary)}\n\nBODY\n{strip_markers(body)}", ""
    handlers: dict[str, Any] = {
        "plan": lambda: _plan(v),
        "periods": lambda: _periods(v),
        "risks": lambda: _risks(v, config),
        "outlook": lambda: _outlook(v),
        "format": lambda: _format(v),
    }
    built: Built = handlers[kind]()
    return built
