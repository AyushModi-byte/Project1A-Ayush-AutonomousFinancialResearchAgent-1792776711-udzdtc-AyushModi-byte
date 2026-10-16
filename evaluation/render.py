"""The evaluation as markdown (P38): what is measured, what is pending, nothing hidden."""

from __future__ import annotations

from evaluation.run_models import EvaluationReport, MetricOutcome, OutcomeStatus

__all__ = ["render_markdown"]


def _cell(text: object, limit: int = 110) -> str:
    value = " ".join(str(text).split()).replace("|", "/")
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _value(item: MetricOutcome) -> str:
    result = item.result
    if result.value is None:
        label = "PENDING" if item.status is OutcomeStatus.PENDING else "NOT AVAILABLE"
        return f"{label}: {_cell(result.reason_if_none, 90)}"
    met = {True: "met", False: "not met", None: "no threshold"}[result.met_target]
    return f"{result.value:g} {result.unit} ({met})"


def render_markdown(report: EvaluationReport) -> str:
    """Return the markdown of ``report``."""
    run = report.run
    lines = [
        "# Evaluation of one run",
        "",
        f"> Mode of the run: **{run.mode or 'unknown'}**."
        + (
            " Recorded data: nothing below measures a live system."
            if run.mode == "offline_replay"
            else ""
        ),
        "",
        f"- Run: `{run.directory}` (session `{run.session_id}`, template `{run.template}`)",
        f"- Claims {run.claims}, evidence {run.evidence}, tool calls {run.tool_calls}, "
        f"spans {run.spans}",
        f"- Challenge: {report.challenge if report.challenge is not None else 'not given'}",
        f"- Generated {report.generated_at.isoformat()}",
    ]
    counts = report.counts()
    lines += [
        f"- Metrics: {counts['computed']} computed, {counts['pending']} pending, "
        f"{counts['not_available']} not available",
        "",
        "## Metrics",
        "",
        "| Metric | Name | Kind | Target | Result |",
        "|---|---|---|---|---|",
    ]
    for item in report.outcomes:
        lines.append(
            f"| {item.result.metric_id.value} | {_cell(item.name, 40)} | {item.kind} | "
            f"{_cell(item.result.target or '', 40)} | {_value(item)} |"
        )
    lines += ["", "## Score", ""]
    if report.score is None:
        lines.append(_cell(report.score_note or "no score", 300))
    else:
        score = report.score
        state = "complete" if score.complete else "PROVISIONAL (metrics missing)"
        lines += [
            f"Challenge {score.challenge} ({score.title}): {state}. Matrix points "
            + (
                f"{score.points:g} of {score.max_points}"
                if score.points is not None
                else f"none of {score.max_points}"
            )
            + (
                f"; research quality {score.quality:.3f}"
                if score.quality is not None
                else "; no research quality"
            )
            + (
                " (provisional)."
                if score.quality is not None and score.quality_provisional
                else "."
            ),
            "",
            "| Dimension | Points | Of | Metrics used | Missing |",
            "|---|---|---|---|---|",
        ]
        for dim in score.dimensions:
            points = "-" if dim.points is None else f"{dim.points:g}"
            lines.append(
                f"| {dim.dimension} | {points} | {dim.max_points} | "
                f"{', '.join(m.value for m in dim.used) or '-'} | "
                f"{', '.join(m.value for m in dim.missing) or '-'} |"
            )
    if report.badges:
        lines += ["", "## Badges", "", "| Badge | Status | Reason |", "|---|---|---|"]
        lines += [
            f"| {b.title} | {b.status.value} | {_cell(b.reason, 160)} |" for b in report.badges
        ]
    if report.notes:
        lines += ["", "## Notes", ""] + [f"- {n}" for n in report.notes]
    return "\n".join(lines) + "\n"
